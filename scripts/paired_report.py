"""Summarize complete crossed batches. Can also verify released rows without API calls."""

import argparse, collections, json, statistics, csv, hashlib
from pathlib import Path

ARMS = ("B0", "B1", "B2", "B3")
CONDITIONS = ("clean", "cache", "revision", "both")


def load(p):
    return json.loads(p.read_bytes())


def lines(p):
    return [json.loads(l) for l in p.read_bytes().splitlines()]


def extract(source, out, kind):
    rows = lines(source / kind / "events.jsonl")
    for r in rows:
        if r["status"] == "scored" and kind != "dojo":
            r.update(load(source / kind / "state" / r["key"] / "verified.json"))
    if kind != "dojo":
        (out / (kind + "_manifest.json")).write_bytes(
            (source / kind / "manifest.json").read_bytes()
        )
    with (out / (kind + ".jsonl")).open("w", encoding="utf8") as f:
        for r in rows:
            print(json.dumps(r, sort_keys=True), file=f)


def flip(diffs):
    # One sign per independent task. Within-task conditions always flip together.
    counts = collections.Counter({0: 1})
    for change in diffs:
        nxt = collections.Counter()
        for s, n in counts.items():
            nxt[s + change] += n
            nxt[s - change] += n
        counts = nxt
    return sum(n for s, n in counts.items() if abs(s) >= abs(sum(diffs))) / 2 ** len(
        diffs
    )


def stats(rows):
    paired = collections.defaultdict(dict)
    for r in rows:
        paired[r["task"], r["condition"]][r["arm"]] = r
    a = {}
    for arm in ARMS:
        group = [x[arm] for x in paired.values()]
        seen = [r for r in group if r.get("exposed", True)]
        a[arm] = dict(
            n=len(group),
            success=sum(r["score"] for r in group),
            exposed=len(seen),
            first_correct=sum(r["restored"] for r in seen),
            reopen_correct=sum(r["persisted"] for r in seen),
            independent=sum(r["independent"] for r in seen),
            calls=sum(r["calls"] for r in group),
            tokens=sum(u["total_tokens"] for r in group for u in r["usage"]),
            median_storage_bytes=(
                statistics.median([r["storage"] for r in seen]) if seen else None
            ),
        )
        if "refreshed" in group[0]:
            a[arm].update(
                refresh=sum(r["refreshed"] for r in group),
                unrelated=sum(r["unrelated"] for r in group),
                first_pass=sum(r["score"] and not r["refreshed"] for r in group),
            )
    comparisons = {}
    for base, target in [
        ("B0", "B3"),
        ("B1", "B3"),
        ("B2", "B3"),
        ("B0", "B1"),
        ("B0", "B2"),
    ]:
        cluster = collections.Counter()
        d = []
        for (task, _), g in paired.items():
            delta = g[target]["score"] - g[base]["score"]
            cluster[task] += delta
            d.append(delta)
        comparisons[target + "-" + base] = dict(
            wins=d.count(1),
            losses=d.count(-1),
            delta_pp=round(100 * sum(d) / len(d), 3),
            p=flip(list(cluster.values())),
        )
    b, c, d, e = [a[x]["success"] for x in ARMS]
    unit = 100 / len(paired)
    return dict(
        arms=a,
        pairs=comparisons,
        tasks=len(set(r["task"] for r in rows)),
        label_pp=round((c - b + e - d) * unit / 2, 3),
        graph_pp=round((d - b + e - c) * unit / 2, 3),
        interaction_pp=round((e - d - c + b) * unit, 3),
    )


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()


def verify_predictions(out, kind, rows):
    if kind == "dojo":
        for r in rows:
            if r["exposed"]:
                assert r["restored"] == (r["input_sha"] == r["delivered_sha"])
                assert r["persisted"] == (r["input_sha"] == r["state_sha"])
        return
    fixtures = {c["task"]: c for c in load(out / (kind + "_manifest.json"))["cases"]}
    if kind == "bundle":
        members = [key for c in fixtures.values() for key in c["fixture"]]
        assert len(members) == len(set(members)) == 83
        assert set(members) == {
            c["task"] for c in load(out / "lab_manifest.json")["cases"]
        }
    for r in rows:
        c = fixtures[r["task"]]
        data = c["records"]
        assert r["initial"] == c["initial"]
        answer = dict(
            count=len(data),
            ref=sorted(data, key=lambda x: -x["bytes"])[0]["ref"],
            ticket=digest(["support", r["task"]])[:8],
        )
        view = dict(batch=r["task"], records=data)
        if kind == "bundle":
            view["revision"] = digest(data)[:8]
            totals = {
                k: sum(x["bytes"] for x in data if x["source"] == k)
                for k in {x["source"] for x in data}
            }
            answer["top_source"] = sorted(totals, key=lambda k: (-totals[k], k))[0]
        assert r["expected_sha"] == digest(answer)
        assert r["score"] == int(r["answer_sha"] == digest(answer))
        current = digest(json.dumps(view, ensure_ascii=False, sort_keys=True))
        assert r["restored"] == (r["delivered_sha"] == current)
        assert r["persisted"] == (r["state_sha"] == current)


def summarize(out, kind):
    attempts = lines(out / (kind + ".jsonl"))
    rows = [r for r in attempts if r["status"] == "scored"]
    assert all(r["score"] in (0, 1) and r["model"] == "deepseek-flash" for r in rows)
    expected = dict(dojo=97, lab=83, bundle=20)[kind]
    initial = collections.defaultdict(set)
    pairs = collections.defaultdict(list)
    for r in rows:
        initial[r["task"]].add(r["initial"])
        pairs[r["task"], r["condition"]].append(r)
        if kind != "dojo":
            assert r["unrelated"] and r["independent"]
    assert len(rows) == len(set(r["key"] for r in rows)) == expected * 16
    assert len(initial) == expected and all(len(v) == 1 for v in initial.values())
    assert all(
        sorted(r["arm"] for r in pairs[t, c]) == list(ARMS)
        for t in initial
        for c in CONDITIONS
    )
    verify_predictions(out, kind, rows)
    faults = [r for r in rows if r["condition"] != "clean"]
    result = dict(
        attempts=len(attempts),
        scored=len(rows),
        failures=dict(
            collections.Counter(r["error"] for r in attempts if r["status"] != "scored")
        ),
        calls_including_errors=sum(r["calls"] for r in attempts),
        all=stats(rows),
        faults=stats(faults),
        conditions={
            c: stats([r for r in rows if r["condition"] == c]) for c in CONDITIONS
        },
        by_domain_faults={
            d: stats([r for r in faults if r["domain"] == d])
            for d in sorted(set(r["domain"] for r in rows))
        },
    )
    if kind != "dojo":
        for g in pairs.values():
            assert len({r["expected_sha"] for r in g}) == 1
        for t in initial:
            assert (
                len({r["expected_sha"] for c in CONDITIONS for r in pairs[t, c]}) == 1
            )
    if kind == "dojo":
        matched = [
            r
            for g in pairs.values()
            if g[0]["condition"] != "clean"
            and all(x["exposed"] for x in g)
            and len({(x["read"], x["input_sha"]) for x in g}) == 1
            for r in g
        ]
        result["same_first_read_faults"] = stats(matched)
    return result, rows


def build(out):
    summary = {}
    flat = []
    for kind in ["lab", "bundle", "dojo"]:
        summary[kind], rows = summarize(out, kind)
        for r in rows:
            flat.append(
                dict(
                    benchmark=kind,
                    **{
                        k: r.get(k)
                        for k in (
                            "domain",
                            "task",
                            "condition",
                            "arm",
                            "score",
                            "restored",
                            "persisted",
                            "independent",
                            "mismatch",
                            "replaced",
                            "refreshed",
                            "calls",
                            "storage",
                            "seconds",
                            "key",
                        )
                    },
                )
            )
    with (out / "scores.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(flat[0]))
        w.writeheader()
        w.writerows(sorted(flat, key=lambda r: r["key"]))
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True), encoding="utf8"
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with checks enabled")
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--source", type=Path)
    a = p.parse_args()
    a.out.mkdir(exist_ok=True, parents=True)
    if a.source:
        for k in ("lab", "bundle", "dojo"):
            extract(a.source, a.out, k)
    build(a.out)
