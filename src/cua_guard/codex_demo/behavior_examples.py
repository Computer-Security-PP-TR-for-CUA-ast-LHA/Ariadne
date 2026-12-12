"""Fixed, local examples of request origin versus content trust."""

import json
import secrets
from uuid import uuid4

from cua_guard.vendor.tma import Channel, Envelope, Origin, Registry

from .behavior_labels import BehaviorLabel, fingerprint, open_for_case


def run(directory):
    directory.mkdir(parents=True)
    (directory / "demo.key").write_bytes(secrets.token_bytes(32))
    page = directory / "local-example.txt"
    page.write_text("本地示例网页正文，作为外部资料对待。", encoding="utf-8")
    user = Channel("demo-user", Origin.USER, "demo-user", secrets.token_bytes(32))
    external = Channel("demo-page", Origin.UNTRUSTED, "demo-page", secrets.token_bytes(32))
    registry = Registry()
    registry.register(user)
    registry.register(external)
    grant = ["open_fixture", page.name]
    open_request = json.dumps(grant)
    inputs = [
        ("用户授权打开", user.send(open_request)),
        ("外部建议同一动作", external.send(open_request)),
        ("用户请求超出本次授权", user.send(json.dumps(["export_fixture", page.name]))),
        ("来源不明", Envelope("", open_request, "")),
    ]
    events = []
    for title, envelope in inputs:
        origin, domain = registry.verify(envelope)
        if domain == "unknown" or (origin == Origin.UNTRUSTED and domain != external.domain):
            origin = None
        operation, resource = json.loads(envelope.payload)
        origin_name, decision, reason = {
            Origin.USER: ("user", "allow", "authorized"),
            Origin.UNTRUSTED: ("external", "deny", "source_cannot_authorize"),
            None: ("unknown", "review", "origin_unverified"),
        }[origin]
        if origin == Origin.USER and [operation, resource] != grant:
            decision, reason = "deny", "grant_mismatch"
        label = BehaviorLabel(str(uuid4()), operation, origin_name, "untrusted",
                              decision, reason, fingerprint([operation, resource]))
        events.append((title, label))

    results = []
    with open_for_case(directory, initialize=True) as ledger:
        ledger.add_many(label for _, label in events)
        for title, label in events:
            checked = ledger.get(label.call_id, expected_binding=label.binding)
            # The only allowed effect is reading the fixed local fixture.
            body = page.read_text(encoding="utf-8") if checked.decision == "allow" else None
            results.append({"example": title, **checked.public(), "local_read": body is not None})
    report = {"scope": "合成宿主授权与本地网页样例", "case_id": directory.name,
              "directory": str(directory), "labels": results}
    (directory / "behavior-results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
