"""Measure usable navigation and exact overview separately with production Chromium."""

import argparse
import json
import sqlite3
import tempfile
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from m11_workload import make_service, measurements
from test_m10 import server


def measure(path, count):
    with server(make_service(path)) as (site, token), sync_playwright() as engine:
        chromium = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = chromium.new_page(viewport={"width": 1440, "height": 900})
        requests = Counter()
        errors = []
        page.on("request", lambda request: requests.update([request.url.split(site)[-1].split("?")[0]]))
        page.on("pageerror", lambda error: errors.append(str(error)))

        start = time.perf_counter()
        page.goto(site + "/#open=" + token)
        intake = page.get_by_role("button", name="New intake")
        navigation = page.get_by_role("navigation", name="Primary navigation")
        expect(intake).to_be_enabled()
        expect(navigation.get_by_role("link", name="Applications", exact=True)).to_be_visible()
        usable = time.perf_counter() - start
        expect(page.get_by_role("heading", name="Application queue")).to_be_visible(timeout=90000)
        expect(page.get_by_role("button", name=f"Unique opportunities {count}", exact=False)).to_be_visible()
        complete = time.perf_counter() - start
        startup = {key: requests[key] for key in ("/api/bootstrap", "/api/settings", "/api/overview")}

        navigation.get_by_role("link", name="Applications", exact=True).click()
        expect(page.locator("tbody tr")).to_have_count(30, timeout=30000)
        pagination = []
        for index in range(10):
            mark = time.perf_counter()
            offset, button = (30, "Next") if index % 2 == 0 else (0, "Previous")
            page.get_by_role("button", name=button, exact=True).click()
            expect(page.get_by_text(f"{offset + 1}–{offset + 30} of {count}", exact=True)).to_be_visible(timeout=30000)
            expect(page.locator("tbody tr")).to_have_count(30)
            pagination.append(time.perf_counter() - mark)

        page.locator("tbody").get_by_role("checkbox").first.check()
        page.get_by_role("button", name="Review batch execution").click()
        expect(page.get_by_role("dialog", name="Review exact batch actions").get_by_role(
            "button", name="Confirm external batch submissions")).to_be_disabled()
        assert not errors, errors
        version = chromium.version
        chromium.close()
    return {"initial_usable_ms": round(usable * 1000, 3), "complete_overview_visible_ms": round(complete * 1000, 3),
            "startup_requests": startup, "warm_pagination_dom_ready": measurements(pagination),
            "exact_total": count, "batch_submit_without_approval_disabled": True, "browser_version": version}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = {}
    with tempfile.TemporaryDirectory(prefix="m112-chromium-") as directory:
        for count in (1600, 5000):
            source = args.directory / f"workload-{count}.sqlite3"
            replica = Path(directory) / f"{count}.sqlite3"
            with closing(sqlite3.connect(source)) as reader, closing(sqlite3.connect(replica)) as writer:
                reader.backup(writer)
            results[str(count)] = measure(replica, count)
            args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
            print(count, results[str(count)], flush=True)


if __name__ == "__main__":
    main()
