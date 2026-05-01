# Header-less bulk-mail detection

**Status:** Proposed
**Date:** 2026-04-30
**Scope:** Detection only (Problem 1). Action layer for header-less senders is deferred to a follow-up spec.

## Problem

Medusa's classification pipeline relies on the RFC 2369 `List-Unsubscribe` header as the primary signal that a message is bulk mail. When the header is absent, the message falls through to the local SLM (Gemma 3:4B), which sometimes mis-classifies notification mail as personal correspondence.

A concrete failure was observed on run `2026-04-28T14-18-06_e927a1`, message `19dd4079e8356ffb`:

- Sender: `Reddit <noreply@redditmail.com>`
- Subject: `"How bad is it to ice skate on rentals?"`
- SLM verdict: `keep` @ 0.95 confidence — *"Question about ice skating; appears to be a personal inquiry."*

Direct inspection of the message via `scripts/inspect_message_headers.py 19dd4079e8356ffb` confirmed the message has **no** `List-Unsubscribe`, `Precedence`, `Auto-Submitted`, `Reply-To`, or `Sender` header — Reddit ships notification mail with all standard bulk-mail signals stripped, presumably so the mail feels personal and gets opened. Gmail's "Unsubscribe" UI button on this email is body-extracted, not header-derived.

This pattern is not Reddit-specific: Quora, Pinterest, Medium, and many in-house mailers behave similarly.

## Goal

Recover the bulk-mail signal for header-less senders without:

- Pretending Medusa can perform unsubscribe actions it cannot (out of scope; that's the future manual-queue work).
- Spending Gmail API calls on messages that already have a clear signal.
- Touching the SLM prompt or token cost in this iteration.

## Non-goals

- **Manual-queue UI** in the Review TUI. The body-extracted URL is stored on `Message`/`ValidatorRow` so a future change can render it, but rendering is not in this spec.
- **SLM prompt enrichment** with body content. Considered and deferred — earlier-stage heuristics close the gap with less complexity.
- **Browser automation** of unsubscribe pages. Explicitly rejected by the user; safety and per-page fragility outweigh the value.
- **Retroactive reclassification** of past run artefacts.

## Design

### Pipeline change

```
Today:  metadata fetch → header check → SLM → validator
After:  metadata fetch → header check → noreply check → body fetch + link scan → SLM → validator
                          ↑ free        ↑ free          ↑ 1 API call (only if first two miss)
```

The two new checks short-circuit to `CLEAR_PROMO` (the same bucket as `List-Unsubscribe` today), routing matched messages straight to the big-LLM validator and bypassing the SLM. The validator is the safety net for false positives.

### Per-message data flow

1. Header check: `List-Unsubscribe` present? → `CLEAR_PROMO` *(existing)*
2. **NEW** local-part check: From's local-part token-set intersects `_NOREPLY_TOKENS`? → `CLEAR_PROMO`
3. **NEW** body extraction: fetch message with `format=full`, scan body HTML/text for an unsubscribe link
   - Found → `CLEAR_PROMO` + attach `body_unsub_uri` to the `Message`
   - Not found → fall through
4. Otherwise → `UNCERTAIN` → SLM *(existing)*

### `_NOREPLY_TOKENS` (medium tier)

```python
_NOREPLY_TOKENS = frozenset({
    "noreply", "no-reply", "donotreply", "do-not-reply", "do_not_reply",
    "notifications", "news", "newsletter", "updates", "mailer", "mail",
    "bounce",
})
```

Matching rule (two passes, OR-combined):

1. **Unsplit pass** — lowercase the entire local-part and check membership in `_NOREPLY_TOKENS`. This catches multi-segment tokens like `no-reply` and `do-not-reply` exactly.
2. **Split pass** — split the local-part on `.`, `-`, `_`; lowercase each segment; check for non-empty intersection with `_NOREPLY_TOKENS`. This catches compound names like `news.team` or `team.news`.

A match in either pass classifies as `CLEAR_PROMO`.

| Local-part | Unsplit pass | Split pass | Match? |
|---|---|---|---|
| `noreply` | hits (`noreply` ∈ set) | hits | yes |
| `no-reply` | hits (`no-reply` ∈ set) | misses (`{no, reply}` ∉ set) | yes |
| `do-not-reply` | hits (`do-not-reply` ∈ set) | misses (`{do, not, reply}` ∉ set) | yes |
| `notifications` | hits | hits | yes |
| `notmyrealnoreply` | misses | misses (`{notmyrealnoreply}` ∉ set) | no |
| `news.team` | misses (`news.team` ∉ set) | hits (`news` ∈ set) | yes |
| `team.news` | misses | hits (`news` ∈ set) | yes |
| `support` | misses | misses | no (medium tier excludes `support`) |

Neither `no` nor `reply` is in the token set on its own, so the split pass cannot falsely match a personal address that happens to contain those segments.

### Body link detection

In `mcp_servers/gmail/tools.py`, add:

```python
def extract_body_unsubscribe_uri(message_full: dict) -> str | None:
    """Return the first unsubscribe URL found in the message body, or None."""
```

Implementation:

1. Walk `message_full["payload"]` recursively to collect parts with `mimeType` `text/html` or `text/plain`.
2. For each HTML part, base64url-decode the body, parse with stdlib `html.parser`, walk all `<a>` tags. Return the first `href` whose anchor text *or* href value contains case-insensitive `unsubscribe`.
3. If no HTML part yielded a hit, fall back to a regex over text parts: `re.search(r'https?://\S*unsubscribe\S*', body, re.I)`.
4. Return `None` if nothing matches.

Only return `https://`/`http://` URIs. Strip trailing punctuation (`.`, `,`, `)`, `>`, `]`).

### Components touched

| File | Change | Approx. size |
|---|---|---|
| `src/medusa/heuristics.py` | Add `_NOREPLY_TOKENS` and the local-part branch in `classify_heuristic`. Add `body_unsub_uri: str \| None` field to `Message`. | ~15 lines |
| `src/medusa/mcp_servers/gmail/tools.py` | Add `extract_body_unsubscribe_uri()`. | ~30 lines |
| `src/medusa/orchestrator.py` | New `_resolve_uncertain_via_body(msg)` helper inside `_classify`, fired only when heuristic returned `UNCERTAIN`. Calls existing `get_message` gateway tool with `format=full`, then `extract_body_unsubscribe_uri`. On match, sets `msg.body_unsub_uri` and re-routes to `CLEAR_PROMO`. | ~25 lines |
| `src/medusa/cognitive/validator.py` | Add `body_unsub_uri: str \| None` column to `ValidatorRow` and the formatted table sent to the validator. | ~5 lines |

### Classification record format

`classifications.jsonl` records gain a `signal` field on heuristic-bucket entries:

```json
{"id":"...","stage":"heuristic","bucket":"clear_promo","signal":"list_unsubscribe_header"}
{"id":"...","stage":"heuristic","bucket":"clear_promo","signal":"noreply_local_part"}
{"id":"...","stage":"heuristic","bucket":"clear_promo","signal":"body_unsub_link","uri_host":"redditmail.com"}
```

`signal` is a new field; older records without it remain valid. This lets us measure post-hoc how much each new layer recovered (a few runs after merge, count records by `signal`).

### Error handling

| Failure | Behavior |
|---|---|
| Body fetch returns 4xx/5xx, network error, or timeout | Log to `gmail-mcp.log`, treat as "no link found", fall through to SLM. The heuristic stage never raises. |
| Body has no `<a>` tags and regex fallback finds nothing | Fall through to SLM (current behavior). |
| Body has multiple unsub links | Take the first. Storing all of them is YAGNI until the manual-queue UI exists. |
| `_NOREPLY_TOKENS` matches an actual transactional sender (e.g., `notifications@github.com` for a PR review) | Reaches the validator, which inspects subject/snippet and rejects with reason like `"transactional notification"`. Existing flow handles this. |

### Testing

Unit tests:

- `tests/test_heuristics.py`: extend with cases for `noreply@`, `no-reply@`, `notifications@example.com`, `mynoreply@`, `support@` (negative), `noreply.team@example.com`.
- `tests/mcp_servers/gmail/test_tools.py` (new): cases for `extract_body_unsubscribe_uri` — HTML with `<a>unsubscribe</a>` anchor text, HTML with href containing `/unsubscribe`, plaintext-only body with `https://x/unsubscribe`, body with no unsub link, multipart message.

Integration test:

- `tests/test_orchestrator.py`: a fixture message that has no `List-Unsubscribe` header, From `news@example.com`, and a body containing `<a href="https://example.com/u/abc">unsubscribe</a>`. Assert it reaches the validator queue (not the SLM) and the classification record carries `signal: "noreply_local_part"`. A second fixture: From doesn't match the noreply set, but body has a link → assert the body extraction stage matches and `signal: "body_unsub_link"`.

### Cost & performance impact

Body fetches add at most one Gmail API call per message that fails both header and noreply checks. In the user's run from `2026-04-28T14-18-06_e927a1`, of 18 classifications, 4 reached the SLM stage — so this would have added ≤4 extra calls. For typical runs (a few hundred messages, most with `List-Unsubscribe`), expect <20% extra Gmail API volume. No SLM token cost change.

### Migration / rollout

No config flags. The change ships on by default. Existing `medusa.toml` files need no edits. Past run artefacts are unaffected (new `signal` field appears only on new runs).

## Open questions

None blocking. Stretch question for the implementation phase: should the existing `bulk_sender_domains` config also be expanded with a few well-known offenders (`redditmail.com`, `quoramail.com`)? Could be done as a one-line config tweak alongside this change, but is independent of the design.
