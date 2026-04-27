import json
import sys

import pytest

from medusa.shim_client import ShimClient


@pytest.fixture
def fake_shim_script(tmp_path):
    """A trivial Python MCP server that echoes args."""
    script = tmp_path / "fake_shim.py"
    script.write_text('''
import asyncio, json
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

s = Server("fake")

@s.list_tools()
async def lt():
    return [Tool(name="echo", description="echo", inputSchema={
        "type": "object", "properties": {"x": {"type": "string"}}, "required": ["x"]
    })]

@s.call_tool()
async def ct(name, args):
    return [TextContent(type="text", text=json.dumps({"echoed": args["x"]}))]

async def main():
    async with stdio_server() as (r, w):
        await s.run(r, w, s.create_initialization_options())

asyncio.run(main())
''')
    return script


def test_shim_client_round_trip(fake_shim_script):
    client = ShimClient([sys.executable, str(fake_shim_script)], env={})
    client.start()
    try:
        out = client.call_tool("echo", {"x": "hello"})
        assert out["is_error"] is False
        body = json.loads(out["content"][0]["text"])
        assert body == {"echoed": "hello"}
    finally:
        client.stop()
