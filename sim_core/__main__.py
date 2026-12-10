"""Minimal sim-core MCP server (skeleton for the chain smoke test).

Only ``preflight`` is implemented on purpose: it proves the whole chain
DSH -> mcp-manager -> mcp-client -> stdio -> local Python -> tool result
before the other 30 tools are written.

Run as a stdio server:
    python -m sim_core
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

# --- self-contained dependency bootstrap ------------------------------------
# The MCP SDK lives in <workspace>/vendor (installed with --target so the
# shared DSH runtime stays untouched). pywin32 needs both its lib directory on
# sys.path and its DLL directory registered before `mcp` is imported.
_HERE = Path(__file__).resolve().parent.parent
_VENDOR = _HERE / "vendor"
for _path in (_VENDOR, _VENDOR / "win32", _VENDOR / "win32" / "lib", _HERE):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
_pywin32_dlls = _VENDOR / "pywin32_system32"
if hasattr(os, "add_dll_directory") and _pywin32_dlls.is_dir():
    os.add_dll_directory(str(_pywin32_dlls))

from mcp.server.fastmcp import FastMCP as MCPServer  # noqa: E402

CONTRACT_VERSION = "0.1.0"

WORKSPACE = Path(os.environ.get("SIM_WORKSPACE", _HERE))

# 求解器：环境变量 > R13 实际安装 > R11 旧路径（旧路径保留只为兼容，不要求存在）
SOLVER_CANDIDATES = tuple(
    item for item in (
        os.environ.get("LSDYNA_SOLVER", ""),
        os.environ.get("LSDYNA_SOLVER_PATH", ""),
        *(str(Path(os.environ[key]) / "ansys" / "bin" / "winx64" / "lsdyna_dp.exe")
          for key in sorted(os.environ, reverse=True)
          if key.startswith("AWP_ROOT") and key[8:].isdigit() and os.environ[key]),
    ) if item
)
LICENSE_CANDIDATES = tuple(
    item for item in (
        os.environ.get("LSTC_FILE", ""),
    ) if item
)

# 许可证有两种合法模式：lstc_file（LSTC 浮动）与 ANSYS（ANSYSLMD_LICENSE_FILE）
def _ansys_license() -> str | None:
    """返回 ANSYS 许可证标识（文件或 "ANSYS"），没有则 None。"""
    mode = os.environ.get("LSTC_LICENSE", "").upper()
    ansys_file = os.environ.get("ANSYSLMD_LICENSE_FILE", "")
    if ansys_file and re.fullmatch(r"[0-9]{1,5}@[a-zA-Z0-9][a-zA-Z0-9.-]*", ansys_file):
        return ansys_file
    if ansys_file and Path(ansys_file.split(";")[0]).is_file():
        return ansys_file
    if mode == "ANSYS":
        return "ANSYS"
    # The desktop workbench can save a FlexNet address without changing the
    # separate MCP process environment. Read that same local configuration.
    try:
        from tools.compression_workbench import license_address
        address = license_address()
        if address:
            return address
    except (OSError, ValueError, KeyError):
        pass
    return None

mcp = MCPServer("sim-core")


def _first_existing(paths) -> str | None:
    for candidate in paths:
        if Path(candidate).is_file():
            return candidate
    return None


def _writable(path: Path) -> tuple[bool, str]:
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path, prefix=".probe_", delete=True):
            pass
        return True, ""
    except Exception as exc:  # noqa: BLE001 - report, never raise
        return False, f"{type(exc).__name__}: {exc}"


def _disk(path: Path) -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(str(path))
        return {
            "free_gb": round(usage.free / 1024**3, 1),
            "total_gb": round(usage.total / 1024**3, 1),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def _envelope(ok: bool, status: str, summary: str, data: dict[str, Any],
              warnings: list[str] | None = None,
              next_action: str | None = None) -> dict[str, Any]:
    return {
        "ok": ok,
        "status": status,
        "contract_version": CONTRACT_VERSION,
        "summary": summary,
        "data": data,
        "warnings": warnings or [],
        "next_recommended_action": next_action,
    }


@mcp.tool()
def preflight() -> dict:
    """Check the local environment before any simulation task.

    Reports software availability, workspace writability, free disk space and
    the tool contract version. Returns the five-state vocabulary used by the
    platform (pass / warning / fail / blocked / unsupported).
    """
    warnings: list[str] = []
    data: dict[str, Any] = {}

    data["python"] = {
        "version": sys.version.split()[0],
        "executable": sys.executable,
        "platform": platform.platform(),
    }

    workspace_ok, workspace_error = _writable(WORKSPACE)
    data["workspace"] = {
        "path": str(WORKSPACE),
        "exists": WORKSPACE.is_dir(),
        "writable": workspace_ok,
    }
    if not workspace_ok:
        warnings.append(f"workspace 不可写：{workspace_error}")

    solver = _first_existing(SOLVER_CANDIDATES)
    if solver is None:
        try:
            from tools.compression_workbench import solver_path
            solver = str(solver_path("msmpi"))
        except (OSError, ValueError):
            pass
    license_file = _first_existing(LICENSE_CANDIDATES)
    ansys = None if license_file else _ansys_license()
    data["solver"] = {"executable": solver, "found": solver is not None}
    data["license"] = {
        "file": license_file or ansys,
        "found": bool(license_file or ansys),
        "mode": "lstc_file" if license_file else ("ansys" if ansys else None),
        "checkout_verified": False,
    }
    if solver is None:
        warnings.append("未找到 LS-DYNA 可执行文件（设 LSDYNA_SOLVER 指向真实 exe）")
    if not (license_file or ansys):
        warnings.append("未找到许可证（lstc_file 或 ANSYS 模式），求解相关工具将返回 blocked")

    data["machine"] = {"cpu_count": os.cpu_count()}
    data["disk"] = _disk(WORKSPACE if WORKSPACE.exists() else Path("."))

    if not workspace_ok:
        return _envelope(False, "fail", "工作区不可写，无法继续", data, warnings,
                         "检查工作区路径与权限")
    if solver is None or not (license_file or ansys):
        return _envelope(False, "blocked", "求解器或许可证缺失，仅可做离线校验", data,
                         warnings, "配置 LSDYNA_SOLVER 与许可证（lstc_file 或 ANSYS）后重试")
    warnings.append("已发现程序和许可配置；本次自检未进行许可证签出或求解。")
    return _envelope(True, "warning", "程序和配置已找到，实际求解状态以运行记录为准", data, warnings)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
