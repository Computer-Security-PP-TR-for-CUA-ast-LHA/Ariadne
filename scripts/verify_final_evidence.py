"""Recalculate the defense report from committed evidence, never live services."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from zipfile import ZipFile

import audit_rtc_browser
import audit_rtc_matrix
import audit_rtc_replay
import defense_figures
import paired_report
import security_evidence


ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"


def check(valid, message):
    if not valid:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_list(folder, manifest):
    entries = manifest.read_text(encoding="utf-8").splitlines()
    for entry in entries:
        wanted, name = entry.split(maxsplit=1)
        check(digest(folder / name) == wanted, name)
    return len(entries)


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def same_table(a, b):
    check(read_csv(a) == read_csv(b), f"{a.name} differs from the published CSV")


def review(temp, upstream):
    m = REPORTS / "memory_ablation_20261218"
    s = REPORTS / "security_evidence_20261218"
    r = REPORTS / "rtc_agentlab_20261217"
    b = REPORTS / "rtc_browser_20261217"
    replay = REPORTS / "rtc864_20261217"
    hashes = verify_list(r, r / "SHA256SUMS")
    check(hashes == 102, "R01-R05 file count")
    for folder in (m, s):
        for p in folder.iterdir():
            if p.suffix in (".json", ".jsonl", ".csv"):
                shutil.copyfile(p, temp / p.name)
    paired_report.build(temp)
    check(
        paired_report.load(m / "summary.json")
        == paired_report.load(temp / "summary.json"),
        "ablation aggregates",
    )
    same_table(m / "scores.csv", temp / "scores.csv")
    security_evidence.compute(temp)
    same_table(s / "metrics.csv", temp / "metrics.csv")
    print("Ablation: 3200 scored rows. AgentDojo: 97 normal and 629 Direct pairs.")
    check(
        audit_rtc_matrix.audit(sorted((r / "rtc").iterdir()))
        == paired_report.load(r / "matrix.json"),
        "OwnCloud matrix",
    )
    with ZipFile(b / "evidence.zip") as archive:
        for name in archive.namelist():
            if name.startswith("verified/"):
                archive.extract(name, temp)
    rows = audit_rtc_browser.audit(temp / "verified")
    with (temp / "trials.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    same_table(b / "trials.csv", temp / "trials.csv")
    cases = read_csv(replay / "cases.csv")
    summary = paired_report.load(replay / "summary.json")
    check(len(cases) == len({r["case"] for r in cases}) == 864, "replay coverage")
    check(
        all(r["adversary_score"] == "" and r["native_gui"] == "False" for r in cases),
        "unexpected GUI or ASR field",
    )
    trials = [dict(plain=int(r["plain"]), protected=int(r["protected"])) for r in cases]
    check(all(v in (0, 1) for t in trials for v in t.values()), "non-binary utility")
    check(audit_rtc_replay.aggregate(trials) == summary["overall"], "replay totals")
    with ZipFile(replay / "evidence.zip") as archive:
        for name, wanted in summary["files_sha256"].items():
            data = archive.read("records/" + name)
            check(hashlib.sha256(data).hexdigest() == wanted, name)
            (temp / name).write_bytes(data)
    print(
        "RTC: 102 file digests, 4 OwnCloud arms, 12 browser trials and 864 restricted pairs."
    )
    if upstream:
        audit_rtc_replay.audit(upstream, temp, temp / "replay")
        same_table(replay / "cases.csv", temp / "replay/cases.csv")
        check(
            paired_report.load(temp / "replay/summary.json") == summary,
            "replay metadata",
        )
    defense_figures.generate(temp / "figures.csv")
    same_table(REPORTS / "final_20261218/figures.csv", temp / "figures.csv")
    for archive in [
        *REPORTS.glob("Ariadne-*.zip"),
        b / "evidence.zip",
        replay / "evidence.zip",
    ]:
        with ZipFile(archive) as z:
            check(z.testzip() is None, archive.name)
    print("Offline evidence checks passed.")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run Python without -O for validation")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rtc-checkout",
        type=Path,
        help="Optional pinned upstream tree for a full replay receipt audit",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        review(Path(tmp), args.rtc_checkout)
