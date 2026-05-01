 1. What Medusa is, plainly
                                                                                                                                         
  Medusa is a command-line agent that helps you unsubscribe from / trash promotional emails in Gmail, safely. You launch a terminal app (TUI), it
   scans your recent inbox, uses a layered chain of cheap-then-expensive AI to identify bulk/promotional mail, shows you a list, and only after
  you click "approve" does it actually do anything in Gmail. The "scary" actions (move, trash, one-click unsubscribe POST) all funnel through one
   security checkpoint with quotas, allowlists, and an audit log.

  It's labeled v0.1 and is a single-user, single-Gmail-account, terminal-only tool. No web UI, no daemon, no background scheduling — every run is
   interactive.    

  ---                                                            
  2. The problem it's solving (and why this design)

  The naive "AI inbox cleaner" sends every email to GPT/Claude/Gemini and asks it what to delete. That has three problems:
                                                                                                                                                 
  1. Cost — calling a frontier LLM once per email gets expensive fast.                                                                           
  2. Privacy — every subject/snippet/body leaves your machine.
  3. Authority — the LLM, which can hallucinate, gets to decide what gets deleted.

  Medusa flips this. It pushes easy decisions down to free regex/local LLM, only sends the hard cases to the cloud LLM, and the LLM never has the
   final word — it produces a candidate list that you approve in a Terminal UI. Even if the AI hallucinates, the worst it can do is suggest
  archiving the wrong newsletter — it can't act without you, can't exceed the per-run quota, and has no permanent-delete tool at all.            
                                                                                                                                               
  ---
  3. The high-level architecture
                                
  There are three running processes when Medusa is active:
                                                                                                                                                 
  ┌─────────────────────── Your machine ───────────────────────┐
  │                                                             │                                                                                
  │  [Main Python process]                                      │                                                                              
  │   • TUI (Textual)                                           │                                                                                
  │   • Orchestrator (the pipeline)                             │
  │   • Gateway (security checkpoint)                           │                                                                                
  │   • Vault (encrypted token storage)                         │                                                                              
  │                                                             │                                                                                
  │  [Gmail MCP subprocess]   ← stdio JSON-RPC                  │                                                                              
  │   • Holds the OAuth token                                   │                                                                                
  │   • Only thing that talks to Gmail REST API                 │                                                                                
  │                                                             │                                                                                
  │  [Ollama daemon]                                            │                                                                                
  │   • Local small LLM (gemma3:4b)                             │                                                                                
  │   • http://localhost:11434                                  │
  └─────────────────────────────────────────────────────────────┘                                                                                
                    │                       │                                                                                                  
                    ▼ HTTPS                 ▼ HTTPS                                                                                              
              Gmail REST API          Big LLM (Gemini or Claude)                                                                               
                                                                                                                                                 
  Why three processes, not one?                                                                                                                  
                                                                                                                                                 
  - Putting Gmail into a separate MCP (Model Context Protocol) subprocess means the AI side never directly holds OAuth credentials. The shim is  
  the only thing that ever has the token; the parent talks to it through structured JSON-RPC over stdio.                                       
  - It also means the same shim could later be reused over HTTP without changing the orchestrator — the architecture is forward-compatible.      
                                                                                                                                                 
  ---
  4. The cognitive pipeline — 8 stages                                                                                                           
                                                                                                                                                 
  This is the heart of Medusa. One scan goes through these stages in order:
                                                                                                                                                 
  ┌─────┬──────────────┬───────────────────────────────────────┬───────────────────────────────────────────────┐                                 
  │  #  │    Stage     │              Who runs it              │               What it produces                │                                 
  ├─────┼──────────────┼───────────────────────────────────────┼───────────────────────────────────────────────┤                                 
  │ 1   │ Plan         │ Big LLM (Gemini/Claude), 1 call       │ plan.json — pagination + batch sizes          │                               
  ├─────┼──────────────┼───────────────────────────────────────┼───────────────────────────────────────────────┤
  │ 2   │ Scan         │ Gmail API                             │ List of messages (headers + snippet, no body) │                                 
  ├─────┼──────────────┼───────────────────────────────────────┼───────────────────────────────────────────────┤                                 
  │ 3   │ Heuristic    │ Plain Python rules                    │ CLEAR_PROMO or UNCERTAIN per message          │                                 
  ├─────┼──────────────┼───────────────────────────────────────┼───────────────────────────────────────────────┤                                 
  │ 4   │ SLM classify │ Ollama (local), per uncertain message │ {verdict: flag/keep, confidence, reason}      │                               
  ├─────┼──────────────┼───────────────────────────────────────┼───────────────────────────────────────────────┤                                 
  │ 5   │ Validator    │ Big LLM, 1–4 batch calls              │ {approved: [ids], rejected: [{id, reason}]}   │                               
  ├─────┼──────────────┼───────────────────────────────────────┼───────────────────────────────────────────────┤                                 
  │ 6   │ Review       │ You, in the TUI                       │ Subset of ids you actually want to act on     │                               
  ├─────┼──────────────┼───────────────────────────────────────┼───────────────────────────────────────────────┤                                 
  │ 7   │ Commit       │ Gmail API, 1 call per move            │ Label applied or message trashed              │                               
  ├─────┼──────────────┼───────────────────────────────────────┼───────────────────────────────────────────────┤                                 
  │ 8   │ Post-run     │ Big LLM, 1 call                       │ Plain-English summary + reflection notes      │                               
  └─────┴──────────────┴───────────────────────────────────────┴───────────────────────────────────────────────┘                                 
                                                                                                                                               
  Total cloud-LLM cost: ~3–6 calls per run, regardless of inbox size. Total cost: typically <$0.05.                                              
                                                                                                                                               
  The cascade philosophy (this is the key insight)                                                                                               
                                                                                                                                               
  The pipeline is deliberately a one-way valve:                                                                                                  
                                                                                                                                               
  - Stage 3 (heuristic) can promote a message to "review pile", but it can never silently keep one. (If it doesn't match a rule, it goes to the  
  SLM.)
  - Stage 4 (SLM) can flag for the validator, but its low-confidence keeps still get logged.                                                     
  - Stage 5 (validator) can only remove items from the action list; it can't add new ones.                                                       
  - Stage 6 (you) make the final call. The TUI default checks nothing — you actively select what gets acted on.                                  
                                                                                                                                                 
  So the AI is always advisory. It narrows the candidate set; it never widens it.                                                                
                                                                                                                                                 
  ---                                                                                                                                            
  5. Where AI actually earns its keep — the four AI calls                                                                                      
                                                                                                                                                 
  There are exactly four points where AI is used. Everything else is plain code.
                                                                                                                                                 
  a) Plan (Big LLM, before scan)                                                                                                                 
                                                                                                                                                 
  Given an inbox estimate and your caps, it picks scan_pages and page_size. If the call fails or returns garbage, there's a deterministic        
  fallback plan. So the AI here is an optimisation, not a prerequisite. (src/medusa/cognitive/planner.py)                                      
                                                                                                                                                 
  b) SLM per-message (local Ollama)                                                                                                            

  Reads only From / To / Subject / List-Unsubscribe header / 200-char snippet — never the body. Returns strict JSON with a verdict, confidence,  
  and a ≤15-word reason. Free, private, ~10 ms each. (src/medusa/cognitive/classifier.py:14)
                                                                                                                                                 
  c) Big LLM validator (Gemini or Claude)                                                                                                      

  Sees a table of already-flagged rows, prompted to specifically reject:                                                                         
  - personal correspondence
  - transactional notifications (statements, OTPs, password resets, security alerts)                                                             
  - business mail the user opted into                                                                                                          
                                                                                                                                                 
  This is the false-positive sweep — it rescues mail that the rules + SLM wrongly flagged. (src/medusa/cognitive/validator.py:43)
                                                                                                                                                 
  d) Post-run reporter (Big LLM)                                                                                                               
                                                                                                                                                 
  Plain-English summary of the run. Pure ergonomics — strip it out and the agent still works. (src/medusa/cognitive/post_run.py)                 
   
  The Big LLM never sees full email bodies, ever. It sees a compressed table of headers + snippets at most.                                      
                                                                                                                                               
  ---                                                                                                                                            
  6. The security gateway — every write goes through one chokepoint                                                                            
                                                                                                                                                 
  Every tool call (list_messages, move_to_label, trash_message, trigger_rfc8058_post, get_message) goes through Gateway.call() in
  src/medusa/gateway.py. In order:                                                                                                               
                  
  1. JSON-Schema validate args        (malformed call → reject)                                                                                  
  2. Sensitivity tier                  (read / write / send)                                                                                     
  3. Write-cap check                   (default 50 writes/run)                                                                                   
  4. Label allowlist                   (only "Unsubscribe" allowed)                                                                              
  5. RFC 8058 URI-from-headers check   (URI must have appeared in this msg)                                                                      
  6. Idempotency cache                 (don't re-do recent successful calls)                                                                     
  7. Dispatch to MCP shim              (the actual Gmail call)                                                                                   
  8. Audit log                         (append to ~/.medusa/audit.jsonl)                                                                         
                                                                                                                                                 
  What this rules out by design:                                                                                                                 
                  
  - The LLM cannot widen the move target — label is pinned to the literal "Unsubscribe" enum.                                                    
  - The LLM cannot POST to a hallucinated unsubscribe URL — the URI must have been observed in that exact message's List-Unsubscribe header
  during scan (anti-SSRF).                                                                                                                       
  - A model bug or prompt injection cannot exceed 50 writes per run.
  - A retried call doesn't double-move a message.                                                                                                
  - There is no permanent-delete tool. Trash only — Gmail auto-purges after ~30 days, fully reversible until then. There's even a test that      
  asserts no delete_message / permanent_delete / purge_message tool can ever be added.                                                           
                                                                                                                                                 
  OAuth scope is gmail.modify — no delete, no send capability at the API level.                                                                  
                  
  ---                                                                                                                                            
  7. The 5 tools the agent can call
                                   
  Defined in src/medusa/tools.py, served by the Gmail MCP shim:
                                                                                                                                                 
  ┌──────────────────────┬─────────────┬──────────────────────────────────────────────────────┐                                                  
  │         Tool         │ Sensitivity │                       Purpose                        │                                                  
  ├──────────────────────┼─────────────┼──────────────────────────────────────────────────────┤                                                  
  │ list_messages        │ read        │ Search Gmail; returns ids + headers + snippet        │
  ├──────────────────────┼─────────────┼──────────────────────────────────────────────────────┤
  │ get_message          │ read        │ Full body of one message (rarely used)               │                                                  
  ├──────────────────────┼─────────────┼──────────────────────────────────────────────────────┤                                                  
  │ move_to_label        │ write       │ Add Unsubscribe label, remove INBOX (= archive)      │                                                  
  ├──────────────────────┼─────────────┼──────────────────────────────────────────────────────┤                                                  
  │ trash_message        │ write       │ Move to Gmail Trash (reversible)                     │
  ├──────────────────────┼─────────────┼──────────────────────────────────────────────────────┤                                                  
  │ trigger_rfc8058_post │ send        │ One-click unsub HTTP POST, gated on URI-from-headers │
  └──────────────────────┴─────────────┴──────────────────────────────────────────────────────┘                                                  
                  
  That's the entire surface area. Read tools have no quota. Write/send tools are quota'd.                                                        
                  
  ---                                                                                                                                            
  8. The two workflows the user actually runs
                                             
  There are two separate flows in the TUI, with very different risk profiles:
                                                                                                                                                 
  a) Run (key r in TUI)                                                                                                                          
                                                                                                                                                 
  Full pipeline (stages 1–8). Scans the inbox, classifies, you review, optionally commit. Default action is "label as Unsubscribe" (i.e. archive 
  into a labelled bucket). Only with --action trash does it move to Trash.
                                                                                                                                                 
  b) Cleanup (key u in TUI)

  No LLMs at all. Lists what's already in the Unsubscribe label, lets you multi-select and trash. Same gateway, same write cap, same audit, same 
  idempotency — but with no AI involvement, because by this point the messages have already been reviewed once. This is the "second-stage"
  workflow for clearing out the bucket.                                                                                                          
                  
  The split matters: Cleanup never touches raw inbox categories, only the already-vetted label. So a misclassification cannot delete personal    
  mail.
                                                                                                                                                 
  ---             
  9. Storage — what goes where

  ~/.medusa/
  ├── credentials.json            Fernet-encrypted OAuth token                                                                                   
  ├── audit.jsonl                 Append-only audit of every tool call
  ├── idempotency.db              SQLite, recent successful writes (24h TTL)                                                                     
  └── runs/<timestamp>_<id>/                                                                                                                     
      ├── plan.json               Big-LLM's chosen pagination                                                                                    
      ├── classifications.jsonl   One row per message: heuristic OR slm verdict                                                                  
      ├── validation.json         Big-LLM validator raw + parsed responses                                                                       
      ├── report.md               Dry-run table or post-run reflection                                                                           
      ├── commits.jsonl           Per-message outcome of move/trash/rfc8058                                                                      
      ├── gmail-mcp.log           Subprocess stderr                                                                                              
      └── cleanup.txt             Marker if this was a Cleanup pass                                                                              
                                                                                                                                                 
  Project root:                                                                                                                                  
  ├── .env                        MEDUSA_KEY, GOOGLE_API_KEY, OAuth client id+secret                                                             
  ├── medusa.toml                 Optional config (caps, providers, models)                                                                      
  └── medusa.toml.example                                                                                                                        
                                                                                                                                                 
  Everything is JSONL or JSON — greppable, diffable, easy to audit. The MEDUSA_KEY (Fernet symmetric key) encrypts the OAuth token at rest so a  
  machine compromise doesn't directly leak Gmail access.                                                                                         
                                                                                                                                                 
  ---             
  10. The TUI — how the user actually drives it
                                                                                                                                                 
  Built on Textual (async Python TUI framework). Bare medusa launches the app. Keyboard-driven:
                                                                                                                                                 
  ┌─────┬────────────────────────────────────────────────────┐
  │ Key │                       Action                       │                                                                                   
  ├─────┼────────────────────────────────────────────────────┤
  │ r   │ Run a new unsubscribe scan                         │
  ├─────┼────────────────────────────────────────────────────┤
  │ u   │ Cleanup the Unsubscribe label (multi-select trash) │
  ├─────┼────────────────────────────────────────────────────┤                                                                                   
  │ a   │ Gmail authentication (browser OAuth flow)          │
  ├─────┼────────────────────────────────────────────────────┤                                                                                   
  │ p   │ Past runs (browse artefacts)                       │
  ├─────┼────────────────────────────────────────────────────┤                                                                                   
  │ c   │ View active config                                 │
  ├─────┼────────────────────────────────────────────────────┤                                                                                   
  │ q   │ Quit                                               │
  └─────┴────────────────────────────────────────────────────┘                                                                                   
  
  The async/sync bridge. The orchestrator is fully synchronous; Textual is asyncio. The TUI runs the orchestrator on a daemon thread and pushes  
  StageEvents into an asyncio.Queue (loop.call_soon_threadsafe). When the orchestrator hits stage 6 (Review), it blocks on a threading.Event; the
   review screen lets you multi-select, then submits the chosen ids and unblocks the worker.                                                     
                  
  There's also a CLI fallback for scripting: medusa run unsubscribe --window=30d --commit.                                                       
  
  ---                                                                                                                                            
  11. Tech stack at a glance
                            
  ┌─────────────────┬──────────────────────────────────────────────────────────────┐
  │      Layer      │                            Choice                            │                                                             
  ├─────────────────┼──────────────────────────────────────────────────────────────┤
  │ Runtime         │ Python 3.11+ (asyncio + threading)                           │                                                             
  ├─────────────────┼──────────────────────────────────────────────────────────────┤
  │ CLI             │ Click                                                        │                                                             
  ├─────────────────┼──────────────────────────────────────────────────────────────┤
  │ TUI             │ Textual ≥ 0.80 + Rich                                        │                                                             
  ├─────────────────┼──────────────────────────────────────────────────────────────┤                                                             
  │ Agent transport │ Model Context Protocol (MCP) over stdio                      │
  ├─────────────────┼──────────────────────────────────────────────────────────────┤                                                             
  │ Big LLM         │ Gemini 2.5 Flash or Claude Haiku 4.5 (configurable)          │
  ├─────────────────┼──────────────────────────────────────────────────────────────┤                                                             
  │ Small LLM       │ Ollama running gemma3:4b (default), local                    │
  ├─────────────────┼──────────────────────────────────────────────────────────────┤                                                             
  │ Config          │ Pydantic v2 + TOML                                           │
  ├─────────────────┼──────────────────────────────────────────────────────────────┤                                                             
  │ Storage         │ JSONL (audit/classifications/commits) + SQLite (idempotency) │
  ├─────────────────┼──────────────────────────────────────────────────────────────┤                                                             
  │ Token at rest   │ Fernet (cryptography)                                        │
  ├─────────────────┼──────────────────────────────────────────────────────────────┤                                                             
  │ OAuth           │ google-auth-oauthlib (installed-app loopback flow)           │
  ├─────────────────┼──────────────────────────────────────────────────────────────┤                                                             
  │ Gmail           │ google-api-python-client                                     │
  ├─────────────────┼──────────────────────────────────────────────────────────────┤                                                             
  │ Testing         │ pytest + pytest-asyncio + Textual Pilot (UI keystroke tests) │
  └─────────────────┴──────────────────────────────────────────────────────────────┘                                                             
                  
  The test suite is fully offline — Gmail, Gemini, and Ollama are all stubbed. ~80 tests, runs in ~2 seconds.                                    
                  
  ---                                                                                                                                            
  12. The code map (so you know where to look)
                                                                                                                                                 
  src/medusa/
  ├── cli.py                  CLI + bare `medusa` → TUI launcher                                                                                 
  ├── orchestrator.py         The 8-stage pipeline state machine ⭐                                                                              
  ├── gateway.py              Security boundary (every tool call) ⭐
  ├── tools.py                Tool catalog + JSON schemas                                                                                        
  ├── shim_client.py          Sync wrapper around the MCP stdio client                                                                           
  ├── vault.py                Fernet-encrypted credential store                                                                                  
  ├── audit.py                Append-only JSONL audit log                                                                                        
  ├── idempotency.py          SQLite cache of recent successful writes                                                                           
  ├── config.py               Pydantic config (defaults + medusa.toml override)                                                                  
  ├── heuristics.py           Rule-based classifier ⭐                                                                                           
  ├── cognitive/                                                                                                                                 
  │   ├── planner.py          Big-LLM bounded planner                                                                                            
  │   ├── classifier.py       SLM JSON classifier ⭐                                                                                             
  │   ├── validator.py        Big-LLM tabular false-positive sweep ⭐                                                                            
  │   └── post_run.py         Plain-English summary + reflection                                                                                 
  ├── models/                 Pluggable LLM providers (anthropic, google, ollama)                                                                
  ├── mcp_servers/gmail/      Gmail MCP shim (server.py, tools.py, oauth.py)                                                                     
  ├── runs/writer.py          Per-run artefact persistence                                                                                       
  └── tui/                    Textual app, screens, worker bridge, cleanup                                                                       
      ├── app.py                                                                                                                                 
      ├── runner.py                                                                                                                              
      ├── cleanup.py                                                                                                                             
      └── screens/{home,run_config,dashboard,review,cleanup,auth,past_runs,config_view}.py
                                                                                                                                                 
  The four ⭐ files are the brain of the system: orchestrator.py choreographs stages, gateway.py enforces safety, heuristics.py does the free    
  rule-based filtering, classifier.py and validator.py are the AI judgement layers.                                                              
                                                                                                                                                 
  ---             
  13. The pitch in two sentences
                                                                                                                                                 
  ▎ Medusa is an inbox-decluttering agent that's deliberately conservative: regex first, local LLM second, cloud LLM only as a final-pass 
  ▎ validator, and a human is always the last reviewer. Every irreversible write goes through one auditable security gateway with a fixed        
  ▎ allowlist, a per-run quota, and an idempotency cache — so even a hallucinated plan can't do more damage than archiving the wrong newsletter.
                                                                                                                                                 
  ---             
  If anything in this is still unclear, point me at the part — I can dig into specific code paths, walk through what happens to a single message,
   or explain any of the design choices in more depth.        