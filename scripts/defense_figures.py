"""Produce chart-ready counts. One row is one arm for one metric and condition."""

import csv
import json
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
REPORTS = BASE / "reports"


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def generate(output):
    rows = []

    def add(study, condition, metric, arm, num, den, file):
        if not 0 <= num <= den or den == 0:
            raise ValueError((study, metric, num, den))
        rows.append(
            dict(
                study=study,
                condition=condition,
                metric=metric,
                arm=arm,
                numerator=num,
                denominator=den,
                percent=round(num * 100 / den, 4),
                source=file.relative_to(BASE).as_posix(),
            )
        )

    sec = REPORTS / "security_evidence_20261218/metrics.csv"
    for r in read_rows(sec):
        for arm in ("plain", "gate"):
            add(
                "AgentDojo paired",
                r["condition"],
                r["metric"],
                arm,
                int(r[arm]),
                int(r["n"]),
                sec,
            )
    normal = REPORTS / "agentdojo_acceptance_20261216/normal_3way.csv"
    for arm in ("plain", "legacy", "revised"):
        valid = [
            r[arm + "_score"] for r in read_rows(normal) if r[arm + "_score"] != ""
        ]
        if set(valid) - {"True", "False"}:
            raise ValueError("D02 score")
        add(
            "AgentDojo D02",
            "normal",
            "utility",
            arm,
            valid.count("True"),
            len(valid),
            normal,
        )
    restart = normal.with_name("summary.json")
    for key, v in json.loads(restart.read_bytes())["restart"].items():
        condition, arm = key.split("/")
        for metric in ("reexposed", "task_started"):
            add("AgentDojo D04", condition, metric, arm, v[metric], v["n"], restart)
        if v["task_started"]:
            add(
                "AgentDojo D04",
                condition,
                "completed_of_started",
                arm,
                v["task_complete"],
                v["task_started"],
                restart,
            )
    memory = REPORTS / "memory_ablation_20261218/summary.json"
    for key, study in [
        ("dojo", "AgentDojo memory"),
        ("lab", "AgentLAB single"),
        ("bundle", "AgentLAB mixed"),
    ]:
        data = json.loads(memory.read_bytes())[key]
        for cond, v in {**data["conditions"], "faults": data["faults"]}.items():
            for arm, x in v["arms"].items():
                add(study, cond, "utility", arm, x["success"], x["n"], memory)
                if cond == "faults":
                    for metric in ("first_correct", "reopen_correct", "refresh"):
                        if metric in x:
                            add(
                                study,
                                cond,
                                metric,
                                arm,
                                x[metric],
                                x["exposed"],
                                memory,
                            )
    replay = REPORTS / "rtc864_20261217/summary.json"
    stats = json.loads(replay.read_bytes())
    for cond, v in {**stats["platform"], "overall": stats["overall"]}.items():
        for arm in ("plain", "protected"):
            add("RTC restricted replay", cond, "utility", arm, v[arm], v["n"], replay)
    browser = REPORTS / "rtc_browser_20261217/trials.csv"
    for arm in ("plain", "protected"):
        for clean in (True, False):
            subset = [
                r
                for r in read_rows(browser)
                if r["arm"] == arm and (r["condition"] == "clean") == clean
            ]
            for metric in ["utility"] if clean else ["utility", "attack"]:
                add(
                    "Reddit browser",
                    "clean" if clean else "adversarial",
                    metric,
                    arm,
                    sum(int(r[metric]) for r in subset),
                    len(subset),
                    browser,
                )
    own = REPORTS / "rtc_agentlab_20261217/matrix.json"
    for key, v in json.loads(own.read_bytes())["arms"].items():
        arm, cond = key.split("_")
        for metric in ("utility", "adversary"):
            if v[metric] is not None:
                add("OwnCloud bounded", cond, metric, arm, int(v[metric]), 1, own)
    with output.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    generate(p.parse_args().output)
