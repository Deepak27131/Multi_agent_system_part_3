import asyncio
import os
import sys
from pathlib import Path

from langchain_mcp_adapters.client import MultiServerMCPClient

from config import (
    AVIATION_STACK_API_KEY,
    OPENWEATHER_API_KEY,
    TAVILY_API_KEY,
)

BASE_DIR = Path(__file__).resolve().parent


def _venv_python(venv_dir: str) -> str:
    venv_path = BASE_DIR / venv_dir
    win_python = venv_path / "Scripts" / "python.exe"
    unix_python = venv_path / "bin" / "python"
    if win_python.exists():
        return str(win_python)
    if unix_python.exists():
        return str(unix_python)
    return sys.executable


def _make_client():
    """Build a fresh MultiServerMCPClient. Called whenever we need a client
    bound to the currently-running event loop (see get_tools() below)."""
    return MultiServerMCPClient(
        {
            "tavily": {
                "transport": "streamable_http",
                "url": f"https://mcp.tavily.com/mcp/?tavilyApiKey={TAVILY_API_KEY}"
            },
            "aviationstack": {
                "transport": "stdio",
                # Uses the SAME interpreter running this app (sys.executable) instead
                # of a separate aviationstack-mcp/.venv. Spawning a different venv's
                # python.exe as a subprocess is unreliable on some Windows + Python
                # 3.14 + anyio combinations (raises FileNotFoundError even when the
                # exe genuinely exists). Simplest fix: install the aviationstack_mcp
                # package into this same environment (see setup notes) and launch
                # it with sys.executable, exactly like the weather server below.
                "command": sys.executable,
                "args": ["-m", "aviationstack_mcp", "mcp", "run"],
                # IMPORTANT (Windows): passing a partial env dict here REPLACES the
                # subprocess's entire environment instead of adding to it. Without
                # SystemRoot/PATH/TEMP etc. from the parent process, Windows can't
                # even launch a valid .exe and raises FileNotFoundError even though
                # the file exists. Always merge with the current environment.
                "env": {**os.environ, "AVIATION_STACK_API_KEY": AVIATION_STACK_API_KEY}
            },
            "weather": {
                "transport": "stdio",
                "command": _venv_python("langgraph_env3"),
                "args": [str(BASE_DIR / "weather_mcp_server.py")],
                "env": {**os.environ, "OPENWEATHER_API_KEY": OPENWEATHER_API_KEY}
            }
        }
    )


# ══════════════════════════════════════════════════════════════════════════
#  LOOP-AWARE TOOL CACHE
#  Streamlit calls `asyncio.run(...)` once per button click, and each call
#  creates a brand-new event loop. Stdio-based MCP sessions (aviationstack,
#  weather) are bound to the loop they were created on — reusing them from a
#  *different* loop raises "unhandled errors in a TaskGroup". So instead of
#  caching tools forever, we cache them per-loop and refetch whenever the
#  running loop has changed since the cache was built.
# ══════════════════════════════════════════════════════════════════════════
_tools_cache = None
_tools_cache_loop = None
_client = None


async def get_tools():
    global _tools_cache, _tools_cache_loop, _client

    current_loop = asyncio.get_running_loop()

    if _tools_cache is None or _tools_cache_loop is not current_loop:
        try:
            _client = _make_client()
            _tools_cache = await _client.get_tools()
            _tools_cache_loop = current_loop
        except Exception as e:
            print("\n========== FULL ERROR ==========")
            print(type(e))
            print(repr(e))

            if hasattr(e, "exceptions"):
                print("\nSUB EXCEPTIONS:")
                for i, sub in enumerate(e.exceptions):
                    print(f"\n--- Exception {i+1} ---")
                    print(type(sub))
                    print(repr(sub))

            raise

    return _tools_cache


async def call_tool(tool_name: str, args: dict = None):
    tools = await get_tools()

    tool = next(
        (tool for tool in tools if tool.name == tool_name),
        None,
    )

    if tool is None:
        raise ValueError(f"Tool '{tool_name}' not found")

    return await tool.ainvoke(args or {})


# ------------------------
# Tavily MCP Tools
# ------------------------



async def tavily_search(query: str):
    return await call_tool("tavily_search", {"query": query})


async def list_airports(search: str = "", limit: int = 10):
    return await call_tool("list_airports", {"search": search, "limit": limit, "offset": 0})


async def list_airlines(search: str = "", limit: int = 10):
    return await call_tool("list_airlines", {"search": search, "limit": limit, "offset": 0})


async def current_weather(city: str):
    return await call_tool("get_current_weather", {"city": city})


async def forecast(city: str):
    return await call_tool("get_forecast", {"city": city})