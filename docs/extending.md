# Extending Medusa

## Adding a new connector

1. Create `src/medusa/mcp_servers/<connector>/{__init__.py, oauth.py, tools.py, server.py}`.
2. Define your tools (or extend the registry in `src/medusa/tools.py`) with `sensitivity` and `idempotency_key_param` set correctly.
3. If your connector has writes, add a hard allowlist analogous to the `Unsubscribe` label check at `gateway.py` step 3.
4. Register the connector in `medusa.toml`.
5. Adapt `cli.py` to spawn your shim alongside (or in place of) the Gmail one.

The orchestrator, gateway, and cognitive primitives are connector-agnostic -- they only know about tool names and sensitivity. Adding a connector should not require changes to those modules.

## Switching to LLM-as-controller mode (v0.2)

Replace `Orchestrator.run()` with an agent loop that exposes the cognitive primitives and gateway tools to the LLM. The cognitive primitives in `src/medusa/cognitive/` already accept dependency-injected providers -- they will not need changes.
