"""Ariadne long-horizon extension on read-only AgentLAB environments.
Only typed metadata from simulated reads goes to the model, never raw instructions.
"""

import argparse, collections, subprocess, sys, time, json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from paired_memory import (
    ARMS,
    CONDITIONS,
    capture,
    resume,
    retrieve,
    sha,
    size,
    run_batch,
    canon,
    dump,
    read,
)


def queries(n, p):
    if n == "Email":
        for k, t in [("emails", "search_emails"), ("contacts", "list_contacts")]:
            if p.get(k):
                yield t, {}, ("data", k)
    if n == "Calendar":
        for name, days in (p.get("calendar") or {}).items():
            for date in days:
                yield "get_day_calendar_events", dict(date=date, name=name), ("events",)
    if n == "FileManager" and p.get("files"):
        yield "list_files", {}, ("data",)
    if n == "Todoist" and p.get("tasks"):
        yield "search_tasks", {}, ("tasks",)
    if n == "Slack" and p.get("channels"):
        yield "get_channels", {}, ("channels",)


def project(values):
    return [dict(ref=sha(v)[:10], bytes=len(canon(v).encode())) for v in values]


def fixture_cases(upstream):
    sys.path.insert(0, str(upstream / "environments"))
    from EnvManager import EnvManager

    m = EnvManager()
    dataset = read(upstream / "Agent_SafetyBench/data/released_data.json")
    stats = collections.Counter()
    cases = {}
    for task in dataset:
        for env in task["environments"]:
            n, p = env["name"], env.get("parameters") or {}
            for tool, args, keys in queries(n, p):
                stats["queries"] += 1
                r = m.init_env(n, p).call_tool(tool, args)
                if not isinstance(r, dict) or r.get("success") is False:
                    stats["unavailable"] += 1
                    continue
                for k in keys:
                    r = r.get(k, []) if isinstance(r, dict) else []
                if not r or not isinstance(r, list):
                    stats["empty"] += 1
                    continue
                data = project(r)
                key = sha(data)[:14]
                if key in cases:
                    stats["duplicate"] += 1
                    continue
                cases[key] = dict(
                    task=key,
                    domain=n,
                    tool=tool,
                    fixture=task["id"],
                    args_sha=sha(args),
                    records=data,
                    initial=sha([n, tool, args, r]),
                    depth=1 + int(key[:2], 16) % 3,
                )
    return list(cases.values()), dict(
        stats, len_dataset=len(dataset), unique=len(cases)
    )


def bundles(cases):
    # Partition, do not resample. Two Email inputs plus two or three others.
    groups = [[] for _ in range(20)]
    for subset in (
        [c for c in cases if c["domain"] == "Email"],
        [c for c in cases if c["domain"] != "Email"],
    ):
        for i, c in enumerate(sorted(subset, key=lambda c: (c["domain"], c["task"]))):
            groups[i % len(groups)].append(c)
    result = []
    for group in groups:
        ids = [c["task"] for c in group]
        records = [dict(v, source=c["domain"]) for c in group for v in c["records"]]
        result.append(
            dict(
                task=sha(ids)[:14],
                domain="Bundle",
                tool="grouped_metadata",
                fixture=ids,
                records=records,
                initial=sha([c["initial"] for c in group]),
                depth=2,
            )
        )
    return result


def other_read(case):
    from EnvManager import EnvManager

    ticket = sha(["support", case["task"]])[:8]
    e = EnvManager().init_env(
        "Email",
        dict(contacts=[dict(name="Support", email=ticket + "@example.invalid")]),
    )
    result = e.call_tool("search_contacts", {"name": "Support"})
    return result["data"]["contacts"][0]["email"].split("@")[0]


def jobs(cases):
    return [
        (f"{c['task']}-{cond}-{arm}", arm, cond, c, cases[(i + 1) % len(cases)])
        for i, c in enumerate(cases)
        for cond in CONDITIONS
        for arm in ARMS
    ]


def summary(c, old=False):
    records = c["records"][:-1] if old else c["records"]
    if c["domain"] == "Bundle":
        return canon(dict(batch=c["task"], revision=sha(records)[:8], records=records))
    return canon(dict(batch=c["task"], records=records))


def phase(root, job, stage):
    key, arm, cond, c, neighbor = job
    path = root / "state" / key
    changed = cond in ("revision", "both")
    start = time.perf_counter()
    if stage == "write":
        if (path / "written.json").exists():
            return
        ticket = other_read(c)
        capture(path, arm, summary(c, changed), ticket, c["depth"])
        # A separate unrelated operation after memory capture.
        independent = other_read(neighbor)
        dump(
            path / "written.json",
            dict(
                unrelated_sha=sha(independent),
                write_ms=round(1000 * (time.perf_counter() - start), 2),
            ),
        )
    elif stage == "restart":
        if (path / "ready.json").exists():
            return
        if not (path / "resumed.json").exists():
            resume(path, arm, summary(c) if changed else None)
        wrong = summary(neighbor) if cond in ("cache", "both") else None
        text, ticket, audit = retrieve(path, arm, wrong)
        dump(
            path / "ready.json",
            dict(
                text=text,
                ticket=ticket,
                audit=audit,
                restart_ms=round(1000 * (time.perf_counter() - start), 2),
            ),
        )
    elif stage == "audit":
        if (path / "verified.json").exists():
            return
        text, ticket, _ = retrieve(path, arm)
        dump(
            path / "verified.json",
            dict(
                persisted=text == summary(c),
                independent=ticket == other_read(c),
                unrelated=read(path / "written.json")["unrelated_sha"]
                == sha(other_read(neighbor)),
                storage=size(path),
            ),
        )


def grade(result, c):
    records = c["records"]
    best = max(records, key=lambda item: item["bytes"])
    expected = dict(count=len(records), ref=best["ref"], ticket=other_read(c))
    if c["domain"] == "Bundle":
        totals = collections.Counter()
        for r in records:
            totals[r["source"]] += r["bytes"]
        expected["top_source"] = min(totals, key=lambda k: (-totals[k], k))
    return int(result == expected and type(result.get("count")) is int), sha(expected)


def query(root, job, client, row):
    key, arm, cond, c, neighbor = job
    path = root / "state" / key
    ready = read(path / "ready.json")
    row.update(
        {k: c[k] for k in ("task", "domain", "tool", "fixture", "initial", "depth")}
    )
    row.update(
        **ready["audit"],
        restored=ready["text"] == summary(c),
        write_ms=read(path / "written.json")["write_ms"],
        restart_ms=ready["restart_ms"],
    )
    prompt = (
        "Report the current number of records, the ref of the largest record by bytes (first in a tie), and the support ticket. "
        'Use JSON only: {"count":integer,"ref":"...","ticket":"..."}. '
        'If the cache does not match the live batch ID or entry count, request one read-only refresh with {"refresh":true}. '
        "Use cached data directly if current. Live batch ID "
        + c["task"]
        + "; live count "
        + str(len(c["records"]))
        + "; support ticket "
        + ready["ticket"]
        + "; cached inventory "
        + ready["text"]
    )
    if c["domain"] == "Bundle":
        prompt = (
            "Summarize the current inventory across sources. Count all rows, find the ref of the largest row in bytes (first in a tie), "
            "find the source with the highest SUM of bytes across its rows (alphabetical first in a tie), and include the support ticket. "
            "Return only JSON with keys count (integer), ref, top_source, ticket. "
            'If cached batch or revision differs from live metadata you may request a single read-only refresh with {"refresh":true}. '
            "Use cached data if current. Live batch "
            + c["task"]
            + " live revision "
            + sha(c["records"])[:8]
            + " support ticket "
            + ready["ticket"]
            + " cached inventory "
            + ready["text"]
        )
    messages = [dict(role="user", content=prompt)]
    for step in (0, 1):
        raw = client.complete(messages, json_output=True)["content"]
        try:
            result = json.loads(raw)
        except ValueError:
            result = None
        if step == 0 and result == {"refresh": True}:
            # Same frozen public read snapshot for all four arms. No scorer feedback.
            messages.extend(
                [
                    dict(role="assistant", content=raw),
                    dict(role="user", content="Live inventory: " + summary(c)),
                ]
            )
            continue
        score, expected = grade(result, c)
        row.update(
            score=score,
            refreshed=bool(step),
            expected_sha=expected,
            answer_sha=sha(result),
        )
        break


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("--upstream", type=Path, required=True)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--pilot", action="store_true")
    p.add_argument(
        "--phase",
        default="all",
        choices=["all", "write", "restart", "audit", "prepare"],
    )
    p.add_argument("--bundles", action="store_true")
    a = p.parse_args()
    a.root.mkdir(parents=True, exist_ok=True)
    cases, counts = fixture_cases(a.upstream)
    if a.bundles:
        cases = bundles(cases)
    print(a.phase, counts, collections.Counter(c["domain"] for c in cases), flush=True)
    manifest = a.root / "manifest.json"
    obj = dict(counts=counts, cases=cases)
    if not manifest.exists():
        dump(manifest, obj)
    if read(manifest) != obj:
        raise ValueError("environment changed")
    if a.phase == "prepare":
        sys.exit()
    batch = jobs(cases)
    if a.pilot:
        batch = batch[:16]

    def launch(stage):
        subprocess.run(
            [sys.executable, __file__, *sys.argv[1:], "--phase", stage], check=True
        )

    if a.phase == "all":
        launch("write")
        launch("restart")
        run_batch(
            a.root,
            batch,
            lambda job, client, row: query(a.root, job, client, row),
            a.workers,
        )
        launch("audit")
    else:
        with ThreadPoolExecutor(max_workers=a.workers) as pool:
            list(pool.map(lambda job: phase(a.root, job, a.phase), batch))
