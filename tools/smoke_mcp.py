"""Stdio smoke test for the sim-core MCP server.

Connects exactly the way dsh-mcp-client does (spawn -> initialize -> list_tools
-> call_tool). The child env deliberately carries **no PYTHONPATH**, so this
also proves the server bootstraps its own dependencies from ``vendor/``.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[1]
VENDOR = WORKSPACE / "vendor"

# client-side import of the SDK
for _path in (VENDOR, VENDOR / "win32", VENDOR / "win32" / "lib", WORKSPACE):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
if hasattr(os, "add_dll_directory") and (VENDOR / "pywin32_system32").is_dir():
    os.add_dll_directory(str(VENDOR / "pywin32_system32"))

env = dict(os.environ)
env.pop("PYTHONPATH", None)
env["SIM_WORKSPACE"] = str(WORKSPACE)


async def main() -> int:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "sim_core"],
        env=env,
        cwd=str(WORKSPACE),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            info = getattr(init, "server_info", None) or getattr(init, "serverInfo", None)
            print("server:", info.name)
            print("protocol:",
                  getattr(init, "protocol_version", None)
                  or getattr(init, "protocolVersion", None))
            tools = await session.list_tools()
            print("tools:", [t.name for t in tools.tools])
            result = await session.call_tool("preflight", {})
            for block in result.content:
                text = getattr(block, "text", None)
                if text:
                    payload = json.loads(text)
                    print("status:", payload["status"])
                    print("solver_found:", payload["data"]["solver"]["found"])
                    print("workspace_writable:", payload["data"]["workspace"]["writable"])
                    print("warnings_count:", len(payload["warnings"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
