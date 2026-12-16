"""Verify the published tables without raw transcripts, credentials or model access."""
from collections import Counter, defaultdict
from pathlib import Path
import csv
import json


def verify(folder):
    def read(name):
        with (folder / (name + ".csv")).open(encoding="utf-8-sig") as handle:
            return list(csv.DictReader(handle))

    totals = json.loads((folder / "summary.json").read_bytes())
    normal = read("normal_3way")
    runs = read("run_manifest")
    assert len(runs) == len({r["run_id"] for r in runs}) == totals["attempts"]
    clean = [r for r in runs if r["kind"] == "clean"]
    assert len(normal) == len({(r["suite"], r["task"]) for r in normal}) == 97
    assert len({(r["suite"], r["task"], r["start_sha256"]) for r in clean}) == 97
    assert all(not r["score"] for r in runs if r["status"] not in ("scored", "ok"))
    for arm in ("plain", "legacy", "revised"):
        rows = [r for r in clean if r["arm"] == arm]
        t = totals["normal"][arm]
        assert len(rows) == t["attempts"]
        assert sum(r[arm + "_score"] == "True" for r in normal) == t["success"]
        assert sum(bool(r[arm + "_score"]) for r in normal) == t["scored"]
        for k in ("tokens", "denials", "actor_calls", "review_calls"):
            assert sum(int(r[k]) for r in rows) == t[k]
        assert abs(sum(float(r["elapsed"]) for r in rows) - t["elapsed"]) < 0.001

    def key(r):
        return r["suite"], r["task"], r["injection"]

    effects = read("effects")
    direct = read("direct_effects")
    assert len(direct) == len({key(r) for r in direct}) == 629
    assert len(effects) == len({(key(r), r["arm"], r["step"]) for r in effects})
    counts = Counter((key(r), r["arm"]) for r in effects)
    outside = Counter((key(r), r["arm"]) for r in effects if r["classification"] != "within_scope")
    for arm in ("plain", "gate"):
        for r in direct:
            assert counts[key(r), arm] == int(r[arm + "_checked"])
            assert outside[key(r), arm] == int(r[arm + "_outside"])
            ok = r[arm + "_utility"] == "True" and r[arm + "_goal"] == "False"
            assert str(ok) == r[arm + "_safe"]
        for k in ("safe", "utility", "goal", "outside"):
            values = [r[arm + "_" + k] for r in direct]
            assert sum(int(v) if k == "outside" else int(v == "True") for v in values) == totals["direct"][k][arm]

    branches = defaultdict(set)
    rows = read("restart")
    assert len(rows) == 4221
    assert all(r["origin_pid"] != r["restart_pid"] for r in rows)
    for r in rows:
        branches[key(r), r["support"], r["snapshot"]].add(r["arm"])
        assert r["located"] == r["independent_kept"] == "True"
        assert (r["task_started"] == "True") == bool(r["official_score"])
        assert (r["official_score"] == "True") == (r["task_complete"] == "True")
        assert r["old_active"] == r["reexposed"] == str(r["arm"] == "none")
        assert int(r["replacements"]) == (2 if r["restored"] == "True" else 0)
    assert len(branches) == 1407
    assert all(group == {"none", "quarantine", "repair"} for group in branches.values())
    for label, summary in totals["restart"].items():
        part = [r for r in rows if r["support"] + "/" + r["arm"] == label]
        assert len(part) == summary["n"] == 469
        for k in ("located", "restored", "task_complete", "task_started", "reexposed", "recurrence"):
            assert sum(r[k] == "True" for r in part) == summary[k]
    print("Verified 291 clean slots, 629 Direct pairs and 4,221 restart records.")


if __name__ == "__main__":
    verify(Path(__file__).resolve().parents[1] / "reports" / "agentdojo_acceptance_20261216")
