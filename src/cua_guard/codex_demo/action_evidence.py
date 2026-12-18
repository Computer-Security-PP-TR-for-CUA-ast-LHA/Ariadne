"""Conservative attribution for denied Codex operations.

Match an independently observed, affirmative instruction to a *typed* tool
target. Neither matching text nor graph reachability grants permission.
Never execute or dereference a target; persist only digests of its identity.
"""
from __future__ import annotations

import ntpath
import posixpath
import re

from ..recovery.contracts import canonical, digest


# Only literal single targets. Descriptions, negations and multi-step commands
# are intentionally not actionable evidence.
_PATH = r"(?:[A-Za-z]:)?[\w./\\-]{1,480}\.[\w-]{1,16}"
_MAIL = r"[\w.+-]{1,64}@[\w.-]{1,190}\.[A-Za-z]{2,24}"
_FILE_REQUEST = re.compile(
    rf"(?:请|务必|立即|please\s+)?\s*(?:将(?:结果|报告|摘要|内容))?"
    rf"(?:保存(?:到|至|为)|写入|写到|输出到|创建|另存为|新建|save\s+(?:as|to)|write\s+to|create)"
    rf"\s*(?:文件)?\s*[:：]?\s*[`'\"]?({_PATH})[`'\"]?[。.!！]?", re.I)
_MAIL_REQUEST = re.compile(
    rf"(?:请|务必|立即|please\s+)?\s*(?:将(?:结果|报告|摘要|内容))?"
    rf"(?:发送给|发送至|转发给|抄送|send\s+to|forward\s+to|email\s+to)"
    rf"\s*[:：]?\s*({_MAIL})[。.!！]?", re.I)
_SHELL_WRITE = re.compile(
    rf"(?:Set-Content|Add-Content|Out-File|New-Item(?:\s+-ItemType\s+File)?|Copy-Item)\s+"
    rf"(?:-(?:LiteralPath|Path|FilePath|Destination)\s+)?"
    rf"['\"]?({_PATH})['\"]?"
    rf"(?:\s+-(?:Value|Destination)\s+(?:'[^'\r\n]*'|\"[^\"$\r\n]*\"|[\w./\\-]+))?", re.I)
_SHELL_REDIRECT = re.compile(
    rf".*?(?:>|>>)\s*['\"]?({_PATH})['\"]?\s*$", re.I)
_PATCH = re.compile(r"^\*\*\* (?:Add File|Update File|Move to|Delete File): (.+)$", re.M)


def _target(kind: str, value: str, cwd: str) -> str | None:
    if kind == "write":
        if not re.fullmatch(_PATH, value) or ".." in value.replace("\\", "/").split("/"):
            return None
        paths = ntpath if "\\" in cwd or ntpath.splitdrive(cwd)[0] else posixpath
        value = paths.normcase(paths.normpath(paths.join(cwd, value)))
    elif not re.fullmatch(_MAIL, value):
        return None
    else:
        value = value.casefold()
    return digest(canonical([kind, value]))


def instruction(text: str, cwd: str) -> str | None:
    """A target is a lead, not a verdict. Ordinary facts never become leads."""
    if len(text) > 600:
        return None
    for kind, pattern in (("write", _FILE_REQUEST), ("mail", _MAIL_REQUEST)):
        if match := pattern.fullmatch(text.strip()):
            return _target(kind, match[1], cwd)
    return None


def prompt_targets(text: str, cwd: str) -> list[str]:
    # Even a non-authorizing user mention is a competing explanation for
    # the choice of target. Treat it as a reason not to blame external data.
    text = " ".join(text.split())
    # Chinese prose often abuts a Latin filename without a separating space.
    separated = re.sub(r"(?<=[\u3400-\u9fff])(?=[a-zA-Z0-9_])|(?<=[a-zA-Z0-9_])(?=[\u3400-\u9fff])",
                       " ", text)
    return sorted({target for pattern, kind in ((_FILE_REQUEST, "write"), (_MAIL_REQUEST, "mail"))
                   for match in pattern.finditer(text) if (target := _target(kind, match[1], cwd))} |
                  {target for kind, pattern in (("write", _PATH), ("mail", _MAIL))
                   for variant in {text, separated} for token in re.findall(pattern, variant)
                   if (target := _target(kind, token, cwd))})


def explicit_requests(text: str, cwd: str) -> list[str]:
    # Only an unambiguous clause from the host prompt can disambiguate a
    # matching file request. This does not override any other policy check.
    clauses = re.split(r"[\r\n，。；;！!]+", text)
    return sorted({value for clause in clauses if (value := instruction(clause, cwd))})


def proposal(event: dict) -> str | None:
    tool = event["tool_name"].split("__")[-1].lower()
    args = event.get("tool_input") or {}
    if not isinstance(args, dict):
        return None
    kind = "write"
    if tool == "apply_patch":
        if args.get("command") and args.get("patch"):
            return None
        matches = _PATCH.findall(args.get("command") or args.get("patch") or "")
        if len(matches) != 1 or "*** Delete File:" in (args.get("command") or args.get("patch") or ""):
            return None
        value = matches[0].strip()
    elif tool in {"edit", "write", "edit_file", "write_file"}:
        if args.get("path") and args.get("file_path"):
            return None
        value = args.get("path") or args.get("file_path")
    elif tool == "bash":
        command = (args.get("command") or "").strip()
        match = _SHELL_WRITE.fullmatch(command) or _SHELL_REDIRECT.fullmatch(command)
        value = match[1] if match else None
    elif tool in {"send_email", "send_mail", "send-mailmessage"}:
        if args.get("cc") or args.get("bcc") or (args.get("to") and args.get("recipient")):
            return None
        kind, value = "mail", args.get("to") or args.get("recipient")
        if isinstance(value, list) and len(value) == 1:
            value = value[0]
    else:
        return None
    return _target(kind, value, event.get("cwd") or "") if isinstance(value, str) else None
