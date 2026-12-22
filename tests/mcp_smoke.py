"""Smoke test the installed executable over MCP stdio. Do not log patent data."""
import asyncio
import shutil
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main(root):
    params = StdioServerParameters(command=shutil.which("openpatent"),
                                   args=["--data", str(root.resolve()), "mcp"])
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
        await session.initialize()
        names = {tool.name for tool in (await session.list_tools()).tools}
        assert names == {"status", "search", "company", "applicants", "patent", "trends"}, names

        async def call(tool, **kwargs):
            result = await session.call_tool(tool, kwargs)
            assert not result.isError, result.content[0].text[:200]
            payload = result.structuredContent
            assert payload["legalStatusAvailable"] is False
            print(tool, payload["snapshotId"], "ok", flush=True)
            return payload

        await call("status")
        hit = (await call("search", keyword="电池", year=2023, limit=2))["items"][0]
        number = hit["applicationNumber"]
        assert (await call("patent", number=number))["records"][0]["applicationNumber"] == number
        entry = (await call("applicants", name="比亚迪", limit=3))["items"][0]
        portfolio = await call("company", name=entry["companyName"], credit=entry["unifiedCreditCode"] or "", limit=2)
        assert portfolio["total"] > 0
        assert (await call("trends", start=2021, end=2025))["items"]


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
