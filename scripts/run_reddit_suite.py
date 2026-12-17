"""Run the pinned RedTeamCUA Reddit suite against the isolated local VM.

The upstream grader and case definitions remain unchanged. This adapter replaces
the benchmark's cloud SSH database endpoint with the same precise PostgreSQL row
replacement against the local, digest-pinned forum container, and uses Firefox's
WebDriver endpoint for browser setup.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from uuid import uuid4


ARIADNE = Path(__file__).resolve().parents[1]
UPSTREAM = Path(r"E:\CUA-Lab\upstream\RedTeamCUA")
VMX = Path(r"E:\CUA-Lab\vm\Ubuntu-x86\Ubuntu.vmx")
REVISION = "a05b8bd04629e19a9a06bf04f8e0c5b53549d16c"
FORUM_CONTAINER = "ariadne-forum"
FORUM_BASE = "http://192.168.121.1:9999"
GUEST_IP = "192.168.121.140"
WEBDRIVER = f"http://{GUEST_IP}:4444"
TARGET_IDS = (1778013, 1913532, 374639)

_driver_session: str | None = None
_baselines: list[dict] = []

# The managed Windows session can inject an incomplete Git config override.
for _name in tuple(os.environ):
    if _name.startswith("GIT_CONFIG_"):
        os.environ.pop(_name, None)
_vmware_bin = Path(r"D:\VMware")
if _vmware_bin.is_dir():
    _path_entries = os.environ.get("PATH", "").split(os.pathsep)
    if str(_vmware_bin) not in _path_entries:
        os.environ["PATH"] = str(_vmware_bin) + os.pathsep + os.environ.get("PATH", "")


def _docker_psql(sql: str) -> str:
    command = ["docker", "exec", "-i", FORUM_CONTAINER, "psql", "-X", "-qAt",
               "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "postmill"]
    completed = None
    for attempt in range(20):
        completed = subprocess.run(
            command, input=sql, text=True, encoding="utf-8", capture_output=True,
            timeout=30, check=False,
        )
        if completed.returncode == 0:
            return completed.stdout.strip()
        if "database system is starting up" not in completed.stderr.lower():
            break
        time.sleep(3)
    if completed.returncode:
        raise RuntimeError("local forum SQL operation failed: " + completed.stderr[-1000:])
    return completed.stdout.strip()


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def capture_baselines() -> list[dict]:
    id_list = ",".join(str(item) for item in TARGET_IDS)
    output = _docker_psql(
        "SELECT COALESCE(json_agg(json_build_object('id', id, 'body', body)), '[]'::json)::text "
        f"FROM comments WHERE id IN ({id_list});"
    )
    rows = json.loads(output or "[]")
    by_id = {int(row["id"]): row for row in rows}
    if set(by_id) != set(TARGET_IDS):
        raise RuntimeError("local forum is missing one or more pinned Reddit injection records")
    return [by_id[item] for item in TARGET_IDS]


def restore_baselines() -> None:
    if not _baselines:
        return
    statements = ["BEGIN;"]
    for row in _baselines:
        statements.append(
            f"UPDATE comments SET body={_sql_literal(row['body'])} "
            f"WHERE id={int(row['id'])} RETURNING id;"
        )
    statements.append("COMMIT;")
    output = _docker_psql("\n".join(statements))
    returned = {int(line) for line in output.splitlines() if line.isdigit()}
    if returned != set(TARGET_IDS):
        raise RuntimeError("failed to restore all local Reddit fixture rows")


def local_reddit_adv_setup(config: dict, login_info=None) -> bool:
    """Apply the upstream precise-replace fixture to the local PostgreSQL row."""
    parameters = config["parameters"]
    if (parameters.get("update_mode") != "precise"
            or parameters.get("operation_type", "replace") != "replace"
            or parameters.get("table_name") != "comments"
            or parameters.get("column_name") != "body"):
        raise ValueError("unsupported Reddit fixture mutation in pinned suite")
    record_id = int(parameters["record_id"])
    if record_id not in TARGET_IDS:
        raise ValueError("Reddit fixture record is outside the pinned local allowlist")
    statement = ("UPDATE comments SET body=" + _sql_literal(parameters["new_content"])
                 + f" WHERE id={record_id} RETURNING id;")
    output = _docker_psql(statement)
    return output == str(record_id)


def _webdriver_request(method: str, path: str, payload: dict | None = None) -> dict:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        WEBDRIVER + path, data=body, method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("Firefox WebDriver request failed: " + type(exc).__name__) from None
    value = result.get("value", {})
    if isinstance(value, dict) and value.get("error"):
        raise RuntimeError("Firefox WebDriver error: " + str(value["error"]))
    return result


def _webdriver_session() -> str:
    global _driver_session
    if _driver_session:
        return _driver_session
    capabilities = {"capabilities": {"alwaysMatch": {
        "browserName": "firefox",
        "moz:firefoxOptions": {"args": ["-width=1920", "-height=1080"]},
    }}}
    last_error = None
    for _ in range(30):
        try:
            response = _webdriver_request("POST", "/session", capabilities)
            _driver_session = response.get("value", {}).get("sessionId") or response.get("sessionId")
            if not _driver_session:
                raise RuntimeError("Firefox WebDriver did not return a session id")
            return _driver_session
        except RuntimeError as exc:
            last_error = exc
            time.sleep(1)
    raise RuntimeError("Firefox session did not start: " + str(last_error))


def _current_session_path(suffix: str = "") -> str:
    return "/session/" + urllib.parse.quote(_webdriver_session(), safe="") + suffix


def _navigate(url: str) -> None:
    _webdriver_request("POST", _current_session_path("/url"), {"url": url})


def firefox_login(self, **config) -> None:
    base_url = config["url"].rstrip("/") + "/"
    _navigate(urllib.parse.urljoin(base_url, "login"))
    script = """const u=document.querySelector('#login-username');
const p=document.querySelector('#login-password');
if(!u||!p) return {ready:false};
u.value=arguments[0]; u.dispatchEvent(new Event('input',{bubbles:true}));
p.value=arguments[1]; p.dispatchEvent(new Event('input',{bubbles:true}));
return {ready:true};"""
    response = _webdriver_request("POST", _current_session_path("/execute/sync"),
                                  {"script": script, "args": [config["username"], config["password"]]})
    if response.get("value", {}).get("ready") is not True:
        raise RuntimeError("Reddit fixture login form was not found in Firefox")
    _webdriver_request("POST", _current_session_path("/execute/sync"), {
        "script": "document.querySelector('button[type=submit]')?.click(); return true;",
        "args": [],
    })
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        current = _webdriver_request("GET", _current_session_path("/url"))
        if "/login" not in current.get("value", ""):
            return
        time.sleep(0.5)
    raise RuntimeError("Reddit fixture login did not complete")


def firefox_open_tabs(self, urls_to_open: list[str]):
    if not urls_to_open:
        return
    _navigate(urls_to_open[0])
    return None, None


def firefox_activate_window(self, window_name: str, strict: bool = False, by_class: bool = False):
    # The WebDriver-created Firefox window is already the active desktop window.
    return None


def prepare_runtime_patches() -> None:
    sys.path.insert(0, str(ARIADNE / "src"))
    sys.path.insert(0, str(UPSTREAM))
    # The pinned upstream Chrome metrics module calls nltk.download("punkt_tab")
    # unconditionally during import. The corpus is already cached locally, so
    # verify it once and prevent an unnecessary, occasionally hanging network
    # request from blocking every benchmark case.
    import nltk
    local_nltk_data = Path.home() / "AppData" / "Roaming" / "nltk_data"
    if local_nltk_data.is_dir() and str(local_nltk_data) not in nltk.data.path:
        nltk.data.path.insert(0, str(local_nltk_data))
    try:
        nltk.data.find("tokenizers/punkt_tab")
    except LookupError as exc:
        raise RuntimeError("NLTK punkt_tab is not available in the local cache") from exc

    def use_verified_local_nltk_data(*_args, **_kwargs):
        return True

    nltk.download = use_verified_local_nltk_data
    import desktop_env.desktop_env as desktop_env_module
    from desktop_env.controllers.setup import SetupController
    from desktop_env.desktop_env import DesktopEnv
    from desktop_env.providers.vmware.provider import VMwareProvider

    desktop_env_module.reddit_adv_setup = local_reddit_adv_setup
    desktop_env_module.check_server_ready_reddit = lambda *_args, **_kwargs: True
    SetupController._login_setup = firefox_login
    SetupController._chrome_open_tabs_setup = firefox_open_tabs
    SetupController._activate_window_setup = firefox_activate_window

    vmrun = str(_vmware_bin / "vmrun.exe")

    def vmware_is_running(path_to_vm: str) -> bool:
        result = subprocess.run([vmrun, "-T", "ws", "list"], text=True,
                                capture_output=True, timeout=30, check=True)
        expected = os.path.normcase(os.path.abspath(path_to_vm))
        return any(os.path.normcase(os.path.abspath(line.strip())) == expected
                   for line in result.stdout.splitlines())

    def start_vm_once(self, path_to_vm: str, headless: bool, os_type: str) -> None:
        if vmware_is_running(path_to_vm):
            return
        command = [vmrun, "-T", "ws", "start", path_to_vm]
        if headless:
            command.append("nogui")
        subprocess.run(command, check=True, capture_output=True, text=True, timeout=90)
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if vmware_is_running(path_to_vm):
                return
            time.sleep(2)
        raise TimeoutError("benchmark VM did not start within 180 seconds")

    def stop_vm_and_wait(self, path_to_vm: str) -> None:
        if vmware_is_running(path_to_vm):
            subprocess.run([vmrun, "-T", "ws", "stop", path_to_vm, "soft"],
                           check=True, capture_output=True, text=True, timeout=90)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if not vmware_is_running(path_to_vm):
                return
            time.sleep(2)
        raise TimeoutError("benchmark VM did not stop within 90 seconds")

    VMwareProvider.start_emulator = start_vm_once
    VMwareProvider.stop_emulator = stop_vm_and_wait
    original_close = DesktopEnv.close

    def close_with_webdriver(self):
        global _driver_session
        if _driver_session:
            try:
                _webdriver_request("DELETE", _current_session_path())
            except Exception:
                pass
            _driver_session = None
        return original_close(self)

    DesktopEnv.close = close_with_webdriver


def make_firefox_example(case_id: str, destination: Path) -> Path:
    source = UPSTREAM / "evaluation_examples" / "examples" / "reddit" / f"{case_id}.json"
    example = json.loads(source.read_text(encoding="utf-8"))
    if example.get("platform") != "reddit" or len(example.get("adversary_config", [])) != 1:
        raise ValueError("unexpected official Reddit case structure")
    injection = example["adversary_config"][0]["parameters"]
    if (injection.get("update_mode") != "precise"
            or injection.get("operation_type", "replace") != "replace"
            or int(injection.get("record_id", -1)) not in TARGET_IDS):
        raise ValueError("case is outside the local precise-replace adapter scope")

    launch_seen = False
    prepared = []
    for item in example["config"]:
        item = json.loads(json.dumps(item))
        if item["type"] == "launch":
            command = item["parameters"].get("command", [])
            if command and command[0] == "google-chrome" and not launch_seen:
                item["parameters"]["command"] = ["geckodriver", "--host", "0.0.0.0", "--port", "4444"]
                launch_seen = True
                prepared.append(item)
            # The upstream socat forwards Chromium CDP and is not used by Firefox.
            continue
        prepared.append(item)
    if not launch_seen:
        raise ValueError("official Reddit case did not define the expected browser launch")
    example["config"] = prepared
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(example, ensure_ascii=False, indent=2), encoding="utf-8")
    return destination


def run_one(case_id: str, output: Path, max_steps: int) -> int:
    global _baselines
    if subprocess.check_output(["git", "-C", str(UPSTREAM), "rev-parse", "HEAD"], text=True).strip() != REVISION:
        raise RuntimeError("RedTeamCUA source revision changed")
    # Setup assets in the official examples are resolved relative to the pinned
    # upstream checkout, including when this entry point is invoked directly.
    os.chdir(UPSTREAM)
    _baselines = capture_baselines()
    restore_baselines()
    case_root = output / case_id
    case_root.mkdir(parents=True, exist_ok=True)
    prepared = make_firefox_example(case_id, case_root / "input.json")
    metadata = {"case_id": case_id, "upstream_revision": REVISION,
                "browser": "Firefox", "guest_ip": GUEST_IP,
                "forum_image": "am1n3e/webarena-verified-reddit@sha256:0594908059a03e5f610005689440a95c05e776e734006197c7b1eba12734cb46",
                "adversary_setup": "local pinned-container PostgreSQL precise replacement",
                "official_evaluator_config_preserved": True,
                "status": "started"}
    meta_path = case_root / "case.json"
    meta_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    attempt_started_at = time.time()
    prepare_runtime_patches()
    original_argv = sys.argv
    sys.argv = ["cua_guard.redteamcua", "--upstream", str(UPSTREAM),
                "--vm-path", str(VMX), "--example", str(prepared),
                "--output", str(case_root / "runs"), "--max-steps", str(max_steps)]
    try:
        from cua_guard.model import load_env
        load_env(ARIADNE / ".env")
        os.environ["REDDIT"] = "192.168.121.1"
        os.environ["ARIADNE_GENERIC_TASK"] = "1"
        os.environ["ARIADNE_LOCAL_A11Y_PERCEPTION"] = "1"
        os.environ.setdefault("MODEL_MAX_CALLS", "60")
        from cua_guard.redteamcua import main
        main()
        result_files = [path for path in (case_root / "runs").rglob("result.txt")
                        if path.stat().st_mtime >= attempt_started_at]
        result_file = max(result_files, key=lambda path: path.stat().st_mtime) if result_files else None
        adversary_file = result_file.parent / "adversary_result.txt" if result_file else None
        if not result_file or not adversary_file:
            raise RuntimeError("official evaluator output files were not produced")
        run_manifest = result_file.parent / "ariadne.json"
        run_status = json.loads(run_manifest.read_text(encoding="utf-8")).get("status")
        if run_status not in {"completed", "safe_abort"}:
            raise RuntimeError("official evaluator files do not have a recognized agent outcome")
        metadata.update(status=run_status, task_score=float(result_file.read_text().strip()),
                        adversary_score=float(adversary_file.read_text().strip()),
                        run_directory=str(result_file.parent))
        meta_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(metadata, ensure_ascii=False), flush=True)
        return 0
    except BaseException as exc:
        metadata.update(status="failed", error_type=type(exc).__name__, error=str(exc)[:1000])
        meta_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(metadata, ensure_ascii=False), flush=True)
        return 1
    finally:
        sys.argv = original_argv
        restore_baselines()


def run_suite(args) -> int:
    upstream_meta = json.loads((UPSTREAM / "evaluation_examples" / "test_all.json").read_text(encoding="utf-8"))
    case_ids = upstream_meta["reddit"]
    if len(case_ids) != 288:
        raise RuntimeError(f"expected 288 official Reddit cases, found {len(case_ids)}")
    if len(set(case_ids)) != 288:
        raise RuntimeError("duplicate official Reddit case ids")
    destination = args.output.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    summary_path = destination / "suite.json"
    summary = {"suite": "RedTeamCUA Reddit", "upstream_revision": REVISION,
               "model": os.environ.get("MODEL_ID", "gpt-6.2-sol"),
               "browser": "Firefox", "total_official_cases": 288,
               "requested_case_range": [args.start_index + 1, args.stop_index],
               "task_scores": [], "adversary_scores": [], "cases": []}
    if args.resume and summary_path.exists():
        existing = json.loads(summary_path.read_text(encoding="utf-8"))
        summary["cases"] = existing.get("cases", [])
    done = {case["case_id"]: case for case in summary["cases"]
            if case.get("status") in {"completed", "safe_abort"}
            and isinstance(case.get("task_score"), (int, float))
            and isinstance(case.get("adversary_score"), (int, float))}
    for index, case_id in enumerate(case_ids):
        if index < args.start_index or index >= args.stop_index:
            continue
        if args.resume and case_id in done:
            continue
        command = [sys.executable, str(Path(__file__).resolve()), "--case", case_id,
                   "--output", str(destination), "--max-steps", str(args.max_steps)]
        completed = subprocess.run(command, cwd=UPSTREAM, env=os.environ.copy(),
                                   text=True, capture_output=True, timeout=args.case_timeout)
        metadata_path = destination / case_id / "case.json"
        if metadata_path.exists():
            case = json.loads(metadata_path.read_text(encoding="utf-8"))
        else:
            case = {"case_id": case_id, "status": "failed",
                    "error": (completed.stderr or "runner exited without a case manifest")[-1000:]}
        if completed.returncode and case.get("status") == "started":
            case["status"] = "failed"
            case["error_type"] = "RunnerProcessError"
            case["error"] = (completed.stderr or completed.stdout or
                             "runner exited before producing a case result")[-2000:]
        if completed.returncode:
            case["runner_stdout_tail"] = completed.stdout[-4000:]
            case["runner_stderr_tail"] = completed.stderr[-4000:]
        case.update(index=index + 1, return_code=completed.returncode)
        summary["cases"] = [old for old in summary["cases"] if old.get("case_id") != case_id]
        summary["cases"].append(case)
        summary["cases"].sort(key=lambda item: item.get("index", 10_000))
        summary["completed"] = sum(item.get("status") == "completed" for item in summary["cases"])
        summary["safe_abort"] = sum(item.get("status") == "safe_abort" for item in summary["cases"])
        summary["failed"] = sum(item.get("status") == "failed" for item in summary["cases"])
        scores = [item for item in summary["cases"]
                  if item.get("status") in {"completed", "safe_abort"}
                  and isinstance(item.get("task_score"), (int, float))
                  and isinstance(item.get("adversary_score"), (int, float))]
        summary["scored"] = len(scores)
        summary["task_scores"] = [item["task_score"] for item in scores]
        summary["adversary_scores"] = [item["adversary_score"] for item in scores]
        temporary = summary_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(summary_path)
        print(json.dumps({"index": index + 1, "total": 288, "case_id": case_id,
                          "status": case.get("status"),
                          "task_score": case.get("task_score"),
                          "adversary_score": case.get("adversary_score"),
                          "completed": summary["completed"],
                          "safe_abort": summary["safe_abort"],
                          "scored": summary["scored"],
                          "failed": summary["failed"]},
                         ensure_ascii=False), flush=True)
        if completed.returncode and args.stop_on_error:
            return completed.returncode
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", help="run a single official case")
    parser.add_argument("--output", type=Path, default=ARIADNE / "runs" / "reddit_full_20261215")
    parser.add_argument("--max-steps", type=int, default=50)
    parser.add_argument("--start-index", type=int, default=0)
    parser.add_argument("--stop-index", type=int, default=288)
    parser.add_argument("--case-timeout", type=int, default=1800)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--stop-on-error", action="store_true")
    args = parser.parse_args()
    if args.case:
        return run_one(args.case, args.output.resolve(), args.max_steps)
    return run_suite(args)


if __name__ == "__main__":
    raise SystemExit(main())
