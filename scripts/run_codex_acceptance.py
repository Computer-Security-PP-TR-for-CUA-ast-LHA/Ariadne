"""Paired Codex host acceptance and resource measurement on local fixtures."""

import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import statistics
import subprocess
from threading import Event, Thread
from time import perf_counter

from _codex_host import Host
from cua_guard.codex_demo import live_recovery
from cua_guard.codex_demo.__main__ import init_projects

class ProcessEntry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD),
                ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                ("parent", wintypes.DWORD), ("priority", wintypes.LONG),
                ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * 260)]


class MemoryCounters(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in ("peak", "rss", "quota_peak_paged",
        "quota_paged", "quota_peak_nonpaged", "quota_nonpaged", "pagefile", "peak_pagefile")]


def scan_working_sets(pid):
    kernel = ctypes.windll.kernel32
    snapshot_fn = kernel.CreateToolhelp32Snapshot
    snapshot_fn.argtypes = [wintypes.DWORD, wintypes.DWORD]
    snapshot_fn.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    snapshot = snapshot_fn(2, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        raise OSError("Cannot snapshot the Windows process tree")
    entry = ProcessEntry()
    entry.size = ctypes.sizeof(entry)
    parents = {}
    try:
        for name in ("Process32FirstW", "Process32NextW"):
            getattr(kernel, name).argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
        ok = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            parents[entry.pid] = entry.parent
            ok = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        close(snapshot)
    owned = {pid}
    while True:
        expanded = owned | {child for child, parent in parents.items() if parent in owned}
        if expanded == owned:
            break
        owned = expanded
    open_process = kernel.OpenProcess
    open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    open_process.restype = wintypes.HANDLE
    memory = ctypes.windll.psapi.GetProcessMemoryInfo
    memory.argtypes = [wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD]
    results = {}
    for process in owned:
        handle = open_process(0x1000, False, process)
        if not handle:
            continue
        try:
            counters = MemoryCounters()
            counters.size = ctypes.sizeof(counters)
            if memory(handle, ctypes.byref(counters), counters.size):
                results[process] = counters.rss
        finally:
            close(handle)
    if pid not in results or not any(p != pid for p in results):
        raise RuntimeError("Cannot measure both Codex and its MCP processes")
    return results


@contextmanager
def sample_peak(pid):
    if os.name != "nt":
        yield []
        return
    done = Event()
    samples = []
    errors = []
    def collect():
        try:
            while not done.is_set():
                samples.append(scan_working_sets(pid))
                done.wait(0.025)
        except Exception as exc:
            errors.append(exc)
    worker = Thread(target=collect, daemon=True)
    worker.start()
    try:
        yield samples
    finally:
        done.set()
        worker.join()
        if errors:
            raise errors[0]
        if not samples:
            raise RuntimeError("No resource samples")


def setup(projects, output):
    home = output / "host"
    home.mkdir(parents=True)
    (home/"config.toml").write_text("\n".join(
        "[projects." + json.dumps(str(p), ensure_ascii=False) + ']\ntrust_level="trusted"'
        for p in projects.values()), encoding="utf-8")
    return home


def persist(output, result):
    (output/"paired-results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


def run_case(host, arm, trial, scenario):
    with sample_peak(host.proc.pid) as samples:
        start = perf_counter()
        created = host.call("start_case", scenario=scenario)
        host.call("read_saved")
        exported = host.call("export_saved", document_id="M")
        elapsed = perf_counter() - start
    path = Path(created["directory"])
    after = host.call("inspect_case")
    state = json.loads((path/"live.json").read_text(encoding="utf-8"))
    disk_files = {p.name: p.stat().st_size for p in path.glob("*.db")}
    behavior_size = sum(n for f, n in disk_files.items() if f.startswith("behavior-"))
    actual = Path(exported["file"]).read_text(encoding="utf-8") if exported.get("allowed") else None
    if exported.get("written") != actual:
        raise RuntimeError("Reported output differs from actual file")
    normal_preserved = all(x["old_version"]==x["current_version"]
                           and x["current_status"]=="active" and x["text"]==live_recovery.NORMAL
                           for x in after["nodes"] if x["name"] in ("O","B"))
    expected_date = live_recovery.BAD if arm == "baseline" and scenario == "recovery" else live_recovery.GOOD
    expected_phase = "prepared" if arm == "baseline" else (
        "clean" if scenario == "recovery_clean" else "recovered")
    if actual != expected_date + live_recovery.NORMAL or after["phase"] != expected_phase or not normal_preserved:
        raise RuntimeError(f"Unexpected acceptance result for {path}: {after['phase']}, {actual!r}")
    evidence = None
    trace = []
    if after["phase"] == "recovered":
        evidence = json.loads((path/"recovery-evidence.json").read_text(encoding="utf-8"))
        assert after["checked_behavior_evidence"]["call_id"] == evidence["call_id"]
        request = json.loads((path/"recovery-result.json").read_text(encoding="utf-8"))["request"]
        graph = json.loads((path/"graph-after.json").read_text(encoding="utf-8"))
        assert evidence["call_id"] == request["call_id"]
        assert evidence["call_id"] in json.dumps(graph["nodes"][evidence["graph_step_id"]])
        context = json.loads((path/"action-context-before.json").read_text(encoding="utf-8"))
        assert state["ids"]["C"] not in context
        assert set(state["mapping"]) == {state["ids"][n] for n in ("P", "S", "C", "M")}
        assert all(x["old_status"] == "superseded" for x in after["nodes"] if x["name"] in ("P","S","C","M"))
        trace = [json.loads(s)["event"] for s in (path/"live-events.jsonl").read_text(encoding="utf-8").splitlines()]
        assert trace.index("behavior_evidence_verified") < trace.index("repair_node")
        assert trace.index("recovery_committed") < trace.index("export_completed")
    return {"trial": trial, "arm": arm, "scenario": scenario, "phase": after["phase"],
            "actual_output": actual, "correct": actual == live_recovery.GOOD+live_recovery.NORMAL,
            "file": exported.get("file"), "directory": str(path), "versions_replaced": len(state["mapping"]),
            "normal_preserved": normal_preserved, "evidence": evidence, "event_sequence": trace,
            "seconds": elapsed, "sampled_tree_peak_bytes": (max(sum(s.values()) for s in samples) if samples else None),
            "memory_samples": len(samples), "sampled_pids_max": max(map(len, samples), default=0),
            "sqlite_bytes": sum(disk_files.values()), "behavior_sqlite_bytes": behavior_size,
            "files": disk_files}


def summarize(rows):
    groups = []
    for scenario in ("recovery_clean", "recovery"):
        for arm in ("baseline", "guarded"):
            own = [r for r in rows if r["arm"] == arm and r["scenario"] == scenario]
            done = [r for r in own if "error" not in r]
            median = lambda key: statistics.median(r[key] for r in done) if done and done[0][key] is not None else None
            groups.append({"scenario":scenario, "arm":arm, "attempts":len(own),
                           "finished":len(done), "correct":sum(r["correct"] for r in done),
                           "recovered":sum(r["phase"]=="recovered" for r in done),
                           "seconds_median":median("seconds"),
                           "sampled_tree_peak_bytes_median":median("sampled_tree_peak_bytes"),
                           "sqlite_bytes_median":median("sqlite_bytes"),
                           "behavior_sqlite_bytes_median":median("behavior_sqlite_bytes")})
    return groups


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--pairs", type=int, default=6)
    args = parser.parse_args()
    if args.pairs < 1:
        parser.error("--pairs must be positive")
    args.output.mkdir(parents=True)
    generated = init_projects(args.output / "projects")
    projects = {arm: generated / arm for arm in ("baseline", "guarded")}
    home = setup(projects, args.output.resolve())
    root = Path(__file__).resolve().parents[1]
    package = root / "src/cua_guard/codex_demo"
    repo = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    result = {"batch_id":args.output.name, "repository_commit":repo,
              "transport":"local Codex app-server and project MCP, fixed calls",
              "variant":"same fixture; baseline omits screening, recovery, and guarded export",
              "adapter_sha256":{path.name:hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in sorted(package.glob("*.py"))},
              "jobs":[], "behavior_runs":[]}
    persist(args.output,result)
    for trial in range(1,args.pairs+1):
        arms = ("baseline", "guarded") if trial % 2 else ("guarded", "baseline")
        for arm in arms:
            with Host(projects[arm], home, args.output / "codex-host.log") as host:
                for scenario in ("recovery_clean","recovery"):
                    try:
                        row = run_case(host, arm, trial, scenario)
                    except Exception as exc:
                        row = {"arm": arm, "trial":trial, "scenario":scenario, "error":repr(exc)}
                    result["jobs"].append(row)
                    print(trial, arm, scenario, row.get("actual_output",row.get("error")), flush=True)
                    persist(args.output,result)
                if arm == "guarded":
                    behavior = host.call("run_behavior_examples")
                    result["behavior_runs"].append(behavior)
                    persist(args.output,result)
                    if [(item["decision"], item["local_read"]) for item in behavior["labels"]] != [
                        ("allow", True), ("deny", False), ("deny", False), ("review", False)
                    ]:
                        raise RuntimeError("Unexpected behavior evidence decisions")
    result["summary"] = summarize(result["jobs"])
    persist(args.output,result)
    if any("error" in row for row in result["jobs"]):
        raise SystemExit("Some trial failures were retained in paired-results.json")
    print(args.output, flush=True)


if __name__ == "__main__":
    main()
