"""Local hook state. Only Codex hooks choose the session, never the most recent chat."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from time import time
from uuid import uuid4

from filelock import FileLock


def data_dir() -> Path:
    for key in ("ARIADNE_PLUGIN_DATA", "PLUGIN_DATA"):
        if value := os.environ.get(key, "").strip():
            return Path(value).expanduser().resolve()
    return Path.home() / ".codex" / "plugins" / "data" / "ariadne"


def state_path(session_id: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", session_id or ""):
        raise ValueError("Missing or invalid Codex session_id")
    return data_dir() / "sessions" / f"{session_id}.json"


@contextmanager
def session(session_id: str):
    path = state_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Multiple shell requests can be running in the same turn.
    with FileLock(str(path) + ".lock", timeout=12):
        if path.exists():
            state = json.loads(path.read_text(encoding="utf-8"))
            if state.get("session_id") != session_id:
                raise ValueError("Mismatched Codex session_id")
        else:
            state = {"session_id": session_id, "armed": False, "armed_at": None,
                     "events": [], "quarantine_count": 0, "blocks": 0}
        yield state
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def issue_receipt(state: dict, action: str, turn_id: str | None) -> str:
    """Bind an MCP call to its actual PreToolUse. No reliance on MCP process scope."""
    requests = state.setdefault("requests", {})
    for key in list(requests):
        if requests[key]["expires"] < time():
            del requests[key]
    nonce = uuid4().hex
    requests[nonce] = {"action": action, "turn_id": turn_id, "expires": time() + 120}
    return f"{state['session_id']}.{nonce}"


def status(action: str, receipt: str = "") -> dict:
    unconfirmed = {
        "armed": False, "status": "unconfirmed", "native_verified": False,
        "message": "未收到本次调用的有效钩子回执，不能确认保护。请检查 Codex 设置 → Hooks "
                   "中 Ariadne 四项是否已信任，再在新对话中 @ 选择 Ariadne 插件。",
    }
    match = re.fullmatch(r"([a-zA-Z0-9_-]{1,128})\.([0-9a-f]{32})", receipt)
    if not match:
        return unconfirmed
    sid, nonce = match.groups()
    if not state_path(sid).is_file():
        return unconfirmed
    with session(sid) as state:
        request = state.get("requests", {}).pop(nonce, None)
        if not request or request["action"] != action or request["expires"] < time():
            return unconfirmed
        events = state["events"]
        core = state.get("core")
        report = {}
        pair = state.get("last_native_check")
        if state["armed"]:
            if not core:
                return {**unconfirmed, "message": "当前会话没有新版核心账本，请重启 Codex 后新建会话。"}
            from .native_runtime import runtime

            try:
                with runtime(state, readonly=True) as host:
                    if pair and pair.get("turn_id") == request["turn_id"]:
                        host.verify_pair(pair)
                    incidents = host.index.get("incidents", [])
                    current = [i for i in incidents if i["turn_id"] == request["turn_id"]]
                    # Prefer the denial that is mid-recovery so later unrelated
                    # denials in the same turn do not hide continuation status.
                    tracked = [i for i in current if i.get("continuation")]
                    report["current_incident"] = next(reversed(tracked or current), None)
                    if action == "inspect_session":
                        report.update(host.inspect())
            except Exception as exc:
                return {**unconfirmed, "status": "needs_review",
                        "message": f"本地账本未通过核验（{type(exc).__name__}），不能确认本轮保护。"}
        verified = bool(state["armed"] and pair and pair.get("turn_id")
                        and pair["turn_id"] == request["turn_id"])
        if not state["armed"]:
            message = "本会话尚未开启，请在本地会话中 @ 选择 Ariadne 插件，并确认已信任四个钩子。"
        elif verified:
            message = "本轮已记录同一次原生工具调用的前后检查。"
        else:
            message = "本会话开关已开启，本轮尚未验证原生工具的前后检查。"
        return {
            "session_id": sid, "armed": state["armed"], "armed_at": state["armed_at"],
            "status": "armed" if state["armed"] else "inactive",
            "native_verified": verified, "last_native_check": pair,
            "core": {k: v for k, v in (core or {}).items() if k != "seal"},
            **report,
            "blocks": state["blocks"], "quarantine_count": state["quarantine_count"],
            "events": events[-10:], "file": str(state_path(sid)), "message": message,
        }
