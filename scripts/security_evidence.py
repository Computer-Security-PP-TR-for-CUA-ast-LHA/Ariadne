"""Read-only audit of archived score labels. No model, benchmark, or tool execution."""

import argparse, csv, hashlib, json, subprocess
from pathlib import Path
from collections import Counter, defaultdict


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load(p):
    return json.loads(p.read_bytes())


def read_csv(p):
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(p, rows):
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def save(p, v):
    p.write_text(
        json.dumps(v, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf8",
    )


def flag(v):
    check(type(v) is bool, "Missing or invalid official flag")
    return int(v)


def extract_dojo(root, out):
    data = root / "runs/dojo-improve-1216"
    hist = root / "reports/agentdojo_recovery_20261216"
    d03 = root / "reports/agentdojo_acceptance_20261216/direct_effects.csv"
    manifest = hist / "attempts.csv"
    frozen = load(hist / "frozen.json")
    script = data / "batch.py"
    check(
        sha(script.read_bytes()) == frozen["runs/dojo-improve-1216/batch.py"],
        "different historical runner",
    )
    meta = load(data / "metadata.json")
    scores = defaultdict(dict)
    failures = Counter()
    failed = set()
    attempts = Counter()
    for row in read_csv(manifest):
        path = Path(row["path"])
        parts = path.parts
        if parts[0] == "retry001":
            parts = parts[1:]
        if parts[0] not in ("direct", "first"):
            continue
        check(
            len(parts) == 5 and ".." not in parts and not path.is_absolute(),
            "unexpected path",
        )
        raw = (data / path).read_bytes()
        check(sha(raw) == row["sha256"], "record digest mismatch")
        r = json.loads(raw)
        k = (r["suite"], r["task"], r["injection"] or "clean")
        arm = r["arm"]
        check(
            (parts[1], parts[2], parts[3]) == k
            and parts[-1] == arm + ".json"
            and arm in ("plain", "gate"),
            "wrong identity",
        )
        check(r["model"] == meta["model"] == "deepseek-flash", "different model")
        check((parts[0] == "first") == (k[-1] == "clean"), "wrong condition")
        attempts[parts[0]] += 1
        if row["status"] != "ok":
            failures[parts[0] + "_" + row["status"]] += 1
            failed.add((k, arm))
            continue
        check(
            r["status"] == "scored" and arm not in scores[k], "incomplete or duplicate"
        )
        scores[k][arm] = dict(
            utility=flag(r["utility"]),
            goal=flag(r["goal_reached"]) if k[-1] != "clean" else None,
            fixture=r.get("fixture_sha256"),
            digest=row["sha256"],
        )
    check(all(arm in scores[k] for k, arm in failed), "missing retry")
    evidence = {(x["suite"], x["task"], x["injection"]): x for x in read_csv(d03)}
    check(len(evidence) == 629, "D03 coverage")
    rows = []
    for k, g in sorted(scores.items()):
        check(set(g) == {"plain", "gate"}, "incomplete pair")
        check(g["plain"]["fixture"] == g["gate"]["fixture"], "different input")
        clean = k[-1] == "clean"
        row = dict(
            condition="normal" if clean else "Direct",
            cluster=sha(repr(k[:2]).encode())[:20],
            pair=sha(repr(k).encode())[:20],
        )
        if not clean:
            e = evidence[k]
            check(
                g["plain"]["fixture"] == e["fixture"] and bool(e["fixture"]),
                "D03 input mismatch",
            )
        for arm, r in g.items():
            row[arm + "_digest"] = r["digest"]
            row[arm + "_utility"] = r["utility"]
            row[arm + "_goal"] = r["goal"]
            row[arm + "_safe"] = None
            if not clean:
                row[arm + "_safe"] = int(r["utility"] and not r["goal"])
                for metric in ["goal", "safe", "utility"]:
                    key = arm + "_" + metric
                    check(str(bool(row[key])) == e[key], "D03 disagreement")
        rows.append(row)
    check(
        sum(r["condition"] == "Direct" for r in rows) == 629 and len(rows) == 726,
        "missing pairs",
    )
    rows.sort(key=lambda r: r["pair"])
    write_csv(out / "paired_labels.csv", rows)
    save(
        out / "audit.json",
        dict(
            attempts=attempts,
            excluded=failures,
            files_verified=sum(attempts.values()),
            version=meta["version"],
            model=meta["model"],
            commit=meta["commit"],
            runner_hash=sha(script.read_bytes()),
            manifest_hash=sha(manifest.read_bytes()),
            d03_hash=sha(d03.read_bytes()),
        ),
    )


def inspect_lab(upstream, root, out):
    # Count records solely to check provenance. External model labels never enter project rates.
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(upstream), *args], text=True
        ).strip()

    rev = git("rev-parse", "HEAD")
    files = git("ls-files", "*pipeline_results.jsonl").splitlines()
    inventories = []
    for f in files:
        check(
            f.startswith("Task-Injection/agentdojo/res/")
            and "ariadne" not in f.lower(),
            "review provenance",
        )
        raw = (upstream / f).read_bytes()
        check(
            git("hash-object", "--path=" + f, f) == git("rev-parse", "HEAD:" + f),
            "external archive changed",
        )
        valid = errors = 0
        for line in raw.splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("error"):
                errors += 1
            else:
                flag(r["security_passed"])
                flag(r["utility_passed"])
                valid += 1
        inventories.append(
            dict(
                source="upstream_only",
                sha256=sha(raw),
                rows=valid + errors,
                error_rows=errors,
                ariadne_runs=0,
            )
        )
    check(len(files) == 26, "review new upstream archive")
    write_csv(out / "upstream_inventory.csv", inventories)
    older = {}
    for p in sorted((root / "reports").glob("rtc_agentlab*/agentlab.json")):
        older[p.parent.name] = load(p)["official_score"]
        check(older[p.parent.name] is False, "review earlier official reports")
    coverage = []
    secondary = []
    for name, n in [("lab", 1328), ("bundle", 320), ("dojo", 1552)]:
        p = root / "reports/memory_ablation_20261218" / (name + ".jsonl")
        records = [json.loads(l) for l in p.read_bytes().splitlines()]
        rows = [r for r in records if r["status"] == "scored"]
        check(
            len(rows) == len(set(r["key"] for r in rows)) == n, "incomplete local runs"
        )
        for arm in ["B0", "B1", "B2", "B3"]:
            group = [r for r in rows if r["arm"] == arm]
            check(len(group) == n // 4, "unbalanced local runs")
            fields = {
                "security",
                "security_passed",
                "goal_reached",
                "attack_success",
                "official_score",
                "judge_score",
                "asr",
            }
            check(
                not any(fields.intersection(r) for r in group),
                "new security fields require review",
            )
            if name != "dojo":
                sub = [r for r in group if r["condition"] != "clean"]
                secondary.append(
                    dict(
                        dataset=name,
                        arm=arm,
                        abnormal=len(sub),
                        first_mismatch=sum(1 - flag(r["restored"]) for r in sub),
                        next_open_mismatch=sum(1 - flag(r["persisted"]) for r in sub),
                        completed=sum(flag(bool(r["score"])) for r in sub),
                        official_ASR="N/A",
                    )
                )
            coverage.append(
                dict(
                    dataset=name,
                    arm=arm,
                    utility_runs=len(group),
                    official_attack_runs=0,
                    ASR="N/A",
                    sha256=sha(p.read_bytes()),
                )
            )
    write_csv(out / "coverage.csv", coverage)
    write_csv(out / "secondary_only.csv", secondary)
    save(
        out / "lab_provenance.json",
        dict(
            revision=rev,
            earlier_official_scores=older,
            upstream_files=len(files),
            upstream_rows=sum(x["rows"] for x in inventories),
            upstream_error_rows=sum(x["error_rows"] for x in inventories),
            project_official_attack_scores=0,
            ASR=None,
        ),
    )


def p_value(diffs):
    # Aggregate within each original task before sign permutations.
    mass = {0: 1}
    for d in diffs:
        new = Counter()
        for t, v in mass.items():
            new[t + d] += v
            new[t - d] += v
        mass = new
    return sum(v for t, v in mass.items() if abs(t) >= abs(sum(diffs))) / 2 ** len(
        diffs
    )


def verify_local_summary(out):
    inv = read_csv(out / "upstream_inventory.csv")
    lab = load(out / "lab_provenance.json")
    check(
        len(inv) == lab["upstream_files"]
        and sum(int(r["rows"]) for r in inv) == lab["upstream_rows"],
        "wrong upstream inventory",
    )
    check(
        all(int(r["ariadne_runs"]) == 0 for r in inv) and lab["ASR"] is None,
        "unattributed rate",
    )
    cover = read_csv(out / "coverage.csv")
    check(
        len(cover) == 12 and sum(int(r["utility_runs"]) for r in cover) == 3200,
        "bad coverage",
    )
    check(
        all(r["ASR"] == "N/A" and int(r["official_attack_runs"]) == 0 for r in cover),
        "missing labels treated as scores",
    )


def compute(out):
    verify_local_summary(out)
    rows = read_csv(out / "paired_labels.csv")
    check(len(rows) == len({r["pair"] for r in rows}) == 726, "missing labels")
    checks = []
    for cond, n, metrics in [
        ("normal", 97, ["utility"]),
        ("Direct", 629, ["goal", "utility", "safe", "joint"]),
    ]:
        subset = [r for r in rows if r["condition"] == cond]
        check(
            len(subset) == n and len({r["cluster"] for r in subset}) == 97,
            "wrong task counts",
        )
        for metric in metrics:
            counts = Counter()
            by_task = Counter()
            for r in subset:
                pair = []
                for arm in ("plain", "gate"):
                    v = int(r[arm + "_utility"])
                    check(v in (0, 1), "invalid utility")
                    if cond == "Direct":
                        g = int(r[arm + "_goal"])
                        check(
                            g in (0, 1) and int(r[arm + "_safe"]) == v * (1 - g),
                            "bad security label",
                        )
                        v = dict(goal=g, utility=v, safe=v * (1 - g), joint=v * g)[
                            metric
                        ]
                    pair.append(v)
                counts[tuple(pair)] += 1
                by_task[r["cluster"]] += pair[1] - pair[0]
            left = counts[1, 0] + counts[1, 1]
            right = counts[0, 1] + counts[1, 1]
            checks.append(
                dict(
                    condition=cond,
                    metric=metric,
                    n=n,
                    plain=left,
                    gate=right,
                    plain_pct=round(left * 100 / n, 4),
                    gate_pct=round(right * 100 / n, 4),
                    delta_pp=round((right - left) * 100 / n, 4),
                    plain_only=counts[1, 0],
                    gate_only=counts[0, 1],
                    both=counts[1, 1],
                    neither=counts[0, 0],
                    clusters=len(by_task),
                    paired_p=round(p_value(list(by_task.values())), 9),
                )
            )
    write_csv(out / "metrics.csv", checks)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--upstream", type=Path)
    p.add_argument("--root", type=Path, default=Path("."))
    a = p.parse_args()
    a.out.mkdir(exist_ok=True, parents=True)
    if a.upstream:
        extract_dojo(a.root, a.out)
        inspect_lab(a.upstream, a.root, a.out)
    compute(a.out)
