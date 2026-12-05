"""Tamara's MCP client to the Merchant Gateway (gateway/mcp_server.py, stdio transport).

The agent does not import the shop catalog: it calls the gateway's MCP tools, exactly as any other
MCP-capable agent could. Products come back as JSON and are rebuilt into the shared schema.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from gateway.live_search import SearchResult
from shared.config import ROOT
from shared.schemas import Category, Product

SERVER = StdioServerParameters(command=sys.executable, args=["-m", "gateway.mcp_server"], cwd=str(ROOT))


async def _call(tool: str, args: dict) -> object:
    async with stdio_client(SERVER) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            res = await session.call_tool(tool, args, read_timeout_seconds=600)
    if getattr(res, "isError", False) or getattr(res, "is_error", False):
        raise RuntimeError(f"MCP tool {tool} failed: {res}")
    sc = getattr(res, "structuredContent", None) or getattr(res, "structured_content", None)
    if sc is not None:
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    text = "".join(getattr(c, "text", "") for c in res.content)
    return json.loads(text) if text else None


def call(tool: str, **args) -> object:
    return asyncio.run(_call(tool, args))


def list_tools() -> list[str]:
    async def go():
        async with stdio_client(SERVER) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return [t.name for t in (await session.list_tools()).tools]
    return asyncio.run(go())


# ------------------------------------------------------------------ drop-in replacements for Tamara
def search_offers(query: str, category: Category, qty: float = 1, unit: str = "ცალი",
                  db_path: Path | None = None, use_cache: bool = True, deep: bool = False) -> SearchResult:
    d = call("search_offers", query=query, category=Category(category).value, qty=qty, unit=unit,
             fresh=not use_cache, deep=deep)
    return SearchResult(products=[Product.model_validate(p) for p in d["products"]],
                        blocked=[Product.model_validate(p) for p in d["blocked"]], coverage=d["coverage"],
                        stale=d["stale"], note_ka=d["note_ka"], pages_read=d["pages_read"], errors=d["errors"])


def search_candidates(query: str, category: Category, best_trusted_price: float | None,
                      db_path: Path | None = None) -> list[dict]:
    return call("search_candidates", query=query, category=Category(category).value,
                best_trusted_price=best_trusted_price) or []
