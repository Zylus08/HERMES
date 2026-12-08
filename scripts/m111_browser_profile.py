"""Measure actual Chromium application rendering and safe batch interaction."""

import argparse
import json
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from m11_workload import make_service, measurements
from test_m10 import server


def ready_table(page, count):
    expect(page.locator("tbody tr")).to_have_count(count, timeout=30000)


def render(database, count, samples):
    with server(make_service(database)) as (site, token), sync_playwright() as engine:
        chrome = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = chrome.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        cold_start = time.perf_counter()
        page.goto(site + "/#open=" + token)
        expect(page.get_by_role("heading", name="Application queue")).to_be_visible(timeout=90000)
        cold_overview = time.perf_counter() - cold_start

        start = time.perf_counter()
        page.get_by_role("navigation").get_by_role("link", name="Applications", exact=True).click()
        ready_table(page, 30)
        initial_list = time.perf_counter() - start
        durations = []
        requests = []
        for index in range(samples):
            initial = 30 if index % 2 else 0
            expected = 0 if initial else 30
            page.evaluate("performance.clearResourceTimings()")
            mark = time.perf_counter()
            page.get_by_role("button", name="Previous" if initial else "Next", exact=True).click()
            expect(page.get_by_text(f"{expected + 1}–{expected + 30} of {count}", exact=True)).to_be_visible(timeout=30000)
            ready_table(page, 30)
            durations.append(time.perf_counter() - mark)
            requests.append(page.evaluate(
                "performance.getEntriesByType('resource').filter(e => e.name.includes('/api/applications?')).at(-1)?.duration ?? null"
            ))
        page.locator("tbody").get_by_role("checkbox").first.check()
        batch_started = time.perf_counter()
        page.get_by_role("button", name="Review batch execution").click()
        dialog = page.get_by_role("dialog", name="Review exact batch actions")
        expect(dialog.get_by_role("button", name="Confirm external batch submissions")).to_be_disabled()
        batch_ready = time.perf_counter() - batch_started
        chrome.close()
    return {
        "cold_overview_visible_ms": round(cold_overview * 1000, 3),
        "initial_application_page_ms": round(initial_list * 1000, 3),
        "warm_pagination_dom_ready": measurements(durations),
        "warm_list_resource_duration_ms": requests,
        "batch_review_dom_ready_ms": round(batch_ready * 1000, 3),
        "uncaught_page_errors": errors,
        "batch_submit_without_approval_disabled": True,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = {}
    with tempfile.TemporaryDirectory(prefix="m111-browser-profile-") as directory:
        for count in (1600, 5000):
            source = args.directory / f"workload-{count}.sqlite3"
            replica = Path(directory) / f"{count}.sqlite3"
            with closing(sqlite3.connect(source)) as reader, closing(sqlite3.connect(replica)) as writer:
                reader.backup(writer)
            results[str(count)] = render(replica, count, 10)
            args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
            print(count, results[str(count)]["warm_pagination_dom_ready"], flush=True)


if __name__ == "__main__":
    main()
