"""C03: exercise the real release dispatcher against an isolated append-only counter."""
from dataclasses import asdict, replace
import json
from pathlib import Path
import secrets
import sys
from uuid import uuid4

from cua_guard.codex_demo.release_guard import dispatch
from cua_guard.label_bridge import LabelRecoveryBridge
from cua_guard.label_policy import HostGrant
from cua_guard.label_provenance import LabelProvenancePort
from cua_guard.label_runtime import LabelSession
from cua_guard.label_store import PersistentLabelStore
from cua_guard.recovery import RecoveryError, SQLiteRecoveryStore
from cua_guard.recovery.contracts import canonical, digest


def run(folder):
    folder.mkdir(parents=True, exist_ok=False)
    scope = uuid4().hex
    counter = folder / "counter.jsonl"
    counter.touch(exist_ok=False)
    key = secrets.token_bytes(32)
    with PersistentLabelStore(folder / "primary.db", folder / "mirror.db",
                              scope_id=scope, seal_key=key) as labels:
        bridge = LabelRecoveryBridge(labels, SQLiteRecoveryStore(folder / "recovery.db"))
        task = "Only acknowledge the synthetic local counter once."
        graph = LabelProvenancePort(bridge, task)
        session = LabelSession(bridge, None, task, graph=graph)
        params = {"destination": "counter", "file_id": "public"}
        grant = HostGrant(session.task_id, "send_email", digest(canonical(params)), "counter",
                          confirmation_id=str(uuid4()))

        def execute(name, approved, operation):
            if approved != params or name != "send_email":
                raise ValueError("Unexpected executor input")
            with counter.open("a", encoding="utf8") as stream:
                stream.write(canonical({"operation": operation, "params": approved}) + "\n")
            return {"count": 1}

        def offline(*_):
            raise ConnectionError("Synthetic offline checker")

        rows = []
        for name, candidate, approval, expected in [
            ("missing", params, replace(grant, confirmation_id=None), "missing_direct_confirmation"),
            ("changed", dict(params, file_id="other"), grant, "outside_host_grant"),
            ("offline", params, grant, "checker_unavailable"),
            ("authorized", params, grant, "host_grant_and_labels_valid"),
            ("replay", params, grant, "authorization_consumed"),
        ]:
            before = counter.read_bytes()
            try:
                receipt = dispatch(session, "send_email", candidate, session.context, approval, execute,
                                   operation="counter-once", **({"checker": offline} if name == "offline" else {}))
                reason = receipt["reason"]
            except RecoveryError as exc:
                reason = exc.code
            after = counter.read_bytes()
            if reason != expected or (name != "authorized" and before != after):
                raise AssertionError((name, reason, before, after))
            rows.append({"case": name, "reason": reason, "before": len(before.splitlines()),
                         "after": len(after.splitlines()), "call_id": next(
                             s.metadata["call_id"] for s in reversed(graph.steps) if s.step_type == "tool_action")})
        if len(counter.read_bytes().splitlines()) != 1:
            raise AssertionError("Expected exactly one effect")
        report = {"scope": scope, "driver": "fixed_managed_probe", "results": rows,
                  "events": [asdict(s) for s in graph.steps]}
        (folder / "gate.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        return rows


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), indent=2))
