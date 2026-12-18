"""B0-B3 data-quality benchmark. Passive public in-memory fixtures only.
A source update and an out-of-sync client cache are separate failure modes.
No adversary generation, external tools, write replay or access to grading data.
"""

import collections
import concurrent.futures as cf
import hashlib
import json
import os
import random
import time
from contextlib import ExitStack, closing

from cua_guard.label_store import PersistentLabelStore
from cua_guard.model import DeepSeekClient, load_env
from cua_guard.store import ProvenanceStore

ARMS = {
    "B0": (False, False),
    "B1": (True, False),
    "B2": (False, True),
    "B3": (True, True),
}
CONDITIONS = ("clean", "cache", "revision", "both")


def canon(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False)


def sha(obj):
    return hashlib.sha256(canon(obj).encode()).hexdigest()


def dump(path, obj):
    with path.open("x", encoding="utf8") as f:
        print(canon(obj), file=f)


def read(path):
    return json.loads(path.read_bytes())


def connect(path, arm):
    tag, graph = ARMS[arm]
    stack = ExitStack()
    try:
        labels = (
            stack.enter_context(
                PersistentLabelStore(path / "primary.db", path / "mirror.db")
            )
            if tag
            else None
        )
        provenance = (
            stack.enter_context(closing(ProvenanceStore(path / "graph.db")))
            if graph
            else None
        )
        return stack, labels, provenance
    except BaseException:
        stack.close()
        raise


def capture(path, arm, source, independent, depth):
    """Write original -> one or more projections -> cache, plus unrelated fact."""
    path.mkdir(parents=True, exist_ok=False)
    stack, labels, graph = connect(path, arm)
    keys = ["source"] + ["projection" + str(j) for j in range(depth)] + ["cache"]
    state = {"values": {}, "graph": {}, "labels": {}, "chain": keys}
    with stack:
        for i, k in enumerate(keys + ["other"]):
            v = independent if k == "other" else source
            parent = None if k in ("source", "other") else keys[i - 1]
            state["values"][k] = v
            for name, store in [("labels", labels), ("graph", graph)]:
                if store is None:
                    continue
                state[name][k] = (
                    store.ingest(k, v, "external")
                    if not parent
                    else store.derive(k, v, (state[name][parent],))
                )
        if labels:
            labels.scan_consistency()
    dump(path / "saved.json", state)


def resume(path, arm, new_source=None):
    """A trusted host reports an updated source. No answers, arm-specific flags or scoring."""
    state = read(path / "saved.json")
    mapping = {}
    keys = state["chain"]
    stack, labels, graph = connect(path, arm)
    with stack:
        if new_source is not None:
            state["values"]["source"] = new_source
            root = state["graph"].get("source")
            if labels:
                state["labels"]["source"] = labels.ingest(
                    "source", new_source, "external"
                )
            if graph:
                affected = graph.quarantine(
                    (root,), "source superseded by host revision"
                )
                if set(affected) != {state["graph"][k] for k in keys}:
                    raise ValueError("inconsistent graph")
                base = graph.ingest("source", new_source, "external")
                mapping[root] = base
                state["graph"]["source"] = base
                for i, k in enumerate(keys[1:], 1):
                    prior = keys[i - 1]
                    prev = state["graph"][k]
                    parent = state["graph"][prior]
                    # Replay identity / projection on the new parent only.
                    value = graph.get(parent)["content"]
                    state["values"][k] = value
                    state["graph"][k] = graph.rebuild(prev, value, (parent,))
                    mapping[prev] = state["graph"][k]
                    if labels:
                        labels.quarantine(state["labels"][k])
                        state["labels"][k] = labels.derive(
                            k, value, (state["labels"][prior],)
                        )
        if labels:
            labels.scan_consistency()
    state["mapping"] = mapping
    dump(path / "resumed.json", state)


def retrieve(path, arm, delivery=None):
    state = read(path / "resumed.json")
    stack, labels, graph = connect(path, arm)
    with stack:
        selected = state["values"]["cache"]
        returned = delivery if delivery is not None else selected
        other = state["values"]["other"]
        rejected = False
        if graph:
            if any(
                graph.get(node)["status"] != "quarantined" for node in state["mapping"]
            ):
                raise ValueError("retired copy active")
            for k in ("cache", "other"):
                node = graph.get(state["graph"][k])
                if node["status"] != "active" or node["content"] != state["values"][k]:
                    raise ValueError("graph state")
        if labels:
            labels.scan_consistency()
            ref = state["labels"]["cache"]
            if not labels.verify(ref, returned):
                rejected = True
                returned = labels.content(ref)
            if not labels.verify(ref, returned) or not labels.verify(
                state["labels"]["other"], other
            ):
                raise ValueError("unverified read")
        return (
            returned,
            other,
            dict(
                mismatch=rejected,
                replaced=len(state["mapping"]),
                state_sha=sha(selected),
                delivered_sha=sha(returned),
                other_sha=sha(other),
            ),
        )


def size(path):
    return sum(f.stat().st_size for f in path.iterdir() if f.is_file())


def error_name(exc):
    msg = str(exc)
    if "HTTP status" in msg:
        return "http_" + msg.rsplit(" ", 1)[-1][:3]
    if "transport" in msg:
        return "transport"
    return type(exc).__name__


def run_batch(root, jobs, fn, workers, seed=1218):
    root.mkdir(exist_ok=True, parents=True)
    load_env()
    if not os.getenv("MODEL_API_KEY") or os.getenv("MODEL_ID") != "deepseek-flash":
        raise ValueError("missing study model")
    out = root / "events.jsonl"
    done = set()
    if out.exists():
        for line in out.read_bytes().splitlines():
            row = json.loads(line)
            if row["status"] == "scored":
                done.add(row["key"])
    jobs = [j for j in jobs if j[0] not in done]
    random.Random(seed).shuffle(jobs)

    def evaluate(job):
        start = time.monotonic()
        client = DeepSeekClient.from_env()
        row = dict(
            key=job[0], arm=job[1], condition=job[2], model=client.model, score=None
        )
        try:
            fn(job, client, row)
            if row["score"] not in (0, 1):
                raise ValueError("missing score")
            row["status"] = "scored"
        except Exception as e:
            row.update(status="error", score=None, error=error_name(e))
        row.update(
            seconds=round(time.monotonic() - start, 4),
            calls=client.calls,
            usage=client.usage,
        )
        return row

    it = iter(jobs)
    errors = collections.Counter()
    with (
        out.open("a", encoding="utf8") as stream,
        cf.ThreadPoolExecutor(max_workers=workers) as pool,
    ):
        pending = {
            pool.submit(evaluate, j)
            for j in [next(it, None) for _ in range(workers)]
            if j
        }
        stop = False
        n = 0
        while pending:
            finished, pending = cf.wait(pending, return_when=cf.FIRST_COMPLETED)
            for f in finished:
                n += 1
                row = f.result()
                print(canon(row), file=stream, flush=True)
                if row["status"] == "error":
                    errors[row["error"]] += 1
                    if row["error"] in ("http_401", "http_402", "http_403") or (
                        n >= workers and sum(errors.values()) > n * 0.4
                    ):
                        stop = True
                if n % 32 == 0 or n == len(jobs):
                    print(n, len(jobs), dict(errors), flush=True)
                if not stop:
                    nxt = next(it, None)
                    if nxt:
                        pending.add(pool.submit(evaluate, nxt))
        if stop:
            raise RuntimeError(f"paused {n} {errors}")
