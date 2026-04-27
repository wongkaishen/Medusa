# Architecture

## Topology

```
                medusa CLI
                    |
                    v
          Cognitive Pipeline (deterministic orchestrator)
            Plan -> Scan -> Heuristic -> SLM Classify ->
            Validate -> Review -> Commit -> Post-Run Intelligence
                |
                v
            Medusa Gateway (in-process)
              schema validate
              sensitivity tag
              label allowlist
              URI allowlist (RFC 8058)
              write cap
              idempotency
              audit append
                |
                v MCP / stdio (JSON-RPC)
            Gmail MCP Shim (subprocess)
              list_messages
              get_message
              move_to_label
              trigger_rfc8058_post
                |
                v HTTPS
            Gmail REST API
```

## Process model

Two processes:

- **Main CLI process** carries the orchestrator, gateway, cognitive primitives, vault, audit, and idempotency cache.
- **Gmail MCP shim** is a Python subprocess speaking MCP over stdio. The OAuth access token is injected via environment variables only (never argv). The shim handles its own 401 refresh and re-emits rotated tokens to the parent.

Stdio MCP is the right transport for v0.1: no port allocation, no CORS, the canonical local-tool path. The MCP layer is real, so when a future version moves to HTTP-fronted gateway the shim moves over without code changes.

## Two-tier LLM

| Tier | Model | Use | Volume per run |
|---|---|---|---|
| SLM (on-prem) | Ollama (`gemma3:4b` default) | Per-message classification of `uncertain` heuristic bucket | ~50-300 local calls |
| Big LLM | Anthropic | Plan, validate (FP sweep), post-run intelligence | 3-4 API calls |

The big LLM never sees raw email bodies. It receives a compressed table for validation, and aggregate stats for post-run intelligence.

## End-to-end flow (9 stages)

0. **Bootstrap** -- decrypt token, spawn shim, MCP handshake.
1. **Plan** (1 big-LLM call) -- bounded plan persisted to `plan.json`.
2. **Scan** (deterministic) -- gateway-mediated paginated scan; lazy headers + snippet only.
3. **Heuristic pre-pass** -- RFC 2369 + bulk-domain rules; resolves 60-70% for free.
4. **SLM classification** -- per-message verdict + confidence on `uncertain`.
5. **Big-LLM validation** -- tabular FP sweep (1-2 calls).
6. **Review** -- dry-run by default, `--commit` prompts Y/N.
7. **Commit** -- `move_to_label`, optional `trigger_rfc8058_post`.
8. **Post-Run Intelligence** -- merged synthesis + reflection in 1 call.
9. **Persist & exit** -- `~/.medusa/runs/<run_id>/` with full artefacts.

## Cost shape

| Stage | Calls | Token cost |
|---|---|---|
| Plan | 1 big-LLM (~1K tok) | ~$0.005 |
| Heuristic | 0 | free |
| SLM classify | ~300 local | free |
| Validate | 1-2 big-LLM (~3K tok) | ~$0.015 |
| Post-Run Intelligence | 1 big-LLM (~1.5K tok) | ~$0.008 |
| **Total** | **~4 big-LLM, ~5.5K tok** | **<$0.05/run** |
