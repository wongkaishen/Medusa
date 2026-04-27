# Medusa — Architecture & Tech Stack

> Hybrid neuro-symbolic agentic email pipeline.
> v0.1 — Gmail unsubscribe agent with TUI + cleanup workflow.

This document is a single-page overview meant to give a friend or reviewer the
full picture: what the system does, how the pieces fit together, what the agent
actually decides, and what guardrails keep it safe.

---

## 1. What it is, in one paragraph

Medusa scans your Gmail for promotional / newsletter mail, classifies each
message with a layered cascade of cheap-then-expensive models (regex
heuristics → small local LLM → big cloud LLM as a final-pass validator), shows
the candidate list in a Terminal UI, and — only after you approve — moves the
selected messages out of your inbox to an `Unsubscribe` label and (optionally)
fires the RFC 8058 one-click *unsubscribe* HTTP POST that the sender published
in its own headers. A second, separate "cleanup" workflow lets you walk the
already-vetted `Unsubscribe` label and Trash messages from there — never from
raw inbox categories — so a misclassification can never delete personal mail.

---

## 2. Top-level system diagram

```mermaid
flowchart LR
    User([You])
    subgraph Local["Your machine"]
        TUI["Medusa TUI<br/>(Textual app)"]
        Orch["Orchestrator<br/>(cognitive pipeline)"]
        GW["Gateway<br/>(security boundary)"]
        MCP["Gmail MCP shim<br/>(subprocess, stdio)"]
        Vault["Vault<br/>(Fernet-encrypted token)"]
        Ollama["Ollama daemon<br/>(local SLM)"]
        Files["~/.medusa/<br/>runs/ · audit.jsonl<br/>idempotency.db"]
    end
    subgraph Cloud["Cloud services"]
        GAPI["Gmail REST API"]
        Big["Big LLM<br/>Gemini 2.5 Flash<br/>or Claude Haiku 4.5"]
        Senders["Sender unsub endpoints<br/>(RFC 8058)"]
    end

    User --> TUI --> Orch --> GW --> MCP -->|HTTPS| GAPI
    Orch --> Ollama
    Orch -->|HTTPS| Big
    GW --> Files
    MCP --> Vault
    GW -. RFC 8058 POST .-> Senders
```

**Three running processes per session:**

1. **Main Python process** — Click CLI / Textual TUI / Orchestrator / Gateway / Vault.
2. **Gmail MCP subprocess** — spawned over stdio with `python -m medusa.mcp_servers.gmail.server`. Holds the OAuth credentials and is the only thing that calls the Gmail API.
3. **Ollama daemon** — locally on `http://localhost:11434`, optional but the default SLM provider.

---

## 3. The agent: cognitive pipeline

This is the core of Medusa. It's a deliberate cascade — cheapest model first,
biggest model only on hard cases, human review last.

```mermaid
flowchart TD
    A["1 · Plan<br/>Big-LLM picks<br/>scan_pages × page_size"] --> B
    B["2 · Scan<br/>Gmail list_messages<br/>+ headers + snippet"] --> C
    C{"3 · Heuristic<br/>regex on sender<br/>+ List-Unsubscribe<br/>+ bulk domain"}
    C -->|clear_promo| E
    C -->|uncertain| D["4 · SLM classify<br/>(Ollama / gemma3:4b)<br/>verdict + confidence"]
    D -->|flag| E["5 · Big-LLM Validator<br/>tabular false-positive sweep<br/>final approve / reject"]
    D -->|keep| K[(kept)]
    E --> F["6 · Review<br/>TUI multi-select<br/>(human in the loop)"]
    F -->|user picks subset| G["7 · Commit<br/>move_to_label · Unsubscribe<br/>(+ RFC 8058 POST optional)"]
    G --> H["8 · Post-run reflection<br/>Big-LLM summary<br/>+ structured stats"]
```

**Why the cascade matters.** A naive build would just hand every email to the
big LLM and call it a day — slow, expensive, and gives the LLM authority over
deletion. Medusa instead pushes the *easy* decisions down to free regex /
free local SLM, only escalating ambiguous cases to the cloud LLM, and the LLM
*never* gets the final word — it produces a candidate list that you review.

| Stage     |       Who r u         | Cost             | What it decides                                                 |
|-----------|-----------------------|------------------|-----------------------------------------------------------------|
| Plan      | Big LLM               | 1 call           | Pagination & batch sizes for the run |
| Scan      | Gmail API             | many             | Pull message metadata + headers |
| Heuristic | local Python          | 0                | Obvious promo (bulk domain + List-Unsubscribe header) |
| SLM       | Ollama (local)        | 0                | Borderline cases; emits `flag` / `keep` + confidence |
| Validator | Big LLM               | 1 call per batch | False-positive sweep; rejects personal/transactional |
| Review    | **You**               |         —        | Final yes/no per message |
| Commit    | Gmail API             | 1 call per move  | Apply label or trash |
| Post-run  | Big LLM               | 1 call           | Plain-English summary + reflection |

---

## 4. Security architecture: the Gateway

Every tool call from the agent goes through one chokepoint: `Gateway.call()`.
Defence in depth, in this order:

```mermaid
flowchart LR
    Caller["Orchestrator / Cleanup<br/>says 'do X'"] --> S1
    S1["1 · JSON-Schema validate args"] --> S2
    S2["2 · Sensitivity tier<br/>read · write · send"] --> S3
    S3["3 · Write-cap check<br/>max_writes_per_run"] --> S4
    S4["4 · Label allowlist<br/>(only 'Unsubscribe')"] --> S5
    S5["5 · RFC 8058 URI must<br/>come from this msg's headers"] --> S6
    S6["6 · Idempotency cache<br/>SHA-256(name + args)"] --> S7
    S7["7 · Dispatch to MCP shim"] --> S8
    S8["8 · Audit log<br/>(success, ms, hashed args)"]
```

**What this rules out, by design:**

- The LLM can never widen the move target — schema pins `label` to the literal
  `"Unsubscribe"` enum and the gateway re-checks it.
- The LLM can never POST to an unsub URL it hallucinated — the URI must have
  been *observed* in that exact message's `List-Unsubscribe` header during scan.
- A model bug or prompt injection can't blow past the per-run write quota.
- A retried tool call doesn't double-move a message (idempotency cache).
- There is **no permanent-delete tool** in the catalog. Trash is reversible
  (Gmail auto-purges after ~30 days). A dedicated test asserts no
  `delete_message` / `permanent_delete` / `purge_message` tool ever ships.

---

## 5. The 5 tools the agent has access to

Defined in `src/medusa/tools.py`, registered in the Gmail MCP shim, validated by
the Gateway.

| Tool | Sensitivity | Purpose |
|------|-------------|---------|
| `list_messages` | read | Search Gmail with a query string; returns ids + headers + snippet |
| `get_message` | read | Fetch full body of one message (rarely used) |
| `move_to_label` | write | Add `Unsubscribe` label, remove `INBOX` (i.e. archive). Label name pinned by schema. |
| `trash_message` | write | Move message to Gmail Trash. Reversible until auto-purge. |
| `trigger_rfc8058_post` | send | POST `List-Unsubscribe=One-Click` to the sender's published URI. Gated on the URI being one this run actually saw in headers. |

Read tools have no quota. Write/send tools are quota'd via `max_writes_per_run`
(default 50) so a single bad run can't go on a rampage.

---

## 6. TUI architecture

```mermaid
flowchart TB
    subgraph App["MedusaApp (Textual, asyncio)"]
        Home["HomeScreen<br/>r·u·a·p·c"]
        Run["RunConfigScreen"]
        Dash["DashboardScreen<br/>(live counters)"]
        Review["ReviewScreen<br/>(DataTable, multi-select)"]
        Cleanup["CleanupScreen<br/>(label cleanup + trash)"]
        Auth["AuthScreen<br/>(keygen, OAuth)"]
        Past["PastRunsScreen"]
    end

    Worker["WorkerThread<br/>(daemon, runs Orchestrator)"]
    Q["asyncio.Queue<br/>(stage events)"]
    Gate["SelectionGate<br/>(threading.Event)"]

    Home -.->|push| Run
    Home -.->|push| Cleanup
    Home -.->|push| Auth
    Run -- start --> Worker
    Worker -- Plan/Scan/.../Commit events --> Q --> Dash
    Worker -- 'select_for_commit' (blocks) --> Gate
    Dash -- "on validation done" --> Review
    Review -- ids selected --> Gate
    Gate -- ids --> Worker
```

**Threading.** The orchestrator is fully synchronous; Textual is asyncio. The
TUI bridges them: a daemon thread runs the orchestrator and pushes
`StageEvent`s into an asyncio queue (via `loop.call_soon_threadsafe`). When the
orchestrator hits the human-review gate, it blocks on a `threading.Event`; the
review screen submits the user's selected ids and unblocks the worker.

**What's reused.** The cleanup workflow uses a separate `CleanupSession` with
the same MCP shim, gateway, and audit pipeline — no LLM calls — so it benefits
from the same write cap, idempotency cache, and audit trail without
re-implementing them.

---

## 7. Storage & artefacts

```
~/.medusa/
├── credentials.json              Fernet-encrypted OAuth token (single profile today)
├── audit.jsonl                   Per-tool-call audit (run_id, success, ms, args hash)
├── idempotency.db                SQLite cache of recent successful writes (24h TTL)
└── runs/<timestamp>_<hex>/
    ├── plan.json                 Big-LLM's chosen pagination + batch sizes
    ├── classifications.jsonl     One row per message: heuristic OR slm verdict
    ├── validation.json           Big-LLM validator raw responses + parsed approvals
    ├── report.md                 Either dry-run table or post-run reflection
    ├── commits.jsonl             Per-message outcome of move / trash / RFC 8058
    ├── gmail-mcp.log             Subprocess stderr (silent unless something breaks)
    └── cleanup.txt               Marker present iff this run was a cleanup pass

Project root (config & secrets):
├── .env                          MEDUSA_KEY, GOOGLE_API_KEY, OAuth client id+secret
├── medusa.toml                   Optional; overrides for caps, providers, models
└── medusa.toml.example           Template
```

Every meaningful action is recorded as JSONL — easy to grep, easy to diff
across runs, easy to prove what happened to whom.

---

## 8. Tech stack

```mermaid
flowchart TB
    subgraph Lang["Language & runtime"]
        Py["Python 3.11+ · asyncio · threading"]
    end
    subgraph CLI_TUI["CLI / TUI"]
        Click["Click (CLI groups + flags)"]
        Textual["Textual ≥ 0.80<br/>(TUI app + DataTable + ModalScreen)"]
        Rich["Rich (console rendering)"]
    end
    subgraph Agent["Agent / LLM"]
        MCP["MCP Python SDK<br/>(stdio client + server)"]
        Anthropic["anthropic SDK<br/>(Claude Haiku 4.5)"]
        GenAI["google-genai SDK<br/>(Gemini 2.5 Flash, thinking_budget=0)"]
        OllamaLib["ollama Python client<br/>(gemma3:4b default)"]
    end
    subgraph Data["Data / config"]
        Pydantic["Pydantic v2 (config, models)"]
        JSchema["jsonschema (tool I/O)"]
        Sqlite["SQLite (idempotency)"]
    end
    subgraph Sec["Security"]
        Crypto["cryptography.fernet<br/>(token encryption at rest)"]
        OAuth["google-auth-oauthlib<br/>(installed-app flow)"]
        GoogApi["google-api-python-client<br/>(Gmail REST)"]
    end
    subgraph Test["Testing"]
        Pytest["pytest, pytest-asyncio<br/>+ Textual.Pilot"]
        Freeze["freezegun (deterministic time)"]
    end

    Lang --> CLI_TUI --> Agent --> Data
    Lang --> Sec
    Lang --> Test
```

| Layer | Choice | Why |
|------|--------|-----|
| Runtime | Python 3.11+ | `tomllib` in stdlib, modern type unions |
| CLI | Click | Idiomatic command groups + flags |
| TUI | Textual + Rich | Async, mature DataTable, has Pilot for tests |
| Agent transport | Model Context Protocol (MCP) | Tool calls are isolated in a subprocess; sandbox-friendly |
| Big LLM | Gemini 2.5 Flash *or* Claude Haiku 4.5 | Cheap, fast, JSON-good. Picked at runtime via `medusa.toml` |
| Small LLM | Ollama running gemma3:4b locally | Free, offline, privacy-preserving for the bulk of mail |
| Config | Pydantic v2 + TOML | Defaults in code, overrides in `medusa.toml` |
| Storage | JSONL + SQLite | Greppable audit, fast idempotency lookups |
| Token at rest | Fernet (cryptography) | Symmetric, authenticated, tiny |
| OAuth | google-auth-oauthlib | Installed-app loopback flow; no client credentials shipped |
| Testing | pytest + Textual Pilot | 80+ tests; UI tests drive keystrokes |

---

## 9. External services it talks to

| Service | Protocol | Purpose | Authentication |
|---------|----------|---------|----------------|
| Gmail REST API | HTTPS | List, fetch, label, trash messages | OAuth 2.0 access + refresh token |
| Google Identity (oauth2.googleapis.com) | HTTPS | Refresh expired access token | Refresh token |
| Gemini API (`generativelanguage.googleapis.com`) | HTTPS | Plan, validate, post-run reflection | API key |
| Anthropic API (alternative big LLM) | HTTPS | Same role as Gemini | API key |
| Ollama daemon (localhost) | HTTP | Per-message SLM classification | None (loopback) |
| Sender unsub endpoints | HTTPS POST | RFC 8058 one-click | None — URI must have come from message headers |

---

## 10. Run lifecycle (commit run, with TUI)

```mermaid
sequenceDiagram
    participant U as You
    participant TUI as Textual App
    participant W as Worker thread
    participant O as Orchestrator
    participant GW as Gateway
    participant MCP as Gmail MCP shim
    participant SLM as Ollama
    participant Big as Big LLM
    participant G as Gmail API

    U->>TUI: medusa → Run → Start (--commit)
    TUI->>W: spawn WorkerThread
    W->>O: orch.run()
    O->>Big: plan(...)
    Big-->>O: { scan_pages, page_size }
    O->>GW: list_messages(...) ×N
    GW->>MCP: stdio call
    MCP->>G: users.messages.list / get
    G-->>MCP: messages + headers
    MCP-->>GW: payload
    GW-->>O: payload (+ audit row)
    O->>O: heuristic bucket
    O->>SLM: classify uncertain
    SLM-->>O: verdict + confidence
    O->>Big: validator batch
    Big-->>O: { approved, rejected }
    O->>TUI: ValidationCompleteEvent
    TUI->>U: Review screen (DataTable)
    U->>TUI: pick subset, press Commit
    TUI->>W: SelectionGate.submit_selection(ids)
    loop for each selected id
      O->>GW: move_to_label(id, "Unsubscribe")
      GW->>MCP: stdio call
      MCP->>G: users.messages.modify
      G-->>MCP: ok
      O->>TUI: CommitResultEvent (+stats)
    end
    O->>Big: post_run(stats)
    Big-->>O: report
    O->>TUI: RunCompleteEvent
    TUI->>U: report.md rendered + artefacts path
```

For the **Cleanup** workflow the path is shorter: no LLMs, no plan/validate.
The screen calls `list_messages?q=label:Unsubscribe -in:trash` page by page,
you multi-select, confirm, and each selected id goes through
`Gateway.call("trash_message", …)` with the same write-cap + idempotency +
audit guarantees.

---

## 11. What's deliberately not in v1

- **No permanent-delete tool.** Trash only. Reversible.
- **No multi-tenant / multi-account profiles.** Single OAuth credential per
  install. (Designed; not yet implemented.)
- **No background daemon.** Each run is interactive; nothing schedules itself.
- **No outbound email.** The agent never sends or replies; the only writes are
  Gmail label changes and one-click unsub POSTs.
- **No fine-tuned models.** Off-the-shelf Gemini / Claude / gemma3.
- **No mobile or web UI.** Terminal only.

---

## 12. The pitch in two sentences

> Medusa is an inbox-decluttering agent that's deliberately conservative:
> regex first, local LLM second, cloud LLM only as a final-pass validator,
> and a human is always the last reviewer. Every irreversible write goes
> through one auditable security gateway with a fixed allowlist, a per-run
> quota, and an idempotency cache — so even a hallucinated plan can't do
> more damage than archiving the wrong newsletter.
