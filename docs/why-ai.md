# Where Does AI Actually Earn Its Keep?

A common (and fair) reaction when looking at Medusa is: *"isn't this just Gmail
API plumbing? You list messages, you label messages, you trash messages — what
is the AI even doing?"*

This document answers that question end-to-end. We walk through the exact path
a single email takes from your mailbox to the `Unsubscribe` label, show what
Gmail API can and **cannot** tell us at each step, and pin down where every
AI call is made, why it is made, and what criteria it uses.

If you want to skip the prose, the one-line answer is:

> Gmail API moves bytes. It does not have an opinion. The AI is the *opinion*
> — specifically, the opinion *"this looks like marketing the user almost
> certainly wants out of"*, applied at three escalating levels of cost and
> care.

---

## 1. What Gmail API actually gives you (and what it doesn't)

Let's separate facts from judgements.

| Question | Answer source |
|----------|---------------|
| What messages exist in my inbox? | Gmail API (`messages.list`) |
| Who sent it, what's the subject, snippet? | Gmail API (`messages.get`) |
| Does it have a `List-Unsubscribe` header? | Gmail API (header parse) |
| Is it in the Promotions tab? | Gmail API (label `CATEGORY_PROMOTIONS`) |
| Is it from a known bulk-mail provider? | Anyone who has a domain list |
| **Is it newsletter spam I want to leave?** | **Nobody. There is no such field.** |
| **Is it transactional mail I MUST keep (e.g. password reset)?** | **Nobody. There is no such field.** |
| **Is "weekly team digest from work" something I want to unsubscribe from?** | **Nobody. Depends on me.** |
| **Did the sender disguise marketing as a personal email?** | **Nobody. Pattern-match required.** |

The first six rows are pure data lookups. The last four are *judgement
calls*. Gmail does not expose them, and it cannot — they require interpreting
language and modelling user intent. That is the AI's job.

Note especially that the Gmail "Promotions" tab is **not** a substitute. It is
a black-box classifier maintained by Google with no per-user customisation,
no explanation, and no way to act on it programmatically beyond reading the
label. We use it as a *signal* but never as the final word.

---

## 2. The three tiers at a glance

Medusa has three layers of judgement, plus a planning layer. Each one is more
expensive than the last, so we use them in order and only escalate what we
have to.

```
┌──────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  Tier 0 — Gmail API           list/get/move/trash                  no AI │
│      │                                                                   │
│  Tier 1 — Heuristics          List-Unsubscribe header? known       no AI │
│      │                        bulk domain? → CLEAR_PROMO                 │
│      │                        else → UNCERTAIN                           │
│      │                                                                   │
│  Tier 2 — Small LLM (SLM)     gemma3:4b on Ollama, per-message     local │
│      │                        verdict {flag, keep} + confidence          │
│      │                                                                   │
│  Tier 3 — Big LLM Validator   gemini-2.5-flash, *batch* sweep      cloud │
│      │                        approves/rejects the SLM's flags           │
│      │                                                                   │
│  Tier 4 — Big LLM Planner     gemini-2.5-flash, single call        cloud │
│           + Post-run Reporter                                            │
│                                                                          │
└──────────────────────────────────────────────────────────────────────────┘
```

Of an inbox of, say, 1000 messages over 30 days, the rough split looks like:

- **~30–50%** caught by Tier 1 (List-Unsubscribe header) — zero AI cost.
- **~50–70%** sent to Tier 2 (SLM) — one local call each, ~10 ms.
- **~10–30%** of *those* (the ones the SLM flagged) sent to Tier 3 (Big LLM)
  in batches of up to 200 rows — typically 1–4 cloud calls per run.
- **2 calls total** to Tier 4 (one to plan, one to summarise the run).

So a 1000-message run is roughly: ~1000 zero-cost rule checks, ~600 local SLM
calls, ~3 cloud LLM calls. The cloud spend is bounded.

---

## 3. Tier 0: Gmail API — the plumbing

This is everything Gmail API does for us. **No AI, no judgement, no
opinions.** Reference: `src/medusa/mcp_servers/gmail/tools.py`.

| Tool | What it does |
|------|--------------|
| `list_messages` | Page through inbox by query string |
| `get_message_metadata` | Fetch from/subject/snippet/headers (no body) |
| `move_to_label` | Apply the `Unsubscribe` label |
| `trash_message` | Move to Gmail Trash (reversible ~30 days) |
| `trigger_rfc8058_post` | POST to a `List-Unsubscribe=One-Click` URI |

That's the entire surface. Everything else in Medusa is *deciding what to do
with the data these tools return*.

---

## 4. Tier 1: Heuristics — rules that are obviously right

Reference: `src/medusa/heuristics.py:35`.

We apply two rules to every scanned message:

1. **Does it have a `List-Unsubscribe` header?** If yes → `CLEAR_PROMO`.
2. **Is the sender's domain in our bulk-mail allowlist** (`mailchimp.com`,
   `sendgrid.net`, `mailgun.org`, `amazonses.com`, `salesforce.com`,
   `constantcontact.com`)? If yes → `CLEAR_PROMO`.
3. Otherwise → `UNCERTAIN`.

### Why these rules are AI-free and still trustworthy

The `List-Unsubscribe` header is defined by **RFC 2369** (1998) and **RFC
8058** (2017). It is a *self-declaration* by the sender: "this is bulk mail,
and here is the URI to unsubscribe me." A legitimate human personal email
will essentially never carry this header. A real-estate agent emailing you
back about a viewing does not put `List-Unsubscribe` on their reply. Your
mum does not.

So presence of `List-Unsubscribe` is an **almost-perfect** discriminator for
bulk mail. The only way it is wrong is if a marketer ships mail without
declaring it (which we then catch in Tier 2), or if a CRM auto-replies to
human conversations with the header injected (rare; the validator in Tier 3
catches these).

### What we deliberately do *not* do

We do not short-circuit messages to `CLEAR_KEEP` here. Even if a message
looks personal (no header, unknown domain), we still send it to the SLM. The
asymmetric cost matters: false-flagging a personal email is much worse than
missing one piece of marketing. So the rule funnel only ever **promotes**
messages into the review pile — it never silently drops them.

---

## 5. Tier 2: Small LLM (SLM) — the per-message judge

Reference: `src/medusa/cognitive/classifier.py`.

This is the first AI step. It runs **once per `UNCERTAIN` message** on a
local Ollama model (`gemma3:4b` by default). It is small, fast, free, and
private — nothing leaves your machine.

### What the SLM sees

It does **not** see the email body. It sees this prompt:

```
You classify a single email as promotional/newsletter ("flag") or
personal/transactional ("keep").
Reply ONLY with JSON of shape:
  {"verdict": "flag" | "keep", "confidence": 0.0-1.0, "reason": "<at most 15 words>"}.

From: {from_}
To: {to_}
Subject: {subject}
List-Unsubscribe: {list_unsub}
Snippet: {snippet}
```

That's it. Five fields, no body fetch, no attachments, no thread context.
Bodies are deliberately **not** fetched at this stage — they would add
latency, cost, and privacy surface area for very little signal: you can tell
99% of marketing from sender + subject + snippet alone. Bodies are skipped
even in Tier 3.

### What the SLM is essentially mimicking

If a human glanced at one row of their inbox and asked themselves *"if I had
to bin this without opening it, would I?"* — that is the SLM's job. Not
"definitely promotional" but "promotional-shaped enough that I'd want a
second opinion before keeping it."

### Confidence floor

The SLM also returns a `confidence` between 0.0 and 1.0. We record
`low_confidence = (confidence < 0.70)` (configurable in `medusa.toml`). Low
confidence verdicts are not auto-trusted on the `keep` side — but they
*are* still logged so the user and the validator can see them.

### Why use an SLM and not just call the big LLM per message?

Cost and privacy. 600 calls to Gemini per run, every run, would burn money
and ship every email subject to a third party. A 4B-parameter local model
nails the easy cases at zero marginal cost and zero data exfiltration; we
only escalate to the cloud when we already have a "flag" signal worth
double-checking.

---

## 6. Tier 3: Big-LLM Validator — the false-positive sweep

Reference: `src/medusa/cognitive/validator.py`.

Now we have a queue of messages that *either* the heuristic *or* the SLM
flagged as promo. Before we touch anything in Gmail, we hand the entire
queue to a frontier model in **one batch** (or a few, if the queue is huge)
and ask it to *catch our mistakes*.

### Why batch?

Two reasons:

1. **Context.** A list of 80 rows lets the model see patterns ("17 of these
   80 are clearly LinkedIn — same sender, same subject template — and the
   18th is a real reply from a recruiter; reject that one"). The
   per-message SLM cannot see this.
2. **Cost.** One Gemini call covering 80 rows is much cheaper than 80
   separate calls.

### What the validator sees

A markdown table with one row per flagged message:

```
| id | sender | subject | snippet | header_unsub | source | slm_conf | slm_reason |
```

Plus this system prompt:

```
You are a final false-positive sweep. The local classifier flagged the rows
below as promotional/newsletter. Confirm each or override.

Respond with strict JSON of shape:
  {"approved": ["<id>", ...], "rejected": [{"id": "<id>", "reason": "<short>"}]}

Reject (move to rejected) any row that looks like:
  - personal correspondence,
  - transactional notifications (statements, receipts, password resets,
    security alerts),
  - business mail the user clearly opted into.
Keep (move to approved) anything that is generic marketing, newsletter, or
bulk promo.
```

### The actual decision criteria

Read the prompt above carefully — those are the actual rules. Translated:

- **Approve (= unsubscribe)** if it's "generic marketing, newsletter, or
  bulk promo." Examples that fit: "70% off this weekend", "Your weekly
  digest from Substack", "New blog post: 10 ways to ...".
- **Reject (= keep in inbox)** if it's any of:
  - **Personal correspondence** — your boss, your friend, your tenant, etc.
    Even if it has a `List-Unsubscribe` header (some CRMs add one to outbound
    replies — yes really).
  - **Transactional** — bank statements, OTPs, password resets, "your order
    has shipped", security alerts. These usually have unsubscribe headers
    too! But you must not unsubscribe from your bank.
  - **Opted-in business mail** — calendar invites, recruiter follow-ups on
    a real conversation, an SaaS billing notice.

This is the criterion you asked about: *"how does the AI know to label it
Unsubscribe?"* It is the union of "yes the SLM flagged it" **AND** "the
validator did not classify it as personal / transactional / opted-in."

### Why a frontier model and not just the SLM

A 4B local model is good enough to spot most marketing, but it does not
reliably catch the subtle false positives — the receipt that *looks* like a
promo, or the recruiter follow-up that *looks* templated. The validator's
job is precisely those edge cases, where being wrong is expensive (you lose
a real email).

Note also: if the validator returns malformed JSON (a parser error), we
**reject the entire batch** and log it. The pipeline fails closed — better
to do nothing than to act on a bad parse.

---

## 7. Tier 4: Big-LLM Planner and Post-run Reporter

Two more cloud calls per run, both small.

### Planner (one call before scanning)

Reference: `src/medusa/cognitive/planner.py`.

Given an inbox estimate and the user's caps, decide how many pages to scan,
what page size, and what stop conditions. This is partly bounded-rationality
theatre — we have hard caps that the LLM cannot exceed — but it lets the
agent adapt: e.g. for a "1d" window it picks a small `scan_pages`, for "30d"
it goes wider. If the LLM call fails, we fall back to a deterministic safe
plan. So the AI here is an *optimisation*, not a prerequisite.

### Post-run reporter (one call after committing)

Reference: `src/medusa/cognitive/post_run.py`.

Takes the final stats dictionary and produces a 5-sentence English summary
plus a "system reflection" (patterns observed, FP risks, advice for next
run). Pure ergonomics — strip it out and the agent still works, you just
get raw numbers instead of prose.

---

## 8. Walkthrough: the journey of three real-shaped emails

Imagine the SLM/validator process these three on the same scan. None of
these are real, but they are the kind of mail Medusa is designed for.

### Example A — clear-cut newsletter

```
From:    Substack <noreply@substack.com>
Subject: This week's reads from your favourite writers
Header:  List-Unsubscribe: <https://substack.com/unsub?u=...>
Snippet: Three new posts from writers you follow, plus picks for the weekend.
```

- **Tier 1 heuristic:** has `List-Unsubscribe` → `CLEAR_PROMO`.
- **Tier 2 SLM:** *skipped* — already promoted to the validator queue.
- **Tier 3 validator:** sees one row in the batch, sender `substack.com`,
  subject pattern is a newsletter digest, header present. Approves.
- **Outcome:** queued for the user's review. If user keeps it selected,
  Medusa labels it `Unsubscribe` (or trashes it, depending on action).

### Example B — disguised marketing

```
From:    Sarah from BetterHelp <sarah@notifications.betterhelp.com>
Subject: Sarah, here's a personal note about your wellness journey
Header:  (no List-Unsubscribe — sender skipped RFC 2369 to look personal)
Snippet: I noticed you haven't logged in for a while, and wanted to reach out...
```

- **Tier 1 heuristic:** no header, domain not in bulk list → `UNCERTAIN`.
- **Tier 2 SLM:** sees `notifications.betterhelp.com` (a `notifications.`
  subdomain is a giveaway), templated subject, generic re-engagement
  language in the snippet. Verdict: `flag`, confidence ~0.85.
- **Tier 3 validator:** confirms — this is generic re-engagement marketing
  pretending to be personal. Approves.
- **Outcome:** queued for review. **This is the case the SLM exists for.**
  Heuristics alone would have missed it, and per-message frontier calls
  would have been wasteful for the 90% of mail that's clearly one or the
  other.

### Example C — false positive caught by the validator

```
From:    Chase Bank <statements@chase.com>
Subject: Your January statement is now available
Header:  List-Unsubscribe: <https://email.chase.com/unsubscribe?...>
Snippet: View your January 2026 statement. To opt out of marketing emails...
```

- **Tier 1 heuristic:** has `List-Unsubscribe` → `CLEAR_PROMO`. Looks bad.
- **Tier 2 SLM:** *skipped*.
- **Tier 3 validator:** sees the subject "Your January statement is now
  available" and the sender `statements@chase.com`. The system prompt
  explicitly lists *"transactional notifications (statements, ...)"* as a
  reject case. Rejected with reason "transactional statement".
- **Outcome:** **never queued for trashing.** The user keeps their bank
  statements. This is the catastrophe Tier 3 prevents — the heuristic
  alone would have suggested unsubscribing from your bank.

This last example is the strongest argument for the cascade. There is no
way to write a deterministic rule that distinguishes "Chase marketing"
from "Chase statements" reliably, because the sender, format, and
unsubscribe-header presence are *identical*. You need a model that can read
the subject line and the snippet and apply human-level judgement. That is
why Tier 3 exists.

---

## 9. The decision criteria, distilled

Pulling the above into a single page, here is exactly what makes Medusa
flag a message for the `Unsubscribe` label:

A message ends up flagged if **all** of these are true:

1. It was scanned in the user's chosen window (e.g. last 30 days).
2. **Either** it has a `List-Unsubscribe` header **or** its sender is on
   the bulk-mail allowlist **or** the SLM's verdict is `flag`.
3. The Big-LLM validator did **not** reject it as personal / transactional
   / opted-in.
4. The user did not deselect it on the review screen.

A message is **never** flagged if **any** of these are true:

- It was sent *by* the user (`-in:sent` is in the scan query).
- The Big-LLM validator's batch returned malformed JSON (the whole batch
  is rejected to fail closed).
- It would exceed `caps.max_writes_per_run` for the run (default 50).
- It has already been actioned in the past 24 hours (idempotency cache).
- The user did not check the box on the review screen.

So the criteria you can hold in your head:

> *Bulk-mail-shaped, AND a frontier model agrees it isn't your bank or your
> friend, AND you confirmed it on screen.*

---

## 10. "Could I just use Gmail's Promotions tab?"

Short answer: no, for three reasons.

1. **It's a label, not an action.** Gmail puts mail in the Promotions tab
   and that's it. Medusa labels, trashes, *and* fires RFC 8058 unsubscribe
   POSTs. You cannot do the unsubscribe step from Gmail's UI without
   clicking 50 mails individually.
2. **It's not customisable.** Google's classifier is a black box. You
   cannot say "treat work newsletters as promo but treat my therapist's
   reminder as personal". Medusa's prompts and config are inspectable.
3. **It misses disguised marketing and over-includes transactional mail.**
   Half the mail in my own Promotions tab is statements, calendar invites,
   and Slack-style notifications; half the marketing in my Primary tab is
   pretending to be personal. Gmail's classifier is fine for triage but
   wrong for irreversible action.

You absolutely *can* use Gmail's category labels as one more input signal —
that's a future enhancement listed in the README roadmap — but it is not a
replacement for the cascade.

---

## 11. When AI is *not* needed, and Medusa skips it

To make the boundary concrete, here are the things Medusa explicitly does
**without** any model call:

- Listing messages by query (`list_messages`).
- Reading message metadata (`get_message_metadata`).
- Applying the `Unsubscribe` label / moving to Trash (`move_to_label`,
  `trash_message`).
- Heuristic classification (header present? bulk domain?).
- Idempotency caching (SQLite, 24h TTL).
- Write-cap enforcement (numeric counter).
- RFC 8058 one-click POST (just an HTTP request — but with a safety check
  that the URI host appears in the actual `List-Unsubscribe` header of the
  message we are unsubscribing from, to prevent SSRF).
- Encryption of OAuth tokens at rest (Fernet).
- Rendering the TUI.

Everything in that list is plain code. The AI calls are surgically placed
at exactly the four points where judgement is required:

- **Plan** how to scan (Tier 4, 1 call).
- **Classify** the messy middle, per-message (Tier 2, ~hundreds of local
  calls).
- **Validate** the flagged batch as a whole (Tier 3, 1–4 cloud calls).
- **Summarise** the run for the human (Tier 4, 1 call).

That is the entire AI surface area. Everything else is Gmail API plus
deterministic logic.

---

## 12. TL;DR for explaining this to someone in 60 seconds

> Gmail API gives me data. It does not have an opinion about whether a
> message is junk, transactional, or personal — those are judgement calls.
>
> Rules catch the obvious cases: an email with a `List-Unsubscribe` header
> is almost certainly bulk mail. That is ~30–50% of an inbox, handled with
> zero AI.
>
> A small local model (gemma3:4b on Ollama) reads the sender, subject, and
> snippet of every remaining message and says "flag" or "keep". This is
> the SLM. It runs in milliseconds, costs nothing, and never sends data
> off the machine.
>
> A frontier model (Gemini 2.5 Flash) then sees the entire flagged batch
> in one shot and overrides the SLM where appropriate — catching, for
> example, that a bank statement which *technically* has an unsubscribe
> header is not actually junk. This is the false-positive sweep.
>
> Then I confirm on screen, and Gmail API does the actual labelling /
> trashing / RFC 8058 unsubscribe POST.
>
> Each AI tier exists because the previous tier provably cannot do its
> job. Each tier upstream of action is *advisory* — the human always has
> the last click.
