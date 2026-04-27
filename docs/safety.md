# Safety

## Non-goals (deliberately out of scope for v0.1)

- Multi-tenant infrastructure (Supabase / RLS / per-tenant policy editor).
- HTTP gateway, OAuth callback service, approval queue.
- Web or admin UI.
- LLM-as-controller dynamic agent loop (deferred to v0.2).
- Connectors beyond Gmail.
- Deletion or destructive operations on mail.
- Clicking arbitrary unsubscribe links in HTML bodies (RFC 8058 only -- vendor-published, DKIM-signed, HTTPS-only URIs).
- Per-call billing or rate-limit enforcement against external usage.
- Continuous learning / SLM fine-tuning.

## Safety control matrix

| # | Control | Where enforced |
|---|---|---|
| 1 | Sensitivity tagging + write confirmation | `gateway.py` step 2 + `cli.py` confirm prompt |
| 2 | Hard `Unsubscribe` label allowlist | `gateway.py` step 3 + tool schema enum |
| 3 | OAuth scope = `gmail.modify` only (no delete, no send) | `mcp_servers/gmail/oauth.py` |
| 4 | Fernet-encrypted token at rest | `vault.py` |
| 5 | JSON Schema validation pre-dispatch | `gateway.py` step 1 |
| 6 | Dry-run by default; explicit `--commit` to write | `cli.py` |
| 7 | Per-run write cap (default 50) | `gateway.py` step 2 |
| 8 | Idempotency cache (24h TTL) | `gateway.py` step 5 + `idempotency.py` |
| 9 | JSONL audit trail; never plaintext args | `gateway.py` step 7 + `audit.py` |
| 10 | Process isolation; access token via env, never argv | `cli.py` shim spawn |
| 11 | RFC 8058 URI must come from observed `List-Unsubscribe-Post` header | `gateway.py` step 4 |
| 12 | SLM low-confidence flags escalate to validator (never auto-committed) | `cognitive/classifier.py` |
