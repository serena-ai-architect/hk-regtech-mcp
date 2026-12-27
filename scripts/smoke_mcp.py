"""Smoke test: start the MCP server with the given command and talk to it over stdio.

Usage:
    python scripts/smoke_mcp.py python main.py mcp
    python scripts/smoke_mcp.py docker run -i --rm hk-regtech-mcp

Checks that the server completes the handshake, lists the nine tools, and that
`check_hk_compliance` answers with no API keys and no database. Exits non-zero
on the first failed check.
"""

from __future__ import annotations

import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED_TOOLS = {
    "search_sec_filings",
    "search_earnings_calls",
    "analyze_sentiment",
    "get_technical_signals",
    "ingest_document",
    "query_knowledge_base",
    "check_hk_compliance",
    "search_hkex_filings",
    "assess_cross_border_risk",
}


async def run(command: str, args: list[str]) -> None:
    """Connect to the server started by `command args` and run the checks.

    Args:
        command: Executable that starts the server.
        args: Arguments for the executable.

    Raises:
        AssertionError: If a check fails.
    """
    params = StdioServerParameters(command=command, args=args)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            print(f"connected: {init.serverInfo.name}")

            listed = {tool.name for tool in (await session.list_tools()).tools}
            missing = EXPECTED_TOOLS - listed
            assert not missing, f"tools missing from the server: {sorted(missing)}"
            print(f"tools listed: {len(listed)}")

            result = await session.call_tool(
                "check_hk_compliance",
                {"ticker": "0005.HK", "activity_type": "ai_deployment"},
            )
            assert not result.isError, f"check_hk_compliance failed: {result.content}"
            payload = json.loads(result.content[0].text)
            assert payload["rules"], "check_hk_compliance returned no rules for ai_deployment"
            print(
                f"check_hk_compliance: {len(payload['rules'])} of "
                f"{payload['total_rules_checked']} rules"
            )


def main() -> None:
    """Parse the server command from argv and run the smoke test."""
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    asyncio.run(asyncio.wait_for(run(sys.argv[1], sys.argv[2:]), timeout=120))
    print("smoke test passed")


if __name__ == "__main__":
    main()
