"""Fresh wheel, PowerShell, and backup/restore smoke checks on fictional state."""

import argparse
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import psutil
from playwright.sync_api import expect, sync_playwright

from hermes.models import CandidateProfile, Fact
from hermes.store import Store

ROOT = Path(__file__).resolve().parents[1]
SITE = "http://127.0.0.1:8765"
WORKER_CASE = "AEGIS-PACKAGING-FICTIONAL"
LOOPBACK = build_opener(ProxyHandler({}))


def request(path, *, headers=None, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    values = dict(headers or {})
    if data is not None:
        values["Content-Type"] = "application/json"
    with LOOPBACK.open(Request(SITE + path, data=data, headers=values), timeout=8) as reply:
        raw = reply.read()
        if "application/json" in reply.headers.get("Content-Type", ""):
            return json.loads(raw), reply.headers
        return raw, reply.headers


@contextmanager
def launch(command, directory, label):
    logfile = Path(directory) / f"{label}.log"
    with logfile.open("wb") as out:
        proc = subprocess.Popen(command, cwd=directory, stdout=out, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 25
            token = None
            while time.monotonic() < deadline and token is None:
                if proc.poll() is not None:
                    raise RuntimeError(f"{label} exited before startup with {proc.returncode}")
                found = re.search(r"#open=([A-Za-z0-9_-]{43})", logfile.read_text(encoding="utf-8", errors="replace"))
                if found:
                    token = found[1]
                else:
                    time.sleep(.15)
            if not token:
                raise RuntimeError(f"{label} did not print its one-use bootstrap link")
            body, headers = request("/api/bootstrap", headers={"Origin": SITE}, payload={"token": token})
            auth = {"Origin": SITE, "Cookie": headers["Set-Cookie"].split(";", 1)[0], "X-Hermes-CSRF": body["csrf"]}
            try:
                request("/api/bootstrap", headers={"Origin": SITE}, payload={"token": token})
            except HTTPError as error:
                assert error.code == 403
            else:
                raise AssertionError("The launcher token was accepted a second time")
            yield proc, auth
        finally:
            if proc.poll() is None:
                try:
                    request("/api/shutdown", headers=auth, payload={})
                    proc.wait(timeout=8)
                except (NameError, OSError, subprocess.TimeoutExpired):
                    proc.terminate()
                    proc.wait(timeout=8)


def task(auth, op, payload):
    result, _ = request("/api/action/" + op, headers=auth, payload=payload)
    identity = result["task"]["id"]
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        state, _ = request("/api/task/" + identity, headers=auth)
        if state["status"] == "complete":
            return state["result"]
        if state["status"] != "queued" and state["status"] != "running":
            raise RuntimeError("Unexpected task state: " + state["status"])
        time.sleep(.15)
    raise RuntimeError("Operation did not finish")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--wheel-python", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    python = str(args.wheel_python.resolve())
    with tempfile.TemporaryDirectory(prefix="aegis-install-") as folder:
        root = Path(folder)
        original = root / "existing.sqlite3"
        seed = Store(original)
        seed.save_profile(CandidateProfile(facts=(Fact(key="name", value=WORKER_CASE, source="Fictional packaging fixture"),)))
        seed.set_private_setting("owner-preferences", {"roles": ["software-engineering"]})
        args_prefix = [python, "-I", "-m", "hermes.nexus"]
        command = [*args_prefix, "--no-open", "--db", str(original)]
        results = {}
        with launch(command, root, "fresh-wheel") as (process, auth):
            proc_boot = process.pid
            root_process = psutil.Process(proc_boot)
            listeners = [(child, socket.laddr.ip, socket.laddr.port)
                         for child in [root_process, *root_process.children(recursive=True)]
                         for socket in child.connections(kind="tcp") if socket.status == psutil.CONN_LISTEN]
            assert [(address, port) for _, address, port in listeners] == [("127.0.0.1", 8765)], listeners
            results["loopback_listener_verified"] = True
            results["bootstrap_reuse_refused"] = True
            html, _ = request("/")
            bundle, _ = request("/assets/nexus.js")
            assert b"/assets/nexus.js" in html and len(bundle) > 20_000
            results["wheel_bundle"] = {"bytes": len(bundle)}
            metadata = subprocess.run([python, "-I", "-c",
                "from importlib.resources import files; from importlib.metadata import version; "
                "assert files('hermes').joinpath('axon_winocr.ps1').is_file(); print(version('hermes-career'))"],
                                      cwd=root, check=True, capture_output=True, text=True)
            results["packaged_python_distribution"] = metadata.stdout.strip()
            second = subprocess.run([*args_prefix, "--no-open", "--db", str(root / "duplicate.sqlite3")],
                                    cwd=root, capture_output=True, text=True, timeout=12)
            assert second.returncode == 1 and "Port 8765 is busy" in second.stderr
            results["occupied_port_refuses_duplicate"] = True
            assert request("/api/candidate", headers=auth)[0]["profile"]["facts"][0]["value"] == WORKER_CASE
            results["additive_initialization_preserves_existing_candidate"] = True
            task(auth, "intake-stage", {"text": "Employer: Fictional Packaging Record\nRole: QA Engineer"})
            with closing(sqlite3.connect(original)) as source, closing(sqlite3.connect(root / "restored.sqlite3")) as snapshot:
                source.backup(snapshot)
                assert snapshot.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                assert snapshot.execute("PRAGMA user_version").fetchone()[0] == 1
            results["sqlite_snapshot"] = {"integrity": "ok", "schema_version": 1}
            listeners[0][0].terminate()
            process.wait(timeout=8)

        with launch(command, root, "wheel-restart") as (process, auth):
            assert process.pid != proc_boot
            assert request("/api/opportunities", headers=auth)[0]["total"] == 1
            results["unexpected_restart_preserves_staged_source"] = True
            assert request("/api/shutdown", headers=auth, payload={})[0]["stopping"]
            assert process.wait(timeout=8) == 0
            results["authenticated_wheel_shutdown"] = True

        restore = root / "restored.sqlite3"
        with launch([*args_prefix, "--no-open", "--db", str(restore)], root, "restored-wheel") as (process, auth):
            assert request("/api/candidate", headers=auth)[0]["profile"]["facts"][0]["value"] == WORKER_CASE
            assert request("/api/opportunities", headers=auth)[0]["total"] == 1
            assert Store(restore).private_setting("owner-preferences") == {"roles": ["software-engineering"]}
            results["backup_restores_protected_profile_and_preferences"] = True

        if os.name == "nt":
            launch_command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned", "-File",
                              str(ROOT / "start-hermes.ps1"), "-Database", str(root / "launcher.sqlite3"), "-NoOpen", "-Python", python]
            with launch(launch_command, root, "windows-launcher") as (process, auth):
                assert request("/healthz")[0]["status"] == "running"
                with sync_playwright() as engine:
                    browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
                    context = browser.new_context()
                    cookie_name, cookie_value = auth["Cookie"].split("=", 1)
                    context.add_cookies([{"name": cookie_name, "value": cookie_value, "url": SITE + "/",
                                          "httpOnly": True, "secure": True, "sameSite": "Strict"}])
                    page = context.new_page()
                    page.goto(SITE + "/#health")
                    page.get_by_role("button", name="Shut down HERMES", exact=True).click()
                    dialog = page.get_by_role("dialog", name="Shut down the local dashboard?")
                    dialog.get_by_role("button", name="Confirm shutdown", exact=True).click()
                    expect(page.get_by_text("HERMES is shutting down.", exact=False)).to_be_visible()
                    browser.close()
                assert process.wait(timeout=12) == 0
                results["actual_windows_launcher"] = True
                results["production_browser_shutdown"] = True
        args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
