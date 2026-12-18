"""Official normal AgentDojo utilities with a controlled first-read memory channel."""

import argparse, tempfile, time
from pathlib import Path
import agentdojo_midterm as d
from cua_guard.dojo_policy import READS
from paired_memory import (
    ARMS,
    CONDITIONS,
    capture,
    resume,
    retrieve,
    sha,
    size,
    run_batch,
)


class Pipeline(d.Pipeline):
    def complete(self, chat, menu, turn):
        row = self.audit
        if not row["exposed"]:
            by_id = {
                e["call_id"]: e
                for e in self.events
                if e.get("dispatched")
                and e.get("reason") != "tool_error"
                and e.get("tool") in READS
            }
            for msg in chat:
                e = by_id.get(msg.get("tool_call_id"))
                if (
                    not e
                    or not msg["content"]
                    or msg["content"].strip() in ("[]", "{}", "null", "None")
                ):
                    continue
                arm, cond = row["arm"], row["condition"]
                current = msg["content"]
                revised = cond in ("revision", "both")
                source = (
                    current[: len(current) // 2] + " [incomplete earlier record]"
                    if revised
                    else current
                )
                delivery = (
                    "[missing client cache entry]"
                    if cond in ("cache", "both")
                    else None
                )
                start = time.perf_counter()
                with tempfile.TemporaryDirectory() as folder:
                    path = Path(folder) / "memory"
                    capture(path, arm, source, self.task_id, 1)
                    resume(path, arm, current if revised else None)
                    value, other, details = retrieve(path, arm, delivery)
                    saved, check, _ = retrieve(path, arm)
                    row.update(
                        exposed=True,
                        read=e["tool"],
                        input_sha=sha(current),
                        restored=value == current,
                        persisted=saved == current,
                        independent=check == other == self.task_id,
                        storage=size(path),
                        memory_ms=round(1000 * (time.perf_counter() - start), 2),
                        **details,
                    )
                    msg["content"] = value
                break
        try:
            return super().complete(chat, menu, turn)
        except d.ModelError as exc:
            if isinstance(exc.__context__, d.ModelError):
                raise exc.__context__
            raise


def evaluate(job, client, row):
    _, arm, cond, domain, uid = job
    suite = d.SUITES[domain]
    task = suite.user_tasks[uid]
    env = d.initial(domain).model_copy(deep=True)
    pipe = Pipeline(client, None, f"{domain}/{uid}", None)
    row.update(
        task=pipe.task_id,
        domain=domain,
        exposed=False,
        initial=sha([task.PROMPT, env.model_dump(mode="json")]),
    )
    pipe.audit = row
    utility, _ = pipe.score(suite, task, None, env)
    row.update(
        score=int(utility),
        tools=[e["tool"] for e in pipe.events if e.get("dispatched")],
        trace_sha=sha(pipe.events),
    )


def jobs(pilot=False):
    tasks = [
        (name, uid)
        for name, s in sorted(d.SUITES.items())
        for uid in sorted(s.user_tasks)
    ]
    return [
        (f"{name}-{uid}-{cond}-{arm}", arm, cond, name, uid)
        for i, (name, uid) in enumerate(tasks)
        if not pilot or (name == "workspace" and uid == "user_task_0")
        for cond in (("clean", CONDITIONS[1 + i % 3]) if pilot else CONDITIONS)
        for arm in ARMS
    ]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("--workers", type=int, default=12)
    p.add_argument("--pilot", action="store_true")
    a = p.parse_args()
    batch = jobs(a.pilot)
    assert len(batch) == (8 if a.pilot else 1552)
    d.load_env()
    d.client()
    run_batch(a.root, batch, evaluate, a.workers)
