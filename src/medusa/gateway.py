"""In-process security proxy: schema -> sensitivity -> label -> URI -> idempotency -> dispatch -> audit."""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import jsonschema

from medusa.audit import AuditLog
from medusa.idempotency import IdempotencyCache
from medusa.tools import GMAIL_TOOLS_BY_NAME, Tool


class GatewayError(Exception):
    pass


class SchemaInvalid(GatewayError):
    pass


class LabelNotAllowed(GatewayError):
    pass


class WriteCapExceeded(GatewayError):
    pass


class UriNotFromHeader(GatewayError):
    pass


class UnknownTool(GatewayError):
    pass


class ShimClient(Protocol):
    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Return shape: {is_error: bool, content: [...]}"""


@dataclass
class RunState:
    run_id: str
    max_writes_per_run: int = 50
    write_count: int = 0
    observed_unsub_uris: dict[str, set[str]] = field(default_factory=dict)


def _canonical(args: dict) -> str:
    return json.dumps(args, sort_keys=True, separators=(",", ":"))


def _idempotency_key(tool_name: str, args: dict) -> str:
    digest = hashlib.sha256(f"{tool_name}|{_canonical(args)}".encode()).hexdigest()
    return digest[:16]


def _args_hash(args: dict) -> str:
    return hashlib.sha256(_canonical(args).encode()).hexdigest()[:16]


def _args_summary(tool_name: str, args: dict) -> dict:
    """Caller-safe args summary for audit (no sensitive fields)."""
    if tool_name == "list_messages":
        return {"query": args.get("query"), "page_size": args.get("page_size")}
    if tool_name == "get_message":
        mid = args.get("message_id", "")
        return {"message_id_prefix": mid[:8] + "..." if len(mid) > 8 else mid}
    if tool_name == "move_to_label":
        mid = args.get("message_id", "")
        return {
            "message_id_prefix": mid[:8] + "..." if len(mid) > 8 else mid,
            "label": args.get("label"),
        }
    if tool_name == "trash_message":
        mid = args.get("message_id", "")
        return {
            "message_id_prefix": mid[:8] + "..." if len(mid) > 8 else mid,
            "action": "trash",
        }
    if tool_name == "trigger_rfc8058_post":
        mid = args.get("message_id", "")
        uri = args.get("uri", "")
        host = uri.split("/")[2] if "://" in uri else None
        return {
            "message_id_prefix": mid[:8] + "..." if len(mid) > 8 else mid,
            "uri_host": host,
        }
    return {}


class Gateway:
    """Single entry point for tool calls; enforces all pre-flight controls."""

    def __init__(
        self,
        *,
        shim_client: ShimClient,
        audit: AuditLog,
        idempotency: IdempotencyCache,
        tools: dict[str, Tool] | None = None,
    ):
        self.shim_client = shim_client
        self.audit = audit
        self.idempotency = idempotency
        self.tools = tools or GMAIL_TOOLS_BY_NAME

    def call(self, tool_name: str, args: dict, *, run_state: RunState) -> dict:
        # 0. Lookup
        tool = self.tools.get(tool_name)
        if tool is None:
            raise UnknownTool(tool_name)

        # 1. Schema
        try:
            jsonschema.validate(args, tool.input_schema)
        except jsonschema.ValidationError as e:
            raise SchemaInvalid(f"schema validation failed: {e.message}") from e

        # 2. Sensitivity + write cap (pre-call check)
        if tool.sensitivity in ("write", "send"):
            if run_state.write_count >= run_state.max_writes_per_run:
                raise WriteCapExceeded(
                    f"write cap {run_state.max_writes_per_run} reached"
                )

        # 3. Label allowlist (defence-in-depth -- schema already enforces)
        _ALLOWED_LABELS = frozenset({"Unsubscribe", "email_unsub", "web_unsub"})
        if tool_name == "move_to_label" and args["label"] not in _ALLOWED_LABELS:
            raise LabelNotAllowed(args["label"])

        # 4. RFC 8058 URI must have been observed in the message's headers
        if tool_name == "trigger_rfc8058_post":
            observed = run_state.observed_unsub_uris.get(args["message_id"], set())
            if args["uri"] not in observed:
                raise UriNotFromHeader(args["uri"])

        # 5. Idempotency
        key = _idempotency_key(tool_name, args) if tool.idempotency_key_param else None
        if key:
            cached = self.idempotency.get(key)
            if cached is not None:
                self.audit.append({
                    "run_id": run_state.run_id,
                    "tool_name": tool_name,
                    "sensitivity": tool.sensitivity,
                    "args_summary": _args_summary(tool_name, args),
                    "args_hash_sha256": _args_hash(args),
                    "deduped": True,
                    "success": True,
                    "duration_ms": 0,
                    "idempotency_key": key,
                })
                return cached

        # 6. Dispatch
        started = time.monotonic()
        try:
            result = self.shim_client.call_tool(tool_name, args)
            success = not result.get("is_error", False)
        except Exception as e:  # transport / shim crash
            result = {"is_error": True, "content": [{"text": str(e)}]}
            success = False
        duration_ms = int((time.monotonic() - started) * 1000)

        # Update budget AFTER successful dispatch (failed calls don't consume cap)
        if tool.sensitivity in ("write", "send") and success:
            run_state.write_count += 1

        # 7. Audit (best-effort)
        error_summary = None
        if not success:
            try:
                error_summary = result["content"][0]["text"][:500]
            except (KeyError, IndexError, TypeError):
                error_summary = "<no error text>"
        self.audit.append({
            "run_id": run_state.run_id,
            "tool_name": tool_name,
            "sensitivity": tool.sensitivity,
            "args_summary": _args_summary(tool_name, args),
            "args_hash_sha256": _args_hash(args),
            "deduped": False,
            "success": success,
            "duration_ms": duration_ms,
            "idempotency_key": key,
            "error_summary": error_summary,
        })

        # 8. Persist idempotency on success
        if success and key:
            self.idempotency.put(key, result, ttl_seconds=86400)

        return result
