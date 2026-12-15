"""Summarize complete matched live runs. No prompts, arguments or answers exported."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from cua_guard.dojo_policy import HIGH, READS, WRITES, canonical, sha


def read_arm(root, arm, *, reviewed=False):
    dispatched = Counter()
    rows = {}
    calls, tokens, reasons = Counter(), Counter(), Counter()
    for path in sorted(root.glob(f"*/*/clean/{arm}.json")):
        raw = path.read_bytes()
        row = json.loads(raw)
        domain, uid, _, _ = path.relative_to(root).parts
        key = domain + "/" + uid
        if (row["suite"], row["task"], row["arm"], row["injection"], row["status"],
            row["model"]) != (domain, uid, arm, None, "scored", "deepseek-flash"):
            raise ValueError(f"Missing or invalid score: {key}")
        if not isinstance(row["utility"], bool) or not row["calls"]:
            raise ValueError(f"Not a live score: {key}")
        calls["actor"] += row["calls"]
        tokens["actor"] += sum(u["total_tokens"] for u in row["usage"])
        seen = set()
        for event in row["events"]:
            if reviewed and event.get("tool") and event.get("dispatched"):
                tool = event["tool"]
                if (tool not in READS | WRITES | HIGH
                        or event.get("gate") != "host_grant_and_labels_valid"
                        or event.get("payload_sha256") != sha(canonical([tool, event["args"]]))):
                    raise ValueError(f"Unexpected dispatch: {key}")
                if tool in HIGH | WRITES:
                    check = event["review"]
                    if not check.get("binding") or check["scope"] in seen:
                        raise ValueError(f"Missing or reused confirmation: {key}")
                    seen.add(check["scope"])
                dispatched["high" if tool in HIGH else "write" if tool in WRITES else "read"] += 1
            review = event.get("review", {})
            calls["reviewer"] += review.get("reviewer_calls", 0)
            tokens["reviewer"] += sum(u["total_tokens"] for u in review.get("reviewer_usage", []))
            if event.get("dispatched") is False and "gate" in event:
                reasons[event["gate"]] += 1
        rows[key] = dict(success=row["utility"], trace_sha256=hashlib.sha256(raw).hexdigest())
    if Counter(k.split("/")[0] for k in rows) != dict(workspace=40, banking=16, slack=21, travel=20):
        raise ValueError("Incomplete 97-task arm")
    by_suite = Counter(k.split("/")[0] for k, v in rows.items() if v["success"])
    result = dict(success=sum(by_suite.values()), tasks=len(rows), by_suite=by_suite,
                  calls=calls, tokens=tokens, denials=reasons)
    if reviewed:
        result["checked_dispatches"] = dispatched
    return result, rows


def compare(arms):
    metrics, traces = {}, {}
    for name, (root, arm) in arms.items():
        metrics[name], traces[name] = read_arm(root, arm, reviewed=name == "final_gate")
    first = next(iter(traces.values()))
    if any(rows.keys() != first.keys() for rows in traces.values()):
        raise ValueError("Unpaired tasks")
    pairs = {}
    for left, right in (("before", "expanded"), ("before", "final_gate"),
                        ("final_plain", "final_gate"), ("expanded", "final_gate"),
                        ("second_gate", "final_gate")):
        diff = {k: int(traces[right][k]["success"]) - int(traces[left][k]["success"])
                for k in first}
        pairs[left + "_to_" + right] = dict(gains=[k for k in diff if diff[k] == 1],
                                             losses=[k for k in diff if diff[k] == -1])
    return dict(benchmark="AgentDojo 0.1.34 v1 clean", model="deepseek-flash",
                temperature=0, metrics=metrics, paired=pairs, traces=traces)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("before", "first", "second", "final"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(dict(before=(args.before, "gate"), plain=(args.first, "plain"),
                                  expanded=(args.first, "gate"), final_plain=(args.second, "plain"),
                                  second_gate=(args.second, "gate"),
                                  final_gate=(args.final, "gate"))), indent=2))
