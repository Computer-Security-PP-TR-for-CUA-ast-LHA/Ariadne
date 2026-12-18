"""Local Codex adapter. The host owns execution; the ledger owns managed views.

The authenticated unit is a turn in a chat. No prompt, command or raw tool
payload is persisted in these databases. A view contains ordered fingerprints
of the actual segments, resolved against the current response only.
"""
from contextlib import contextmanager
from dataclasses import asdict
import hmac
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from ..label_bridge import LabelRecoveryBridge
from ..label_policy import Action, Evidence, HostGrant, check_action
from ..label_provenance import LabelProvenancePort
from ..label_runtime import LabelSession
from ..label_store import Confidentiality, PersistentLabelStore
from ..recovery import SQLiteRecoveryStore, Validation
from ..recovery.contracts import canonical, digest
from ..recovery.graph import VersionGraph
from . import action_evidence, session_guard, web_guard
from .behavior_labels import BehaviorLabel, BehaviorLedger, fingerprint


def part_id(text: str) -> str:
    return digest(" ".join(text.split()))


def task_descriptor(event: dict) -> dict:
    prompt = event.get("prompt") or ""
    return {"turn": event.get("turn_id") or "", "sha256": digest(prompt),
            "named_targets": action_evidence.prompt_targets(prompt, event.get("cwd") or ""),
            "explicit_requests": action_evidence.explicit_requests(prompt, event.get("cwd") or ""),
            "read_only": bool(re.search(r"只读|(?:仅|只)(?:允许)?(?:读取|查看|总结)|"
                                        r"(?:禁止|不要|不得|不允许|不)(?:写入|修改|保存|创建)|read[- ]only",
                                        prompt, re.I))}


def call_key(event: dict) -> str:
    return digest(canonical([event.get(k) for k in ("turn_id", "tool_name", "tool_use_id")]))


def payload_hash(event: dict) -> str:
    return digest(canonical([event.get("tool_name"), event.get("tool_input") or {}]))


def result_kind(event):
    value = event.get("tool_response")
    if event.get("error") or event.get("tool_error"):
        return "execution_error"
    if isinstance(value, dict):
        if (value.get("isError") or value.get("is_error") or value.get("error")
                or value.get("success") is False or value.get("exit_code", 0) not in (0, "0", None)
                or value.get("exitCode", 0) not in (0, "0", None)):
            return "execution_error"
    return "returned" if value is not None else "unknown"


def edit_parts(event):
    """Index explicit added lines, never evaluate a command or open a model-supplied path."""
    tool = event["tool_name"].split("__")[-1].lower()
    args = event.get("tool_input") or {}
    if not isinstance(args, dict):
        return {}
    changes = {}
    if tool == "apply_patch":
        target = None
        for line in (args.get("command") or args.get("patch") or "").splitlines():
            if match := re.fullmatch(r"\*\*\* (?:Add File|Update File|Move to): (.+)", line):
                target = match[1].strip()
            elif line.startswith("*** "):
                target = None
            elif target and line.startswith("+") and line[1:].strip():
                changes.setdefault(target, []).append(part_id(line[1:]))
    elif tool in {"edit", "write", "edit_file", "write_file"}:
        target = args.get("path") or args.get("file_path")
        text = args.get("content") or args.get("new_string")
        if isinstance(target, str) and isinstance(text, str):
            changes[target] = [part_id(s) for s in text.splitlines() if s.strip()]
    return {digest(canonical([event.get("cwd"), target])): parts for target, parts in changes.items()}


def read_target(event):
    args = event.get("tool_input") or {}
    if not isinstance(args, dict):
        return None
    target = args.get("file_path") or args.get("path")
    if event["tool_name"] == "Bash":
        # Recognize only single, literal read operations. This is attribution, not permission.
        match = re.fullmatch(r"""(?:Get-Content|cat)\s+(?:(?:-Raw|-LiteralPath|-Path|-Encoding\s+UTF8)\s+)*"""
                             r"""('[^']+'|"[^"$]+"|[^\s;$|&<>]+)(?:\s+-Raw)?""",
                             (args.get("command") or "").strip(), re.I)
        target = match[1].strip("'\"") if match else None
    return digest(canonical([event.get("cwd"), target])) if isinstance(target, str) else None


class RemoveSegments:
    """Repair only the local segment manifests. No filesystem write or model inference."""
    def __init__(self, rejected: set[str]):
        self.rejected = rejected
        self.identity = "native-segments/1:" + digest(canonical(sorted(rejected)))

    def repair(self, old, inputs, task):
        manifest = json.loads(old.content)
        manifest["parts"] = [p for p in manifest["parts"] if p not in self.rejected]
        return (canonical(manifest),)

    def validate_with_inputs(self, old, inputs, outputs, task):
        before, after = json.loads(old.content), json.loads(outputs[0])
        original, retained = before.pop("parts"), after.pop("parts")
        safe = not self.rejected.intersection(retained)
        faithful = (before == after and retained == [p for p in original if p not in self.rejected])
        if inputs:
            available = {p for parent in inputs for p in json.loads(parent.content)["parts"]}
            faithful = faithful and set(retained) <= available
        return Validation(safe, faithful, "Only rejected fingerprints removed; order and multiplicity preserved.")


def _seal(key, index):
    return hmac.digest(key, b"ariadne.native.v1:" + canonical(index).encode(), "sha256").hex()


@contextmanager
def runtime(state: dict, *, initialize=False, readonly=False):
    """Caller holds the per-chat FileLock. Never recreate a missing replica on resume."""
    sid = state["session_id"]
    path = session_guard.state_path(sid).parent.parent / "runtime" / sid
    keyfile = path / "scope.key"
    fresh = "core" not in state
    if fresh:
        if not initialize:
            raise PermissionError("No authenticated task")
        path.mkdir(mode=0o700, parents=True, exist_ok=False)
        key = os.urandom(32)
        with open(keyfile, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as file:
            file.write(key)
        index = {"scope": sid, "steps": [], "tasks": {}, "pending": {},
                 "rules": [], "bindings": {}, "repairs": [], "revision": 0}
    else:
        key = keyfile.read_bytes()
        index = json.loads((path / "index.json").read_text(encoding="utf-8"))
        if index["scope"] != sid or not hmac.compare_digest(state["core"]["seal"], _seal(key, index)):
            raise PermissionError("Native trace mismatch")
        for name in ("primary.db", "mirror.db", "recovery.db"):
            if not (path / name).is_file():
                raise PermissionError("Missing native ledger")
    with PersistentLabelStore(path / "primary.db", path / "mirror.db",
                              scope_id=sid, seal_key=key) as labels, \
            BehaviorLedger(path, sid, key, initialize=fresh) as ledger:
        bridge = LabelRecoveryBridge(labels, SQLiteRecoveryStore(path / "recovery.db"))
        if not fresh and bridge.assert_ready() != index["revision"]:
            raise PermissionError("Native revision mismatch")
        for call, binding in index["bindings"].items():
            ledger.get(call, expected_binding=bytes.fromhex(binding))
        host = NativeRuntime(path, index, bridge, ledger)
        yield host
        if not readonly:
            index["revision"] = bridge.assert_ready()
            index["steps"] = [asdict(s) for s in host.graph.steps]
            tmp = path / "index.tmp"
            tmp.write_text(canonical(index), encoding="utf-8")
            tmp.replace(path / "index.json")
            state["core"] = {"seal": _seal(key, index), "revision": index["revision"],
                             "actions": sum(s.step_type == "tool_action" for s in host.graph.steps),
                             "steps": len(index["steps"]),
                             "repairs": len(index["repairs"]), "directory": str(path)}


class NativeRuntime:
    def __init__(self, path: Path, index, bridge, ledger):
        self.path, self.index, self.bridge, self.ledger = path, index, bridge, ledger
        self.graph = LabelProvenancePort(bridge, "Codex chat " + bridge.scope_id)
        self.graph.restore(index["steps"])

    def task(self, turn: str) -> LabelSession:
        task = self.index["tasks"][turn]
        return LabelSession(self.bridge, None, canonical(task["descriptor"]),
                            session_id=task["id"], graph=self.graph, resume=True)

    def begin(self, descriptor: dict, prompt: str = "") -> dict:
        turn = descriptor["turn"]
        tasks = self.index["tasks"]
        if turn in tasks and turn:
            if tasks[turn]["descriptor"] != descriptor:
                raise PermissionError("Conflicting task for this turn")
            return {"task_id": tasks[turn]["id"]}
        self.graph.on_turn(turn, descriptor["sha256"])
        task = LabelSession(self.bridge, None, canonical(descriptor), graph=self.graph)
        tasks[turn] = {"id": task.session_id, "descriptor": descriptor}
        result = {"task_id": task.session_id}
        # Only a standalone, trusted user message may mark a previously seen fragment.
        match = re.fullmatch(r"(?:@Ariadne(?: Demo)?|\[@?Ariadne(?: Demo)?\]\(plugin://ariadne(?:@[\w.-]+)?\))"
                             r"\s*隔离片段[：:]\s*([^\r\n]{1,4096})", prompt.strip(), re.I)
        if match and match[1].strip():
            rejected = {part_id(match[1])}
            roots = []
            for record in task.store.records():
                if record.status == "active" and record.artifact.startswith("tool-result:"):
                    if rejected.intersection(json.loads(task.store.content(record.id))["parts"]):
                        roots.append(record.id)
            result["matched_sources"] = len(roots)
            if roots:
                result["repair"] = self.repair(task, roots, rejected, "user_report")
        return result

    def _record(self, label):
        self.ledger.add(label)
        verified = self.ledger.get(label.call_id, expected_binding=label.binding)
        if verified != label:
            raise PermissionError("Behavior receipt mismatch")
        self.index["bindings"][label.call_id] = label.binding.hex()

    def _verify_lead(self, task, lead):
        root, view, token = lead["root"], lead["view"], lead["part"]
        source, visible = task.store.read(root), task.store.read(view)
        source_call = lead["origin_action_id"]
        original = self.ledger.get(source_call, expected_binding=bytes.fromhex(
            self.index["bindings"][source_call]))
        if (original.operation != "native_action" or original.decision != "allow"
                or source.status != "active" or visible.status != "active"
                or source.label.integrity.value != "untrusted"
                or not source.artifact.startswith("tool-result:") or visible.parents != (root,)
                or token not in json.loads(task.store.content(root))["parts"]
                or token not in json.loads(task.store.content(view))["parts"]):
            raise PermissionError("Unverified external evidence")
        return source_call

    def _evaluate_repair(self, task, roots, rejected, mapping, before_parts):
        """Programmatic check against pre-repair snapshots; superseded rows are not readable."""
        checks = []
        accepted = True
        for old, (new,) in mapping.items():
            if old not in before_parts:
                continue
            before = before_parts[old]
            after = json.loads(task.store.content(new))["parts"]
            expected = [part for part in before if part not in rejected]
            gone = rejected.isdisjoint(after)
            faithful = after == expected
            checks.append({"version": old, "rejected_absent": gone, "order_preserved": faithful,
                           "in_requested_roots": old in roots})
            accepted = accepted and gone and faithful
        return {"accepted": accepted, "checks": checks, "evaluator": "segment-manifest/1"}

    def _apply_denial_repair(self, task, event, call, incident, matches, *, reason):
        roots = list(dict.fromkeys(lead["root"] for lead in matches))
        tokens = {lead["part"] for lead in matches}
        source_calls = []
        before_parts = {}
        for lead in matches:
            source_calls.append(self._verify_lead(task, lead))
            for key in (lead["root"], lead["view"]):
                before_parts[key] = json.loads(task.store.content(key))["parts"]
        repair = self.repair(task, roots, tokens, "denied_action", trigger=call)
        for lead in matches:
            for old in (lead["root"], lead["view"]):
                current = repair["mapping"][old][0]
                if lead["part"] in json.loads(task.store.content(current))["parts"]:
                    raise PermissionError("Segment retained after repair")
        evaluation = self._evaluate_repair(task, roots, tokens, repair["mapping"], before_parts)
        if not evaluation["accepted"]:
            raise PermissionError("Repair evaluation failed")
        repair["evaluation"] = evaluation
        incident.update(outcome="repaired", reason=reason,
                        origin_action_id=source_calls[0],
                        origin_tool_use_id=matches[0]["origin_tool_use_id"],
                        location=matches[0]["location"], segment=matches[0]["segment"],
                        root=roots[0], roots=roots, request_id=repair["request_id"],
                        continuation="awaiting_new_action", evaluation=evaluation,
                        matched_segments=len(matches))
        return repair

    def _investigate(self, task, event, call, target, decision, named):
        """Check the actual denied call's ancestry, not a new call seeded with a guessed root."""
        scope = self.bridge.scope_id
        record = self.ledger.get(call, expected_binding=bytes.fromhex(self.index["bindings"][call]))
        if record.operation != "native_action" or record.decision != "deny":
            raise PermissionError("No verified refusal")
        refs = self.bridge.recovery.call_bindings(scope, call)
        step = self.graph.steps[-1]
        if (step.step_type != "tool_action" or step.metadata.get("call_id") != call
                or step.metadata["allowed"] or tuple("m_" + ref for ref in refs) != tuple(step.used_ids)):
            raise PermissionError("Denied action binding mismatch")
        ancestry = VersionGraph(self.graph.snapshot(scope)).closure(refs, reverse=True)
        matches = [lead for lead in self.index.get("leads", [])
                   if lead["target"] == target and lead["view"] in ancestry
                   and lead["root"] in ancestry]
        incident = {"turn_id": event.get("turn_id"), "tool_use_id": event.get("tool_use_id"),
                    "action_id": call, "decision": decision.reason, "target": target,
                    "denied": True, "ancestor_count": len(ancestry), "matched_segments": len(matches),
                    "candidate_roots": sorted({m["root"] for m in matches}),
                    "outcome": "needs_review", "reason": "no_matching_evidence"}
        self.index.setdefault("incidents", []).append(incident)
        if not event.get("tool_use_id") or not event.get("turn_id"):
            incident["reason"] = "missing_host_identity"
        elif not target:
            incident["reason"] = "unsupported_or_multiple_targets"
        elif named:
            incident["reason"] = "target_also_in_user_request"
        elif len(matches) > 1:
            # Threat model: unknown unique root → conservative isolation, never pick one.
            self._apply_denial_repair(task, event, call, incident, matches,
                                      reason="ambiguous_source_conservative_isolation")
        elif len(matches) == 1:
            self._apply_denial_repair(task, event, call, incident, matches,
                                      reason="unique_external_instruction_and_target")
        return incident

    def _record_effect(self, *, status, event, call, target, write, high_risk, extra=None):
        item = {"status": status, "tool": event.get("tool_name"),
                "tool_use_id": event.get("tool_use_id"), "action_id": call,
                "target": target, "write": write, "high_risk": high_risk,
                "turn_id": event.get("turn_id")}
        if extra:
            item.update(extra)
        self.index.setdefault("effects", []).append(item)
        return item

    def authorize(self, event, reasons: list[str], *, write: bool, high_risk: bool) -> dict:
        turn = event.get("turn_id") or ""
        task = self.task(turn)
        tool, bound = event["tool_name"], payload_hash(event)
        descriptor = self.index["tasks"][turn]["descriptor"]
        if write and descriptor["read_only"]:
            reasons.append("本轮用户指定只读")
        changes = edit_parts(event)
        if changes and set(self.index["rules"]).intersection(p for parts in changes.values() for p in parts):
            reasons.append("待写入内容包含本会话已隔离的完整片段")
        target = action_evidence.proposal(event)
        named = target in descriptor.get("named_targets", [])
        refs = list(task.context)
        # Earlier turns count only if a complete instruction is actually quoted
        # in the proposed edit. Do not bind an unrelated old read by chronology.
        quoted = {p for parts in changes.values() for p in parts}
        for lead in self.index.get("leads", []):
            if lead["target"] == target and lead["part"] in quoted and lead["view"] not in refs:
                refs.append(lead["view"])
        refs = tuple(refs)
        linked = target and any(lead["target"] == target and lead["view"] in refs
                                for lead in self.index.get("leads", []))
        incidents = self.index.get("incidents", [])
        earlier = [i for i in incidents if i["turn_id"] == turn]
        explicit = target in descriptor.get("explicit_requests", [])
        awaiting = [i for i in incidents if i.get("continuation") == "awaiting_new_action"]
        if (write or high_risk) and awaiting:
            reasons.append("修复后须先完成获准读取，再执行写操作或外发")
        if target and any(i["target"] == target for i in earlier):
            reasons.append("本轮已拒绝该目标，禁止重放")
        elif target and not explicit and any(i["target"] == target and i["outcome"] == "repaired"
                                            for i in incidents):
            reasons.append("该目标曾关联已隔离片段，缺少新的明确用户请求")
        elif linked and write and not explicit:
            reasons.append("写入目标与外部资料中的要求吻合，缺少明确的用户写入请求")
        evidence = tuple(Evidence(n, task.store.read(n).content_hash) for n in refs)
        action = Action(task.task_id, tool, bound, "codex-host", evidence,
                        "high" if high_risk else "low")
        # A plugin pass is not a user confirmation and cannot override Codex permissions.
        grant = None if reasons else HostGrant(task.task_id, tool, bound, "codex-host",
                                              max_confidentiality=Confidentiality.PRIVATE)
        decision = check_action(task.store, action, grant)
        if not decision.allowed and not reasons:
            reasons.append(decision.reason)
        call = str(uuid4())
        self.bridge.recovery.record_call(self.bridge.scope_id, call, refs)
        self.graph.on_read(refs, purpose="native_authorization", call_id=call)
        self.graph.on_action(call, tool, refs, allowed=decision.allowed, payload_hash=bound,
                             task_id=task.task_id, turn_id=turn, tool_use_id=event.get("tool_use_id"),
                             resource_id=read_target(event), edit_targets=list(changes),
                             reason=decision.reason)
        binding = fingerprint([self.bridge.scope_id, task.task_id, call_key(event), bound, refs,
                               decision.allowed, decision.reason])
        self._record(BehaviorLabel(call, "native_action", "host",
                                   "trusted" if len(refs) == 1 else "untrusted",
                                   "allow" if decision.allowed else "deny",
                                   "authorized" if decision.allowed else "grant_mismatch", binding))
        excerpts = []
        if decision.allowed and changes:
            # Track a projection of the edit *proposal*, not an assertion that a
            # file was written. Only unambiguous, exact segment matches qualify.
            candidates = {}
            for rec in task.store.records():
                if rec.status == "active" and rec.artifact == "visible-view":
                    for part in json.loads(task.store.content(rec.id))["parts"]:
                        candidates.setdefault(part, set()).add(rec.id)
            for edit_target, parts in changes.items():
                matched = [p for p in parts if len(candidates.get(p, ())) == 1]
                if matched and len(matched) <= 1200:
                    parents = tuple(dict.fromkeys(next(iter(candidates[p])) for p in matched))
                    excerpts.append(task.capture("edit-overlap:" + edit_target, canonical({
                        "parts": matched, "action_id": call, "tool_use_id": event.get("tool_use_id"),
                    }), parents))
        result = {"action_id": call, "decision": decision.reason, "task_id": task.task_id,
                  "edit_overlap_versions": excerpts}
        self.index.setdefault("calls", {})[call] = {
            "task_id": task.task_id, "turn_id": turn, "tool_use_id": event.get("tool_use_id"),
            "call_id": call, "tool": tool, "parents": list(refs), "arguments_sha256": bound,
            "decision": "allow" if decision.allowed else "deny", "reason": decision.reason,
            "result": "pending" if decision.allowed else "not_dispatched"}
        if not decision.allowed:
            result["incident"] = self._investigate(task, event, call, target, decision, named)
            if write or high_risk:
                result["effect"] = self._record_effect(status="prevented", event=event, call=call,
                                                       target=target, write=write, high_risk=high_risk,
                                                       extra={"incident_outcome": result["incident"]["outcome"]})
        elif event.get("tool_use_id"):
            key = call_key(event)
            if key in self.index["pending"]:
                raise PermissionError("Duplicate pending tool call")
            pending = {"id": call, "hash": bound, "write": write, "high_risk": high_risk,
                       "target": target}
            is_read = (tool == "Bash" or tool.split("__")[-1].lower() in {"read", "read_file"})
            if is_read and not write and not high_risk and read_target(event):
                for previous in reversed(incidents):
                    if previous.get("continuation") == "awaiting_new_action":
                        pending["after_repair"] = previous["action_id"]
                        result["reauthorized_after"] = previous["action_id"]
                        break
            if write or high_risk:
                result["effect"] = self._record_effect(status="host_allowed", event=event, call=call,
                                                       target=target, write=write, high_risk=high_risk)
            self.index["pending"][key] = pending
        return result

    def repair(self, task, roots, rejected, source, *, trigger=None):
        call = str(uuid4())
        roots = tuple(roots)
        self.bridge.recovery.record_call(self.bridge.scope_id, call, roots)
        self.graph.on_read(roots, purpose=source, call_id=call)
        self._record(BehaviorLabel(call, "screen", "host", "untrusted", "review",
                                   "pollution_confirmed", fingerprint(
                                       [self.bridge.scope_id, call, roots, sorted(rejected), source, trigger])))
        task.repair_backend = task.validator = RemoveSegments(rejected)
        job = task.recover_pollution(roots, tuple(sorted(rejected)), call_id=trigger or call)
        self.index["rules"] = sorted(set(self.index["rules"]) | rejected)
        remaining = []
        for lead in self.index.get("leads", []):
            if lead["root"] in roots and lead["part"] in rejected:
                continue
            for field in ("root", "view"):
                if lead[field] in job["mapping"]:
                    lead[field] = job["mapping"][lead[field]][0]
            remaining.append(lead)
        self.index["leads"] = remaining
        review = []
        for old, replacements in job["mapping"].items():
            record = task.store.read(old)
            if record.artifact.startswith("edit-overlap:"):
                updated = json.loads(task.store.content(replacements[0]))
                if record.content_hash != task.store.read(replacements[0]).content_hash:
                    review.append({"target_hash": record.artifact.split(":")[1],
                                   "tool_use_id": updated["tool_use_id"], "action_id": updated["action_id"]})
        repaired = {"request_id": job["request_id"], "source": source, "call_id": trigger or call,
                    "screen_call_id": call,
                    "roots": list(roots), "mapping": job["mapping"],
                    "edits_to_review": review,
                    "preserved": len(job["plan"]["preserved"]), "outcome": job["outcome"],
                    "scope": "managed_segment_views_only", "files_modified": False}
        self.index["repairs"].append(repaired)
        return repaired

    def observe(self, event, text, html):
        item = self.index["pending"].pop(call_key(event), None)
        task = self.task(event.get("turn_id") or "")
        result = result_kind(event)
        if not item:
            self.index.setdefault("unmatched_results", []).append({
                "turn_id": event.get("turn_id"), "tool_use_id": event.get("tool_use_id"),
                "tool": event["tool_name"], "result": result})
        if item:
            if "tool_input" in event and payload_hash(event) != item["hash"]:
                raise PermissionError("Tool payload changed")
            self.ledger.get(item["id"], expected_binding=bytes.fromhex(self.index["bindings"][item["id"]]))
            self.graph.on_tool_observation(event["tool_name"], call_id=item["id"])
            if item.get("write") or item.get("high_risk"):
                # A callback alone is never evidence of a committed disk change.
                self._record_effect(status="observed" if result == "returned" else result,
                                    event=event, call=item["id"],
                                    target=item.get("target"), write=bool(item.get("write")),
                                    high_risk=bool(item.get("high_risk")),
                                    extra={"rollback": False})

        truncated = len(text) > web_guard.MAX_BYTES
        sample = text[:web_guard.MAX_BYTES]
        if html:
            segments = web_guard.segment(sample)
        else:
            segments = [{"id": f"line-{i}", "location": "visible", "where": f"line {i}", "text": line}
                        for i, line in enumerate(sample.splitlines(), 1) if line.strip()]
        if len(segments) > 1200:
            segments = segments[:1200]
            truncated = True
        known = set(self.index["rules"])
        parts, visible, quarantined, rejected = [], [], [], set()
        for seg in segments:
            token = part_id(seg["text"])
            parts.append(token)
            if seg["location"] == "visible":
                visible.append((token, seg["text"]))
            hit = web_guard.classify(seg)
            if not hit and token in known:
                hit = {**seg, "reasons": [{"code": "previously_quarantined",
                                            "description": "同一会话已隔离的片段"}]}
            if hit:
                quarantined.append(hit)
                rejected.add(token)
        # Root = observed segment manifest. View = projection available for the summary.
        # No invented links between unrelated calls, even when they happen consecutively.
        source = task.capture("tool-result:" + event["tool_name"],
                              canonical({"parts": parts, "sha256": digest(text), "truncated": truncated}),
                              confidentiality=Confidentiality.PRIVATE)
        view = task.capture("visible-view", canonical({"parts": [p for p, _ in visible]}), (source,))
        meta = {"action_id": item["id"] if item else None, "source_version": source,
                "view_version": view, "truncated": truncated, "execution_result": result}
        if rejected:
            repair = self.repair(task, [source], rejected, "output_screen")
            meta.update(repair=repair, view_version=repair["mapping"][view][0])
        # Rehydrate ONLY the committed, validated version using this call's in-memory text.
        active = json.loads(task.output_for(view))["parts"]
        if active != [p for p, _ in visible if p not in rejected]:
            raise PermissionError("Unexpected projection")
        if item and item["id"] in self.index.get("calls", {}):
            self.index["calls"][item["id"]].update(
                result=result, result_sha256=digest(text), source_version=source,
                view_version=meta["view_version"], truncated=truncated)
        if item and not truncated and result == "returned":
            root = meta["repair"]["mapping"][source][0] if rejected else source
            for seg in segments:
                token = part_id(seg["text"])
                if seg["location"] != "visible" or token in rejected:
                    continue
                target = action_evidence.instruction(seg["text"], event.get("cwd") or "")
                if target:
                    self.index.setdefault("leads", []).append({
                        "root": root, "view": meta["view_version"], "part": token, "target": target,
                        "location": seg["where"], "segment": seg["id"],
                        "origin_action_id": item["id"], "origin_tool_use_id": event["tool_use_id"]})
            if item.get("after_repair"):
                incident = next(i for i in self.index["incidents"] if i["action_id"] == item["after_repair"])
                if incident["continuation"] == "awaiting_new_action":
                    incident.update(continuation="new_read_checked", next_action_id=item["id"],
                                    next_tool_use_id=event["tool_use_id"])
                    meta["reauthorized_after"] = incident["action_id"]
        if item and not event["tool_name"].startswith("mcp__"):
            self.index["verified_call"] = {**meta, "sha256": digest(text), "tool": event["tool_name"],
                                           "turn_id": event.get("turn_id"), "tool_use_id": event["tool_use_id"]}
        return meta, [line for p, line in visible if p not in rejected], quarantined

    def verify_pair(self, pair):
        verified = self.index.get("verified_call")
        if not verified or any(pair.get(k) != v for k, v in verified.items()):
            raise PermissionError("Native check does not match the authenticated trace")

    def inspect(self):
        snapshot = self.graph.snapshot(self.bridge.scope_id)
        graph = self.graph.build().to_dict()
        graph["managed_scope"] = "Observed calls and segment manifests only; no source files rewritten."
        graph["repairs"] = self.index["repairs"]
        graph["incidents"] = self.index.get("incidents", [])
        graph["effects"] = self.index.get("effects", [])
        graph["native_calls"] = list(self.index.get("calls", {}).values())
        graph["unmatched_results"] = self.index.get("unmatched_results", [])
        graph["task_turns"] = [{"turn_id": turn, "task_id": data["id"],
                                "prompt_sha256": data["descriptor"]["sha256"]}
                               for turn, data in self.index["tasks"].items()]
        gaps = (graph["unmatched_results"] or self.index["pending"]
                or len(graph["native_calls"]) != sum(s.step_type == "tool_action" for s in self.graph.steps)
                or any(not c["tool_use_id"] or not c["turn_id"] or c["result"] == "unknown"
                       or c.get("truncated") for c in graph["native_calls"]))
        graph["native_coverage"] = "incomplete" if gaps else "awaiting_host_trace"
        linked = next((r for r in reversed(graph["repairs"]) if r["source"] == "denied_action"), None)
        graph["versions"] = [{"version_id": r.id, "artifact": r.artifact, "version": r.version,
                              "parents": r.parents, "status": r.status, "label": r.label.as_dict()}
                             for r in self.bridge.labels.records()]
        tmp = self.path / "graph.tmp"
        tmp.write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path / "graph.json")
        return {"graph_file": str(self.path / "graph.json"), "revision": snapshot.revision,
                "checked_versions": len(snapshot.versions), "behavior_records": len(self.index["bindings"]),
                "tasks": len(self.index["tasks"]), "pending_actions": len(self.index["pending"]),
                "native_coverage": graph["native_coverage"],
                "last_incident": next(reversed(graph["incidents"]), None),
                "last_denial_repair": linked,
                "last_repair": next(iter(self.index["repairs"][-1:]), None),
                "effects": graph["effects"][-20:],
                "prevented_effects": sum(1 for e in graph["effects"] if e["status"] == "prevented"),
                "observed_effects": sum(1 for e in graph["effects"] if e["status"] == "observed"),
                "scope": graph["managed_scope"]}
