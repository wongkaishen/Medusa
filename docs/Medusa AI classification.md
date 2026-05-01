Medusa AI Classification Pipeline

  First, an important clarification: Medusa does not classify emails into 5 buckets (spam/promotion/newsletter/trash/important). It's a binary
  classifier: flag (= promotional/newsletter, candidate for the Unsubscribe label or Trash) vs keep (everything else). And it never deletes — by
  default it labels them and dry-runs.

  The pipeline is explicitly designed around your concern (don't flag newsletters the user actually wants). It's a 3-stage funnel, each stage
  cheaper-but-coarser than the next, with the final stage acting as a false-positive (FP) safety net.

  Architecture (the slice you asked about)

                    Gmail REST API
                          ▲
                          │ HTTPS
              Gmail MCP Shim (subprocess, stdio JSON-RPC)
                          ▲
                          │  list_messages → headers + snippet only
                          │  (NO bodies pulled at this stage)
                          │
                ┌─────────┴─────────┐
                │  Medusa Gateway   │  schema/label/cap/idempotency/audit                                                                        
                └─────────┬─────────┘                                                                                                            
                          │                                                                                                                      
          ┌───────────────┴────────────────┐                                                                                                     
          │      Cognitive Pipeline        │                                                                                                     
          │   (orchestrator.py state mc.)  │                                                                                                     
          └────────────────────────────────┘                                                                                                     
              Stage 3   Stage 4         Stage 5                                                                                                  
            ┌────────┐ ┌────────┐    ┌──────────┐
     scan → │Heurist.│→│  SLM   │ →  │Validator │ → Review → Commit                                                                              
            │(rules) │ │(local) │    │(big LLM) │   (dry-run by default)                                                                         
            └────────┘ └────────┘    └──────────┘                                                                                                
              free      ~free          1-2 calls                                                                                                 
                                                                                                                                                 
  Two LLMs are used:
                                                                                                                                                 
  ┌────────────────────┬───────────────────────────┬───────────────────────────────────────────────────────────────────────────┬───────────┐
  │        Tier        │           Model           │                            Where it sees data                             │ Calls/run │
  ├────────────────────┼───────────────────────────┼───────────────────────────────────────────────────────────────────────────┼───────────┤
  │ SLM (small, local) │ Ollama, gemma3:4b default │ Per-message: From, To, Subject, List-Unsubscribe header, 200-char snippet │ ~50–300   │
  ├────────────────────┼───────────────────────────┼───────────────────────────────────────────────────────────────────────────┼───────────┤
  │ Big LLM            │ Anthropic API             │ A compressed table of already-flagged rows; never raw bodies              │ 3–4       │     
  └────────────────────┴───────────────────────────┴───────────────────────────────────────────────────────────────────────────┴───────────┘     
                                                                                                                                                 
  Sequence diagram — from scan to label                                                                                                          
                  
  User      CLI/TUI      Orchestrator    Heuristics    SLM(Ollama)    Validator(Big LLM)    Gateway     Gmail                                    
   │  run     │              │              │              │                  │                │           │                                     
   │─────────►│──run()──────►│              │              │                  │                │           │                                     
   │          │              │── plan ─────────────────────────────────────► [Big LLM] ─────► writes plan │                                      
   │          │              │── list_messages ─────────────────────────────────────────────►│──HTTPS───►│                                       
   │          │              │◄── headers+snippet (no body) ─────────────────────────────────│◄──────────│                                       
   │          │              │              │              │                  │                │           │                                     
   │          │              │  for each msg:                                  │                │           │                                    
   │          │              │── classify ─►│  rule match? │                  │                │           │                                     
   │          │              │              │  RFC 2369 ──►│ CLEAR_PROMO ─┐   │                │           │                                     
   │          │              │              │  bulk-domain►│              │   │                │           │                                     
   │          │              │              │  else ──────►│ UNCERTAIN ─┐ │   │                │           │                                     
   │          │              │              │              │            │ │   │                │           │                                     
   │          │              │◄─────────────┤              │            │ │   │                │           │                                     
   │          │              │── if UNCERTAIN ──────────────►            │ │   │                │           │                                    
   │          │              │◄── {verdict: flag|keep, confidence} ─────│ │   │                │           │                                     
   │          │              │              │              │            │ │   │                │           │                                     
   │          │              │  collect "flag" + CLEAR_PROMO into validator queue              │           │                                     
   │          │              │              │              │            └─┴──►│                │           │                                     
   │          │              │── validate(table) ──────────────────────────────►[FP sweep]    │           │
   │          │              │◄── {approved:[...], rejected:[{id,reason}]} ────│                │           │                                    
   │          │              │              │              │                  │                │           │                                     
   │          │  dry-run report (default)                                       │                │           │                                   
   │◄─────────│              │                                                  │                │           │                                   
   │          │ --commit ?                                                      │                │           │                                   
   │── Y ────►│              │── move_to_label("Unsubscribe") ─────────────────────────────────►│──HTTPS──►│                                     
   │          │              │   (or trash_message)                              │                │           │                                  
   │          │              │── post_run synthesis ──────────────────────────►[Big LLM]       │           │                                     
   │◄── report.md ────────────│                                                                              │                                   
                                                                                                                                                 
  How the AI actually decides — and why subscribed newsletters survive                                                                           
                                                                                                                                                 
  This is the part you care about. Each stage has a different job, and the stages only narrow the set sent to commit.                            
                  
  Stage 3 — Heuristic pre-pass (heuristics.py:35)                                                                                                
                  
  Three deterministic outcomes:                                                                                                                  
                  
  1. List-Unsubscribe header present → CLEAR_PROMO (RFC 2369 — only bulk senders set this; it's an objective bulk-mail signal, not an opinion).  
  2. Sender domain in your configured bulk_sender_domains list → CLEAR_PROMO.
  3. Otherwise → UNCERTAIN (escalate to SLM).                                                                                                    
                  
  Crucially, the comment at heuristics.py:43-45 states:                                                                                          
                  
  ▎ We deliberately do NOT short-circuit personal-looking mail to CLEAR_KEEP here — we let the SLM see it, because heuristic CLEAR_KEEP would    
  ▎ skip review entirely.
                                                                                                                                                 
  This is asymmetric: cheap rules can promote a message into the candidate pool, but they can never exempt anything from being reviewed. It's a  
  one-way valve, biased toward "let later stages decide".
                                                                                                                                                 
  Stage 4 — SLM per-message classification (cognitive/classifier.py:14)                                                                          
  
  The local SLM gets only headers + snippet (no body), and is asked to return strict JSON:                                                       
                  
  {"verdict": "flag" | "keep", "confidence": 0.0-1.0, "reason": "<≤15 words>"}                                                                   
                                                                                                                                                 
  If confidence < confidence_floor (configurable, default in config), the verdict is marked low_confidence. Per the safety matrix (control #12), 
  low-confidence flags never auto-commit — they always go to the validator.                                                                      
                                                                                                                                                 
  This means a borderline newsletter is never the SLM's last word.                                                                               
  
  Stage 5 — Validator FP sweep (cognitive/validator.py:43)                                                                                       
                  
  This is your safety net for "I subscribe to this newsletter on purpose." Big LLM gets a table (no full bodies — sender, subject, snippet,      
  header_unsub flag, SLM confidence/reason) and a system prompt that explicitly says:
                                                                                                                                                 
  ▎ Reject (move to rejected) any row that looks like personal correspondence, transactional notifications (statements, receipts, password       
  ▎ resets, security alerts), or business mail the user clearly opted into. Keep (move to approved) anything that is generic marketing, 
  ▎ newsletter, or bulk promo.                                                                                                                   
                  
  So the validator's job is specifically to override flags on opted-in mail. The output is split into approved (will be acted on) and rejected   
  (will be left alone, with a reason logged in validation.json).
                                                                                                                                                 
  Note the asymmetry: the validator can only remove items from the action list; it can't add new ones the SLM didn't surface.                    
  
  Stage 6+ — Review, commit, recoverable action                                                                                                  
                  
  - Dry-run by default (orchestrator.py:323) — without --commit, it just writes a report.                                                        
  - Hard write cap per run (default 50, gateway.py).
  - Action is reversible: default move_to_label "Unsubscribe" — the message stays in the mailbox, just labeled. --action trash is opt-in and     
  Trash itself has a 30-day Gmail recovery window.                                                                                               
  - OAuth scope = gmail.modify (no delete, no send) — even if the AI went rogue, it cannot hard-delete mail.                                     
                                                                                                                                                 
  Defenses against "AI flagged a newsletter I wanted" — summary                                                                                  
                                                                                                                                                 
  ┌────────────────────────────────────┬───────────────────────────────────────────────────────────────────────────────────────┐                 
  │               Where                │                                   What protects you                                   │
  ├────────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤                 
  │ heuristics.py:43                   │ Heuristic can only escalate to review, never auto-keep — every candidate sees the SLM │
  ├────────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ classifier.py:65                   │ low_confidence SLM flags always escalate to validator                                 │                 
  ├────────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤                 
  │ validator.py:48                    │ Validator's system prompt explicitly carves out "opted-in" mail                       │                 
  ├────────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤                 
  │ orchestrator.py:323                │ Dry-run by default; you see the list before anything moves                            │
  ├────────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤                 
  │ gateway.py (control #2, #7)        │ Label allowlist (Unsubscribe only) + per-run write cap                                │
  ├────────────────────────────────────┼──────────────────────────────────────────────────────────────

  Crucially, the comment at heuristics.py:43-45 states:

  ▎ We deliberately do NOT short-circuit personal-looking mail to CLEAR_KEEP here — we let the SLM see
  ▎  it, because heuristic CLEAR_KEEP would skip review entirely.

  This is asymmetric: cheap rules can promote a message into the candidate pool, but they can never
  exempt anything from being reviewed. It's a one-way valve, biased toward "let later stages decide".

  Stage 4 — SLM per-message classification (cognitive/classifier.py:14)

  The local SLM gets only headers + snippet (no body), and is asked to return strict JSON:

  {"verdict": "flag" | "keep", "confidence": 0.0-1.0, "reason": "<≤15 words>"}

  If confidence < confidence_floor (configurable, default in config), the verdict is marked
  low_confidence. Per the safety matrix (control #12), low-confidence flags never auto-commit — they
  always go to the validator.

  This means a borderline newsletter is never the SLM's last word.

  Stage 5 — Validator FP sweep (cognitive/validator.py:43)

  This is your safety net for "I subscribe to this newsletter on purpose." Big LLM gets a table (no
  full bodies — sender, subject, snippet, header_unsub flag, SLM confidence/reason) and a system
  prompt that explicitly says:

  ▎ Reject (move to rejected) any row that looks like personal correspondence, transactional
  ▎ notifications (statements, receipts, password resets, security alerts), or business mail the user
  ▎ clearly opted into. Keep (move to approved) anything that is generic marketing, newsletter, or
  ▎ bulk promo.

  So the validator's job is specifically to override flags on opted-in mail. The output is split into
  approved (will be acted on) and rejected (will be left alone, with a reason logged in
  validation.json).

  Note the asymmetry: the validator can only remove items from the action list; it can't add new ones
  the SLM didn't surface.

  Stage 6+ — Review, commit, recoverable action

  - Dry-run by default (orchestrator.py:323) — without --commit, it just writes a report.
  - Hard write cap per run (default 50, gateway.py).
  - Action is reversible: default move_to_label "Unsubscribe" — the message stays in the mailbox, just
   labeled. --action trash is opt-in and Trash itself has a 30-day Gmail recovery window.
  - OAuth scope = gmail.modify (no delete, no send) — even if the AI went rogue, it cannot hard-delete
   mail.

  Defenses against "AI flagged a newsletter I wanted" — summary
  - Hard write cap per run (default 50, gateway.py).
  - Action is reversible: default move_to_label "Unsubscribe" — the message stays in the mailbox, just labeled. --action trash is opt-in and
  Trash itself has a 30-day Gmail recovery window.
  - OAuth scope = gmail.modify (no delete, no send) — even if the AI went rogue, it cannot hard-delete mail.

  Defenses against "AI flagged a newsletter I wanted" — summary

  ┌────────────────────────────────────┬───────────────────────────────────────────────────────────────────────────────────────┐
  │               Where                │                                   What protects you                                   │
  ├────────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ heuristics.py:43                   │ Heuristic can only escalate to review, never auto-keep — every candidate sees the SLM │
  ├────────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ classifier.py:65                   │ low_confidence SLM flags always escalate to validator                                 │
  ├────────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ validator.py:48                    │ Validator's system prompt explicitly carves out "opted-in" mail                       │
  ├────────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ orchestrator.py:323                │ Dry-run by default; you see the list before anything moves                            │
  ├────────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ gateway.py (control #2, #7)        │ Label allowlist (Unsubscribe only) + per-run write cap                                │
  ├────────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ Default action = label, not delete │ Mistakes are 1-click reversible by removing the label                                 │
  ├────────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ OAuth gmail.modify (control #3)    │ No delete/send capability at the API level                                            │
  └────────────────────────────────────┴───────────────────────────────────────────────────────────────────────────────────────┘

  Where to look in the code

  - Pipeline entry: src/medusa/orchestrator.py:293 (Orchestrator.run)
  ├────────────────────────────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
  │ OAuth gmail.modify (control #3)    │ No delete/send capability at the API level                                            │
  └────────────────────────────────────┴───────────────────────────────────────────────────────────────────────────────────────┘
                                                                                                                                
  Where to look in the code                                                                                                     
                                                                                                                                
  - Pipeline entry: src/medusa/orchestrator.py:293 (Orchestrator.run)                                                           
  - Heuristic rules: src/medusa/heuristics.py:35                                                                                
  - SLM prompt + parsing: src/medusa/cognitive/classifier.py:14                                                                 
  - Validator FP-sweep prompt: src/medusa/cognitive/validator.py:43                                                             
  - High-level architecture doc: docs/architecture.md:52 (9-stage flow)                                                         
  - Safety controls: docs/safety.md:17
                           
  The short version: the AI is binary (flag/keep), not 5-class. It's deliberately biased toward keeping at every layer — the heuristic can't
  auto-keep, the SLM's low-confidence flags get a second pair of eyes, and the validator's literal job is to rescue opted-in mail before any
  action is taken. And even after all that, the default action just adds a label.



 