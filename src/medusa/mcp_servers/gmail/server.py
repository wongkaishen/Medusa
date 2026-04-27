"""Gmail MCP server -- stdio transport. Spawned as a subprocess by the orchestrator.

Reads access token from env var GMAIL_ACCESS_TOKEN at startup; refreshes via the
GMAIL_REFRESH_TOKEN, GMAIL_OAUTH_CLIENT_ID, GMAIL_OAUTH_CLIENT_SECRET on 401.
"""
from __future__ import annotations

import asyncio
import json
import os

from google.oauth2.credentials import Credentials
from googleapiclient.errors import HttpError
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool as McpTool

from medusa.mcp_servers.gmail.oauth import GMAIL_SCOPES, refresh_access_token
from medusa.mcp_servers.gmail.tools import (
    get_message_impl,
    list_messages_impl,
    move_to_label_impl,
    trash_message_impl,
    trigger_rfc8058_post_impl,
)
from medusa.tools import GMAIL_TOOLS


_creds: Credentials | None = None


def _load_creds() -> Credentials:
    global _creds
    if _creds is not None:
        return _creds
    _creds = Credentials(
        token=os.environ["GMAIL_ACCESS_TOKEN"],
        refresh_token=os.environ.get("GMAIL_REFRESH_TOKEN"),
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ.get("GMAIL_OAUTH_CLIENT_ID", ""),
        client_secret=os.environ.get("GMAIL_OAUTH_CLIENT_SECRET", ""),
        scopes=GMAIL_SCOPES,
    )
    return _creds


def _refresh_on_401() -> None:
    global _creds
    refreshed = refresh_access_token({
        "refresh_token": os.environ["GMAIL_REFRESH_TOKEN"],
        "client_id": os.environ["GMAIL_OAUTH_CLIENT_ID"],
        "client_secret": os.environ["GMAIL_OAUTH_CLIENT_SECRET"],
    })
    os.environ["GMAIL_ACCESS_TOKEN"] = refreshed["access_token"]
    os.environ["GMAIL_REFRESH_TOKEN"] = refreshed["refresh_token"]
    _creds = None  # reload on next call


def _call_with_refresh(fn, **kwargs):
    try:
        return fn(_load_creds(), **kwargs)
    except HttpError as e:
        if e.resp.status in (401, 403):
            _refresh_on_401()
            return fn(_load_creds(), **kwargs)
        raise


server = Server("medusa-gmail")


@server.list_tools()
async def list_tools() -> list[McpTool]:
    return [
        McpTool(
            name=t.name,
            description=t.description,
            inputSchema=t.input_schema,
        )
        for t in GMAIL_TOOLS
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    if name == "list_messages":
        out = _call_with_refresh(
            list_messages_impl,
            query=arguments["query"],
            page_size=arguments.get("page_size", 50),
            page_token=arguments.get("page_token"),
        )
    elif name == "get_message":
        out = _call_with_refresh(get_message_impl, message_id=arguments["message_id"])
    elif name == "move_to_label":
        out = _call_with_refresh(
            move_to_label_impl,
            message_id=arguments["message_id"],
            label=arguments["label"],
        )
    elif name == "trash_message":
        out = _call_with_refresh(
            trash_message_impl, message_id=arguments["message_id"]
        )
    elif name == "trigger_rfc8058_post":
        out = trigger_rfc8058_post_impl(uri=arguments["uri"])
    else:
        return [TextContent(type="text", text=json.dumps({"error": f"unknown tool {name}"}))]
    return [TextContent(type="text", text=json.dumps(out))]


async def main() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def _is_broken_pipe(exc: BaseException) -> bool:
    if isinstance(exc, BrokenPipeError):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return all(_is_broken_pipe(e) for e in exc.exceptions)
    return False


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except BaseException as exc:  # noqa: BLE001
        # Broken pipe during stdio teardown is benign: parent closed its read
        # side first and the writer task can't flush its final response.
        if _is_broken_pipe(exc):
            pass
        else:
            raise
