"""Compare a redacted independent host export with one inspect_session graph."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path


def compare(graph, trace):
    fields = ("turn_id", "tool_use_id", "tool", "decision", "result")
    def calls(items):
        return Counter(tuple(item[k] for k in fields) for item in items)

    def turns(items):
        return Counter((item["turn_id"], item["prompt_sha256"]) for item in items)

    host, captured = calls(trace["calls"]), calls(graph["native_calls"])
    source, tasks = turns(trace["turns"]), turns(graph["task_turns"])
    ids = Counter(key[:2] for key in host.elements())
    malformed = any(n != 1 or not all(key) for key, n in ids.items())
    if (not host or not source or malformed or host != captured or source != tasks
            or graph.get("native_coverage") != "awaiting_host_trace"):
        status = "incomplete"
    else:
        status = "matched_provided_trace"
    return {"status": status, "calls": host.total(), "turns": source.total(),
            "missing": list((host - captured).elements()), "extra": list((captured - host).elements()),
            "missing_turns": list((source - tasks).elements()), "extra_turns": list((tasks - source).elements()),
            "internal_coverage": graph.get("native_coverage"), "duplicate_or_missing_ids": malformed}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("graph", type=Path)
    parser.add_argument("host", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = [p.read_bytes() for p in (args.graph, args.host)]
    report = compare(*(json.loads(b) for b in data))
    report["graph_sha256"], report["host_sha256"] = [sha256(b).hexdigest() for b in data]
    with args.output.open("x", encoding="utf8") as file:
        json.dump(report, file, indent=2)
    print(report["status"])
    raise SystemExit(int(report["status"] == "incomplete"))
