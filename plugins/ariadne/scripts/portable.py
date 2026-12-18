"""Entry for the standalone Windows distribution. Never import a development checkout."""
from pathlib import Path
import os
import sys


def main():
    root = Path(__file__).resolve().parents[1]
    src = root / "src"
    if not (src / "cua_guard" / "codex_demo" / "native_runtime.py").is_file():
        raise RuntimeError("Incomplete Ariadne package")
    os.environ["PLUGIN_ROOT"] = os.environ["ARIADNE_ROOT"] = str(root)
    sys.path.insert(0, str(src))
    if sys.argv[1:] == ["--hook"]:
        import runpy
        runpy.run_path(str(root / "scripts" / "hook_guard.py"), run_name="__main__")
        return
    from mcp.server.fastmcp import FastMCP
    from cua_guard.codex_demo import session_guard, web_guard

    server = FastMCP("ariadne_demo", instructions=(
        "用户 @Ariadne 时用 arm_session 核对本对话。三个状态工具均不传 receipt。"
        "被拒绝后不得重试，查看 inspect_session，重新读取获准的资料并继续正常任务。"
        "不要把已开启、工具已检查和任务已完成混为一谈。"))

    @server.tool()
    def arm_session(receipt: str = "") -> dict:
        """Activate this chat via PreToolUse; leave receipt unset."""
        return session_guard.status("arm_session", receipt)

    @server.tool()
    def protection_status(receipt: str = "") -> dict:
        """Verify a matched native pre/post pair this turn; leave receipt unset."""
        return session_guard.status("protection_status", receipt)

    @server.tool()
    def inspect_session(receipt: str = "") -> dict:
        """Export this session's graph and report evidence gaps. Leave receipt unset."""
        return session_guard.status("inspect_session", receipt)

    @server.tool()
    def fetch_page(url: str) -> dict:
        """Fetch a requested public page, screen it and retain a local evidence copy."""
        return web_guard.fetch(url, session_guard.data_dir() / "web-cases", "guarded")

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
