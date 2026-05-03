"""Tool definitions exposed by the Gmail MCP shim."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal


Sensitivity = Literal["read", "write", "send"]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    sensitivity: Sensitivity
    idempotency_key_param: str | None


GMAIL_TOOLS: list[Tool] = [
    Tool(
        name="list_messages",
        description="List Gmail message metadata for a search query.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "page_size": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
                "page_token": {"type": ["string", "null"]},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        sensitivity="read",
        idempotency_key_param=None,
    ),
    Tool(
        name="get_message",
        description="Fetch full body of a single Gmail message by id.",
        input_schema={
            "type": "object",
            "properties": {"message_id": {"type": "string"}},
            "required": ["message_id"],
            "additionalProperties": False,
        },
        sensitivity="read",
        idempotency_key_param=None,
    ),
    Tool(
        name="move_to_label",
        description=(
            "Move a Gmail message out of INBOX and into a label. "
            "Use 'email_unsub' for RFC 8058 one-click unsubscribable senders, "
            "'web_unsub' for senders requiring manual website unsubscription, "
            "or 'Unsubscribe' for the generic bucket."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "message_id": {"type": "string"},
                "label": {"type": "string", "enum": ["Unsubscribe", "email_unsub", "web_unsub"]},
            },
            "required": ["message_id", "label"],
            "additionalProperties": False,
        },
        sensitivity="write",
        idempotency_key_param="message_id",
    ),
    Tool(
        name="trash_message",
        description=(
            "Move a Gmail message to Trash. Reversible: messages stay in Trash "
            "and are auto-deleted by Gmail after ~30 days. Does NOT permanently "
            "delete -- there is no permanent-delete tool by design."
        ),
        input_schema={
            "type": "object",
            "properties": {"message_id": {"type": "string"}},
            "required": ["message_id"],
            "additionalProperties": False,
        },
        sensitivity="write",
        idempotency_key_param="message_id",
    ),
    Tool(
        name="trigger_rfc8058_post",
        description=(
            "POST to a vendor-published List-Unsubscribe-Post URI per RFC 8058. "
            "URI must come from the message's headers -- caller must have observed it."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "message_id": {"type": "string"},
                "uri": {"type": "string", "format": "uri", "pattern": "^https://"},
            },
            "required": ["message_id", "uri"],
            "additionalProperties": False,
        },
        sensitivity="send",
        idempotency_key_param="message_id",
    ),
]


GMAIL_TOOLS_BY_NAME: dict[str, Tool] = {t.name: t for t in GMAIL_TOOLS}
