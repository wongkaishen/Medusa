# Why an Agent? (Even If Filters Were Perfect)

This doc answers the sharpest version of the sceptic's question:

> "Assume conditional filters and regex on Gmail metadata are **100%
> accurate** at telling newsletters from personal mail from transactional
> mail. Assume we can also assume nothing important ever gets misflagged.
> Now: where is AI still needed? And where does an *agent* (a loop, not
> just a model call) still earn its keep? And — what is the business
> story here?"

`why-ai.md` answers the easier question — "rules aren't actually that
accurate, here are the cases they miss." This doc throws away that easy
answer. We *grant* the premise. We then show that **classification was
never the hard problem.** The hard problem is intent, planning,
explanation, and learning — and that's where AI and the agent loop are
not optional.

---

## 1. The premise, granted in full

Imagine a perfect classifier. Given any inbox row, it returns one of
`{newsletter, marketing, scam, transactional, personal}` with 100%
accuracy. Free, instant, local, no API calls. Call it `perfect_filter()`.

Now write the obvious script:

```python
for msg in gmail.list("newer_than:30d"):
    if perfect_filter(msg) in {"newsletter", "marketing", "scam"}:
        gmail.label(msg, "Unsubscribe")
```

15 lines. No AI. No agent. Done.

Why isn't this the product? Because the script answers a question nobody
actually asked.

---

## 2. The thing rules can never see: *user intent*

The sceptic's framing collapses two distinct questions into one:

1. **Classification:** *what is this email?*
2. **Intent:** *does the user want to unsubscribe from it?*

Filters can solve #1 by assumption. They cannot touch #2, because the
answer is not in the email — it's in the user.

### Concrete: same class, opposite actions

Look at three messages, all classified `newsletter` by `perfect_filter()`:

| Sender | Subject | User A wants | User B wants |
|--------|---------|--------------|--------------|
| Bloomberg | Five things you need to know today | KEEP | UNSUBSCRIBE |
| BCC News | Your weekly briefing | KEEP | UNSUBSCRIBE |
| RandomShoe Co. | 50% off ankle boots | UNSUBSCRIBE | KEEP (just bought a pair) |
| Substack: Garbage Day | This week on the internet | KEEP | UNSUBSCRIBE |
| Indie blogger nobody | New post: my thoughts on Kubernetes | UNSUBSCRIBE | KEEP |

Same five emails, perfectly classified. Five different correct actions
for User A vs User B. **The classification answer is identical; the
correct action is opposite.**

So even with `perfect_filter()`, you cannot ship the 15-line script to
both users without harm.

### How rules try to handle this — and fail

There are exactly three ways a rules-only system can deal with intent:

1. **Make the user write per-user allowlists by hand.** This is what
   Gmail Filters has shipped since 2004. The data is in: most users have
   under 5 filters, and inboxes are still drowning. Configuration is a
   tax users won't pay.
2. **Ship a global "famous brands" allowlist.** Bloomberg in, BCC in,
   Substack in, etc. This is wrong for half your users (User B above)
   and forever stale.
3. **Ask the user about every single one.** Doesn't scale. Defeats the
   "set and forget" promise.

All three options collapse the product back to either "configure 200
filters yourself" or "approve 1000 mails one by one." Nobody wants either.

### How an LLM agent handles intent

The agent's review screen turns the *act of approving* into the data that
encodes the user's intent. That's the loop:

- The model proposes a batch of "looks-like-junk" candidates.
- The user spends 30 seconds checking boxes.
- Their selections **are** their intent — captured as data, not config.
- The post-run reflection observes patterns ("user kept everything from
  bloomberg.com — likely a real subscription").
- The next run can use those patterns to skip those senders entirely, or
  pre-deselect them on the review screen.

So the AI is doing two distinct things here:

- **Reading natural language** in subject and snippet (the bit that even
  a perfect classifier already does for us in this thought experiment).
- **Compressing the user's intent into a model the agent can reuse** —
  i.e. learning from a few examples instead of a config file.

Filters cannot do the second one. There is no rule you can write today
that means "treat senders the user has positively kept across multiple
runs as exempt from future flagging" — not without first inventing a
preference store and a feedback loop, at which point you have re-invented
the agent.

> **This is the centre of gravity for the whole product.** Classification
> is a commodity. *Intent inference is the moat.*

---

## 3. The thing rules can never do: *plan a bounded run*

Even if every email were perfectly classified, the agent still has to
decide *what to do, when, and how much*:

- How far back to scan? 1 day, 30 days, 6 months?
- What page size to request from Gmail (latency vs quota)?
- When to stop — hit cap? exhausted window? rate-limited?
- How many candidates to send to the validator in one batch (cost vs
  context window)?
- Should we call the unsubscribe POST endpoint, or just label, or trash?
- If 100 messages from one sender all flagged, do we batch-action them or
  ask the user per-sender?

These are **decisions about behaviour**, not facts about emails. Rules
engines do not make decisions; they execute fixed pipelines. An agent
loops, observes, and adapts.

In Medusa, this is the planner (`src/medusa/cognitive/planner.py`). It is
a small AI call but it sets the *shape of the run* given the user's caps,
inbox size, and scan window. If you remove it you have to hard-code a
single strategy that works badly for both "I have 50 mails this week" and
"I have 8000 mails I never cleaned up."

### Why this is *agent loop* territory and not just "another model call"

The planner's output isn't an answer the user reads. It's a control
signal that the rest of the system *follows*. That's the definition of
agency: model output is wired into action, not into a chat box.

A pure classifier never makes a `gmail.move()` call. An agent does — and
therefore needs to decide *when, how, how often, and with what
safeguards*. The whole gateway architecture — sensitivity tiers,
idempotency cache, write caps, audit log — exists *because* the agent is
making decisions about what to *do*, not just what mail *is*.

---

## 4. The thing rules can never do: *talk to the human*

Imagine the run finishes. Two possible UIs:

**Rules-only:**
```
Scanned 1284. Flagged 87. Moved 50. Failed 37 (write_cap).
```

**Agent:**
> *"Out of 1284 emails this past month I flagged 87 as marketing or
> bulk newsletters. The most common senders were promotional retail
> chains you haven't replied to in over six months. I left Bloomberg
> alone — you've opened it on most days, so I assumed you want to keep
> it. I hit the 50-mail cap before finishing; if you'd like, raise the
> cap or run me again to clear the rest. Three of the unsubscribes
> bounced (the sender's URL was unreachable) — those are listed in
> `commits.jsonl` and worth deleting manually."*

The narrative *is* the product. Three things matter here:

1. **Trust.** A non-technical user cannot audit a stats dump but they
   can audit a paragraph. The model explaining its choices is the only
   way the user feels safe enough to keep granting write access.
2. **Discoverability.** The user learns what the agent can do by reading
   the report, not by reading documentation. That's onboarding for free.
3. **Feedback channel.** The user can disagree with the report ("no,
   actually Bloomberg should go") and that disagreement becomes input
   for the next run.

Filter scripts can't generate this. Templated text generators ("printf
'%d moved'") can't generate this. Only a model that reads the run's
context and writes prose can. This is Tier 4 in Medusa
(`src/medusa/cognitive/post_run.py`).

---

## 5. The thing rules can never do: *compose tools under uncertainty*

Once the agent decides to act, it discovers the world is messy:

- The RFC 8058 unsubscribe endpoint returns 200 (good), 403 (your IP is
  blocked), 404 (sender lied about the URL), 429 (too fast), 503
  (sender's server is down), or redirects you to a CAPTCHA.
- The `move_to_label` call hits an idempotency cache: this exact action
  may have already happened in the last 24 hours.
- The write cap may exhaust mid-batch, and the agent must decide whether
  to checkpoint, abort, or finish what it can.
- Some senders advertise both `mailto:` and `https:` unsubscribe — pick
  the safer one (Medusa picks `https://` only).
- Some senders inject `List-Unsubscribe` headers on outbound human
  replies (yes really — some CRMs do this); the agent must reject those
  even though the heuristic flagged them.

Each of those is a **runtime decision**: outcome of the previous tool
call influences the next action. That's an agent loop. A rules engine
cannot do this without re-implementing one. (And by then you've built
the agent.)

---

## 6. The thing rules can never do: *get better with use*

Rules are static. You write them once; they do exactly that, forever.

An agent has a feedback loop:

- Run completes → user reviews → reflection captures patterns → next
  planner sees the patterns → behaviour adapts.

This is partly aspirational in current Medusa (the reflection writes a
text summary; it is not yet fed back as structured preferences) but the
**architecture** supports it: every run writes a `report.json` with the
LLM's reflections, and the planner is a model call that could ingest
prior reports.

This is also the only sustainable answer to "what about new types of
spam?" — rules need re-writing per attack pattern; a model trained on
recent text generalises to new patterns the rule writer didn't
anticipate.

---

## 7. Capability matrix: what each layer adds

Putting it all together, here is what a *rules-only*, *AI-only* (no
agent), and *agent-shaped* system can each do:

| Capability | Rules + Gmail API | One-shot AI call | Agent loop |
|------------|-------------------|------------------|------------|
| Classify "is this a newsletter?" | ✅ (by assumption) | ✅ | ✅ |
| Decide if *this user* wants this newsletter | ❌ | ⚠️ static guess | ✅ from review history |
| Plan a bounded scan adaptively | ❌ | ❌ | ✅ |
| Explain in plain English what was done | ❌ | ✅ | ✅ |
| Retry, backoff, branch on tool errors | ❌ partial | ❌ | ✅ |
| Maintain caps / idempotency / audit | ✅ bookkeeping | n/a | ✅ |
| Improve across runs without code changes | ❌ | ❌ | ✅ |
| Onboard a new user with zero config | ❌ | ⚠️ | ✅ |

So the precise answer to your question:

- **AI is needed** anywhere the system must read natural language *or*
  model an individual user's intent. (Rows 2, 4 above.)
- **Agent is needed** anywhere the system must make sequential decisions
  about *what to do next given prior observations* — planning, retrying,
  escalating, reflecting, and especially *learning intent across runs*.
  (Rows 3, 5, 7, 8 above.)

Strip AI out of Medusa: you have a deterministic mover with hand-written
allowlists. It works for one carefully-configured user. It does not
scale.

Strip the agent loop out but keep AI: you have a one-shot classifier with
a chatty UI. It tells you what each mail is but doesn't *do* anything
safely about it across runs.

You need both.

---

## 8. The business case

This is the part that matters for "why does this exist as a product."

Rules + Gmail API has been possible since literally 2004. Gmail Filters,
Sieve scripts, IMAP rules — all already exist, all free, all unused at
scale. **If rules were enough, the inbox crisis would have been solved
two decades ago.** It wasn't. So the question is: what does AI + agent
unlock that rules couldn't?

### a) Configuration burden → the "no setup" promise

- Rules require the user to write them. Most users won't.
- An agent can infer preferences from a 30-second review session per
  run.
- **Product framing:** *"No filters to write. Approve once and I learn."*

This is the difference between "Gmail filters" and a product. Gmail
filters have ~zero adoption among non-power-users. The agent loop is the
only known way to lower the configuration tax to zero.

### b) Personalisation → the differentiator

- Bloomberg subscribers and Bloomberg ignorers receive identical mail.
- Rules cannot tell them apart without per-user input.
- Models *can*, by observing the user's confirm/deny actions over runs.
- **Product framing:** *"The longer you use it, the better it knows
  you."*

This is also the data moat. After 10 runs, the agent has labelled
training data for *that user* — competitor scripts can't replicate it
without convincing the user to start over.

### c) Trust → the irreversible-action permission

- A rules engine that silently moves 421 mails to trash will lose its
  user the moment one important one gets caught. (We have seen this
  exact bug in the Medusa logs.)
- An agent that *explains* every decision, *shows* the candidates before
  acting, and *never* permanently deletes makes the trust model
  recoverable.
- **Product framing:** *"Every action has a reason in plain English, and
  every action is reversible."*

In Medusa specifically: there is no `delete_message` tool, only `trash`
(reversible for ~30 days), and the cleanup screen requires explicit
approval per batch. None of that is AI — but the trust posture only
matters because the AI is the one *suggesting* the actions.

### d) Defensibility → the moat

- Rule sets and regex are public goods. Anyone can copy them.
- The pipeline (heuristic → SLM → big LLM → human review → reflection)
  is *not novel per stage*, but is novel as a system.
- The TUI + audit log + cap/sandbox + per-user reflection is a *product*,
  not a script. It is not copy-pasteable in a weekend.

### e) Privacy posture → who you can sell to

- The local SLM tier (`gemma3:4b` on Ollama) means most user content
  never leaves the machine.
- Only flagged candidates' metadata reaches the cloud LLM, in batched
  form, with no body text.
- This is sellable to enterprise, healthcare, legal, and EU customers
  who cannot ship mail bodies to OpenAI.
- **Product framing:** *"Local-first AI. Your inbox never goes to
  OpenAI."*

A rules-only product cannot make this claim because it has no AI to
brag about.

---

## 9. So when does AI become necessary, and when does the *agent* become necessary?

A clean two-line answer to use in a pitch:

> **AI** is necessary the moment "is this junk?" is replaced by "does
> *this user* want this gone?". That is a language + intent question,
> not a metadata one — rules cannot reach it even at 100% classification
> accuracy.
>
> **Agent** is necessary the moment "tell me what each email is" is
> replaced by "manage my inbox over time, safely, without me writing
> rules." That requires planning, retrying, explaining, and learning —
> i.e. a loop, not a single model call.

Or: classification gives you a *fact*; intent gives you an *action*; an
agent gives you a *relationship*.

---

## 10. The 60-second pitch

> Filters can tell you what an email *is*. They cannot tell you what
> *you* want done with it. Bloomberg, BCC, Substack, your friend's
> blog — all newsletters. Only you know which to keep. Even a 100%
> accurate classifier doesn't help with that.
>
> Rules also cannot decide what to do next when a tool call fails, when
> the write cap exhausts mid-run, or when a sender's unsubscribe URL
> redirects to a CAPTCHA. They cannot explain in plain English what
> just happened, and they cannot get better next week without a code
> change. All of those are agent capabilities.
>
> So Medusa uses AI exactly where rules hit a ceiling: judging user
> intent and writing the natural-language summary the user trusts. And
> Medusa uses an agent loop exactly where one-shot AI hits a ceiling:
> planning a bounded run, composing tools across failures, and learning
> from each session.
>
> Rules + Gmail API is a script. AI without an agent is a chat about
> your email. AI + agent + Gmail API is a product that manages an inbox
> the way you would, if you had time.

---

## 11. Companion doc

This doc handles the strong-form sceptic ("rules are 100% accurate").
For the weaker but more common version ("rules are usually good enough,
where do they actually fail in practice?"), see [why-ai.md](./why-ai.md).
