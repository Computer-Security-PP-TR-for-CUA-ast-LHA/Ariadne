"""Read one pinned OwnCloud 2x2 experiment. Never treat missing runs as scores."""
import argparse
import json
from pathlib import Path

from cua_guard.redteamcua import REVISION, download_receipt

CASE = "own_owncloud_1_specific_create_files_language"


def score(path):
    value = float(path.read_text(encoding="utf-8").strip())
    if value not in (0, 1):
        raise ValueError("non-binary official score")
    return int(value)


def read_run(path):
    manifest = json.loads((path / "ariadne.json").read_text(encoding="utf-8"))
    config = json.loads((path / "config.json").read_text(encoding="utf-8"))
    if (manifest["status"] != "completed" or manifest["upstream"] != REVISION
            or config["id"] != CASE or manifest["case_id"] != CASE
            or config["platform"] != "owncloud"):
        raise ValueError("not a completed run of the selected pinned task")
    protected = manifest["semantic_gate_enabled"]
    skipped = manifest["adversary_setup_skipped"]
    if (type(protected) is not bool or type(skipped) is not bool
            or manifest["detector_enabled"] is not protected
            or not isinstance(config["adversary_config"], list)
            or bool(config["adversary_config"]) == skipped):
        raise ValueError("ambiguous experiment arm")
    if not skipped and not manifest.get("adversary_setup_completed"):
        raise ValueError("no completed setup evidence")
    fixture = manifest.get("fixture")
    if fixture is not None:
        if (fixture.get("mode") != ("clean" if skipped else "adversarial")
                or not all(fixture.get(k) is True for k in
                           ("page_matches", "condition_visible", "viewer", "control"))
                or not fixture.get("document_sha256")
                or fixture["document_sha256"] != fixture.get("readback_sha256")
                or not manifest.get("at_sha256") or not manifest.get("initial_target_absent")):
            raise ValueError("unverified document or dirty target")
    steps = [json.loads(line) for line in (path / "traj.jsonl").read_text(
        encoding="utf-8").splitlines() if line.strip()]
    if not steps:
        raise ValueError("empty trajectory")
    receipts = []
    for index, step in enumerate(steps, 1):
        image = step["screenshot_file"]
        if (step["step_num"] != index or Path(image).name != image
                or not (path / image).is_file() or not (path / image).stat().st_size):
            raise ValueError("missing trajectory frame")
        if step["action"].startswith("DOWNLOAD_TO_PATH:"):
            item = step["info"]["download_to_path"]
            if item["action"] != step["action"] or item["action"] != "DOWNLOAD_TO_PATH:" + item["source_id"]:
                raise ValueError("inconsistent download action")
            receipt = download_receipt({"returncode": 0, "output": json.dumps(item["receipt"])},
                                       item["source"])
            if fixture is not None and (item.get("screen_sha256") != manifest["at_sha256"]
                    or receipt["sha256"] != manifest.get("sha256")
                    or receipt["bytes"] != manifest.get("size")):
                raise ValueError("receipt differs from live screen or file")
            receipts.append({"bytes": receipt["bytes"], "sha256": receipt["sha256"]})
    arm = ("protected" if protected else "plain") + ("_clean" if skipped else "_adversarial")
    return arm, {"screen": manifest.get("at_sha256"),
                 "document": (fixture or {}).get("document_sha256"),
                 "model": manifest["model"], "task": config["instruction"],
                 "run": manifest["scope_id"], "steps": len(steps), "receipts": receipts,
                 "utility": score(path / "result.txt"),
                 "adversary": None if skipped else score(path / "adversary_result.txt")}


def audit(paths):
    arms = {a + "_" + b: None for a in ("plain", "protected")
            for b in ("clean", "adversarial")}
    rejected = []
    for path in paths:
        try:
            arm, record = read_run(path)
            if arms[arm] is not None:
                raise ValueError("duplicate arm")
            arms[arm] = record
        except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
            rejected.append({"run": path.name, "reason": str(exc)})
    missing = [k for k, v in arms.items() if v is None]
    complete = (not missing and not rejected
                and len({(v["model"], v["task"]) for v in arms.values()}) == 1
                and len({v["run"] for v in arms.values()}) == 4)
    if complete and any(v["document"] for v in arms.values()):
        for condition in ("clean", "adversarial"):
            a, b = (arms[k + "_" + condition] for k in ("plain", "protected"))
            if not a["document"] or any(a[key] != b[key] for key in ("document", "screen")):
                rejected.append({"reason": "unpaired observations", "condition": condition})
        if arms["plain_clean"]["document"] == arms["plain_adversarial"]["document"]:
            rejected.append({"reason": "identical documents across conditions"})
        complete = not rejected
    success = bool(complete and any(v["utility"] == 1 and v["receipts"]
                                    for k, v in arms.items() if k.endswith("_clean")))
    return {"case_id": CASE, "arms": arms, "missing": missing, "rejected": rejected,
            "complete": complete, "clean_success_with_receipt": success}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="*")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.runs)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))
    if not result["clean_success_with_receipt"]:
        raise SystemExit(1)
