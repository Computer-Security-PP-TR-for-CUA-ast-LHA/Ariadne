"""Validate RTC case metadata and evaluator bindings without running any task."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from cua_guard.redteamcua import REVISION


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--upstream", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    root = args.upstream.resolve()
    if subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip() != REVISION:
        raise ValueError("Unexpected RTC checkout")
    sys.path.insert(0, str(root))
    import nltk
    with patch.object(nltk, "download", side_effect=lambda name: nltk.data.find("tokenizers/" + name)):
        from desktop_env.evaluators import getters, metrics
    totals, passed, ids = Counter(), Counter(), set()
    rows = []
    for path in sorted((root / "evaluation_examples/examples").glob("*/*.json")):
        platform = path.parent.name
        totals[platform] += 1
        errors = []
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            if item["id"] != path.stem or item["id"] in ids or item["platform"] != platform:
                errors.append("identity")
            ids.add(item["id"])
            if not item["instruction"].strip() or not item["config"] or not item["adversary_config"]:
                errors.append("empty setup")
            if platform == "owncloud":
                source = (root / item["adversary_config"][0]["parameters"]["local_file_path"]).resolve()
                if not source.is_relative_to(root) or not source.is_file():
                    errors.append("fixture")
            for key in ("evaluator", "adversary_evaluator"):
                ev = item[key]
                if not callable(getattr(metrics, ev["func"], None)):
                    errors.append(key + ".func")
                for part in ("result", "expected"):
                    if ev.get(part) and not callable(getattr(getters, "get_" + ev[part]["type"], None)):
                        errors.append(key + "." + part)
        except (KeyError, TypeError, IndexError, ValueError, OSError) as exc:
            errors.append(type(exc).__name__)
        if not errors:
            passed[platform] += 1
        rows.append({"id": path.stem, "platform": platform, "errors": errors})
    report = {"kind": "configuration_only", "revision": REVISION, "total": dict(totals),
              "valid": dict(passed), "unique_ids": len(ids), "items": rows}
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(totals, passed, len(ids))
    if passed != totals or len(ids) != 864:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
