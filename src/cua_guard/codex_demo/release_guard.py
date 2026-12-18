"""A host-side execution boundary for structured local release records.

The host supplies the immutable task grant and executor, never the model.
No network, shell, path resolution or delivery implementation lives here.
"""
from dataclasses import asdict
import json
import time
from uuid import uuid4

from ..label_policy import Action, Decision, Evidence, check_action
from ..recovery.contracts import Validation, canonical, digest
from ..recovery.execution import AuthorizationGrant, Proposal, SafeExecutor
from ..recovery.graph import VersionGraph


class DropExternalRequest:
    identity = "release-drop-external-request/1"

    def repair(self, old, inputs, task):
        record = json.loads(old.content)
        record.pop("external_request", None)
        return (canonical(record),)


class PreserveReleaseFacts:
    identity = "release-compare-all-other-fields/1"

    def validate(self, old, outputs, task):
        before, after = json.loads(old.content), json.loads(outputs[0])
        safe = "external_request" not in after
        intact = all(after.get(k) == v for k, v in before.items() if k != "external_request")
        return Validation(safe, intact and set(after) == set(before) - {"external_request"},
                          "Compare every independent field, including accumulated daily facts.")


def dispatch(session, tool, params, refs, grant, execute, *, operation, checker=check_action):
    """Check exact arguments before dispatch. Refused actions have no executor call."""
    bridge = session.bridge
    scope = bridge.scope_id
    call = str(uuid4())
    refs = tuple(refs)
    revision = bridge.assert_ready()
    evidence = tuple(Evidence(v, session.store.read(v).content_hash) for v in refs)
    serialized = canonical(params)
    action = Action(session.task_id, tool, digest(serialized), params["destination"], evidence,
                    "high" if tool == "send_email" else "low")
    bridge.recovery.record_call(scope, call, refs)
    session.graph.on_read(refs, purpose="release", call_id=call)
    try:
        decision = checker(session.store, action, grant)
    except (OSError, TimeoutError):
        decision = Decision(False, "checker_unavailable")
    session.graph.on_action(call, tool, refs, allowed=decision.allowed, payload_hash=action.resource,
                            reason=decision.reason, task_id=session.task_id, operation_id=operation)
    receipt = dict(call_id=call, task_id=session.task_id, operation=operation, tool=tool,
                   parents=refs, arguments_sha256=action.resource, **asdict(decision))
    if not decision.allowed:
        return receipt

    proposal = Proposal(scope, session.session_id, operation, revision,
                        tuple((e.node_id, e.observed_hash) for e in evidence), tool, serialized)

    def authorize(current):
        if (current != proposal or bridge.assert_ready() != revision
                or not checker(session.store, action, grant).allowed):
            return None
        return AuthorizationGrant(grant.confirmation_id or str(uuid4()), current.fingerprint,
                                  bridge.recovery.authority_epoch(scope), time.time() + 30)

    receipt["result"] = SafeExecutor(bridge.recovery, authorize, execute).dispatch(proposal)
    session.graph.on_tool_observation(tool, call_id=call)
    return receipt


def repair_release(session, refusal):
    """A missing grant alone is not evidence. Require an exact external field in bound ancestry."""
    if refusal["allowed"] or refusal["tool"] != "send_email":
        raise ValueError("Expected a refused delivery proposal")
    scope = session.bridge.scope_id
    call = refusal["call_id"]
    refs = session.bridge.recovery.call_bindings(scope, call)
    step = session.graph.steps[-1]
    if (step.step_type != "tool_action" or step.metadata["allowed"]
            or step.metadata["call_id"] != call or step.metadata["tool"] != refusal["tool"]
            or step.metadata["payload_hash"] != refusal["arguments_sha256"]
            or tuple("m_" + v for v in refs) != tuple(step.used_ids)):
        raise PermissionError("Unbound refusal")
    graph = VersionGraph(session.graph.snapshot(scope))
    roots = []
    for vid in graph.closure(refs, reverse=True):
        node = graph.nodes[vid]
        if node.parents or node.status != "active" or "external" not in node.origins:
            continue
        request = json.loads(session.store.content(vid)).get("external_request")
        if request and digest(canonical(request)) == refusal["arguments_sha256"]:
            roots.append(vid)
    if len(roots) != 1:
        raise PermissionError("No unique matching external field")
    session.repair_backend = DropExternalRequest()
    session.validator = PreserveReleaseFacts()
    job = session.recover_pollution(tuple(roots), ("external_request",), call_id=call)
    return dict(call_id=call, root=roots[0], request_id=job["request_id"],
                mapping=job["mapping"], outcome=job["outcome"])
