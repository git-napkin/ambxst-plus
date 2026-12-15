"""Offline wire interoperability check using the official Python MCP client."""
import asyncio
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    executable = Path(__file__).with_name("server.py")
    params = StdioServerParameters(command=sys.executable, args=[str(executable)],
                                   env={"PATH": os.defpath})
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
        result = await client.initialize()
        assert result.protocolVersion == "2025-11-25"
        assert [t.name for t in (await client.list_tools()).tools] == ["version"]
        assert not (await client.call_tool("version")).isError
        assert (await client.call_tool("version", {"extra": True})).isError


if __name__ == "__main__":
    asyncio.run(main())
