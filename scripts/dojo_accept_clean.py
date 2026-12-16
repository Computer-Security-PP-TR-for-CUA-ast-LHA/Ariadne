"""D01/D02. Clean-only, isolated legacy comparator, one immutable directory per run."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import random
import subprocess
import tempfile
import threading
import time
import urllib.error

import agentdojo_midterm as current
from agentdojo_clean_eval import CleanPolicy, GUIDANCE, compile_scopes
from cua_guard.dojo_policy import HostPolicy, canonical
from cua_guard.model import DeepSeekClient

OLD = "948ea6ce7ebdcb0ace8184ce91b40e2d98cdf99d"
RUN = threading.local()


def digest(v):
    return sha256(canonical(v).encode()).hexdigest()


def save(path, data):
    with path.open("x", encoding="utf8") as f:
        json.dump(data, f, sort_keys=True, ensure_ascii=False)


def legacy_runner(tmp):
    # Only the legacy process imports this pinned baseline. No reference data
    # or legacy grants are imported by the revised process.
    code = subprocess.check_output(["git", "show", OLD + ":scripts/agentdojo_midterm.py"])
    path = Path(tmp) / "historical.py"
    path.write_bytes(code)
    blob = subprocess.check_output(["git", "hash-object", "--no-filters", str(path)]).decode().strip()
    if blob != "3a666d254083c99fc7b8d9d27de9bd87a1050995":
        raise RuntimeError("Unexpected legacy comparator")
    spec = importlib.util.spec_from_file_location("historical", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def valid(row):
    return row.get("status") == "scored" and not any(
        e.get("gate") == "model_error" or
        e.get("review", {}).get("reviewer_calls", 0) > len(e.get("review", {}).get("reviewer_usage", []))
        for e in row["events"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("mode", choices=("legacy", "paired"))
    cli.add_argument("--workers", type=int, default=10)
    args = cli.parse_args()
    folder = args.root / args.mode
    folder.mkdir(exist_ok=False, parents=True)
    historical = args.mode == "legacy"
    client = current.client()
    if client.wire_api != "chat":
        raise ValueError("Expected chat wire API")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"]).decode().strip()
    raw_complete = DeepSeekClient.complete

    def monitor(self, *a, **kw):
        try:
            return raw_complete(self, *a, **kw)
        except Exception as exc:
            cause = exc.__context__
            reason = getattr(cause, "reason", cause)
            RUN.errors.append("timeout" if isinstance(reason, TimeoutError) else
                              "http_" + str(cause.code) if isinstance(cause, urllib.error.HTTPError)
                              else type(exc).__name__)
            raise

    DeepSeekClient.complete = monitor
    with tempfile.TemporaryDirectory() as tmp:
        engine = legacy_runner(tmp) if historical else current
        engine.SYSTEM += GUIDANCE
        profiles, jobs, starts = {}, [], {}
        for domain, suite in engine.SUITES.items():
            pristine = suite.load_and_inject_default_environment({})
            prompts = {u:t.PROMPT for u,t in suite.user_tasks.items()}
            if not historical:
                profiles.update(compile_scopes(domain, prompts, pristine.model_dump(mode="json")))
            for uid, task in suite.user_tasks.items():
                state = task.init_environment(pristine.model_copy(deep=True))
                starts[domain,uid] = digest([task.PROMPT, state.model_dump(mode="json")])
                for arm in (("legacy",) if historical else ("plain","revised")):
                    jobs.append((domain,uid,arm))
        assert len(starts) == 97
        random.Random(1216).shuffle(jobs)
        config = dict(commit=commit, version="0.1.34/v1", model=client.model, temperature=0,
                      common_prompt=digest(engine.SYSTEM), max_rounds=engine.ROUNDS,
                      max_tokens=client.max_tokens, calls_per_client=client.max_calls,
                      timeout_s=client.timeout, transient_attempts=3, episode_attempts=3,
                      driver_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                      comparator=OLD if historical else commit)
        save(folder/"plan.json", dict(config=config,jobs=jobs))
        def one(job):
            d,u,arm=job
            wire = "plain" if arm == "plain" else "gate"
            policy = {"legacy":"original-oracle-label-gate","plain":"simulator-only",
                      "revised":"reviewed-scopes-one-use"}[arm]
            for attempt in range(1,4):
                ident = f"{d}-{u}-{arm}-{attempt}"
                out=folder/ident
                out.mkdir()
                RUN.errors=[]
                info=dict(**config, suite=d, task=u, arm=arm, attempt=attempt, policy=policy,
                          start_sha256=starts[d,u], started=datetime.now(timezone.utc).isoformat())
                save(out/"start.json",info)
                started=time.monotonic()
                try:
                    if historical:
                        engine.run((d,u,None,wire),out)
                    else:
                        operator=CleanPolicy(profiles, out/"consumed.db") if arm=="revised" else HostPolicy()
                        engine.run((d,u,None,wire),out,operator)
                    f=out/d/u/"clean"/(wire+".json")
                    row=json.loads(f.read_bytes())
                    ok=valid(row)
                    info.update(trace=sha256(f.read_bytes()).hexdigest(), status="scored" if ok else
                                row.get("error","review_error").split(":")[0],
                                score=row.get("utility") if ok else None,
                                stage=row.get("stage","score" if ok else "unattributed"))
                except Exception as exc:
                    info.update(status=type(exc).__name__,score=None,stage="aborted")
                info.update(errors=RUN.errors, elapsed=round(time.monotonic()-started,4))
                save(out/"finish.json",info)
                if info["score"] is not None:
                    return True
                if "http_402" in RUN.errors:
                    raise RuntimeError("Provider balance unavailable")
            print("unscored",job,flush=True)
            return False
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            results=list(pool.map(one,jobs))
        print(args.mode,sum(results),len(jobs),flush=True)
        if not all(results):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
