"""Actual unpacked Chromium capture through an isolated fixture tab and loopback app."""

import json
import os
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from hermes.axon_capture import EXTENSION_ID, pair, revoke
from hermes.nexus_services import NexusServices
from hermes.store import Store
from test_m10 import server

PAGE = "https://recruitment.example/post"
EXTENSION = Path(__file__).resolve().parents[1] / "extension"
SELECTED = "https://job-boards.greenhouse.io/fictional/jobs/321"
OTHER = "https://jobs.lever.co/fictional/ff22b9db-ade5-4bf6-b036-23a23c4b5b30"


@pytest.mark.skipif(not os.environ.get("HERMES_NEXUS_TEST_CHROMIUM"),
                    reason="Set HERMES_NEXUS_TEST_CHROMIUM to the Chrome for Testing binary")
def test_unpacked_browser_capture(tmp_path):
    service = NexusServices(Store(tmp_path / "extension.sqlite3"))
    with server(service, fixed_port=8765), sync_playwright() as browser:
        context = browser.chromium.launch_persistent_context(
            str(tmp_path / "chrome"), executable_path=os.environ["HERMES_NEXUS_TEST_CHROMIUM"],
            channel="chromium", headless=True, chromium_sandbox=True,
            args=["--disable-extensions-except=" + str(EXTENSION), "--load-extension=" + str(EXTENSION),
                  "--enable-unsafe-extension-debugging"],
        )
        try:
            page = context.pages[0]
            page.route(PAGE, lambda route: route.fulfill(content_type="text/html", body=f"""
                <article><div>Employer: Fictional Lab</div><div>Role: Systems Engineer</div>
                <a href="{SELECTED}">Apply · systems</a><br>
                <a href="{OTHER}">Apply · data</a>
                <div hidden>PRIVATE-HIDDEN <a href="https://example.org/private">Hidden link</a></div></article>
            """))
            page.goto(PAGE)
            browser_context = context.browser
            assert browser_context is not None
            cdp = browser_context.new_browser_cdp_session()
            targets = cdp.send("Target.getTargets", {"filter": [{"type": "tab"}, {"type": "page"}, {"type": "other"}]})["targetInfos"]
            target = next((row["targetId"] for row in targets if row["type"] == "tab" and row["url"] == PAGE), None)
            if target is None:
                target = next(row["targetId"] for row in targets if row["url"] == PAGE)
            cdp.send("Extensions.triggerAction", {"id": EXTENSION_ID, "targetId": target})
            popup_url = "chrome-extension://" + EXTENSION_ID + "/popup.html"
            popup_target = None
            for _ in range(30):
                popup_target = next((row["targetId"] for row in cdp.send("Target.getTargets")["targetInfos"] if row["url"] == popup_url), None)
                if popup_target:
                    break
                page.wait_for_timeout(100)
            assert popup_target, "Chromium did not create the unpacked action popup"
            session = cdp.send("Target.attachToTarget", {"targetId": popup_target, "flatten": False})["sessionId"]
            messages = {}

            def receive(event):
                response = json.loads(event["message"])
                if event["sessionId"] == session and "id" in response:
                    messages[response["id"]] = response

            cdp.on("Target.receivedMessageFromTarget", receive)
            index = 0

            def evaluate(script):
                nonlocal index
                index += 1
                cdp.send("Target.sendMessageToTarget", {"sessionId": session, "message": json.dumps({
                    "id": index, "method": "Runtime.evaluate", "params": {"expression": script, "returnByValue": True, "awaitPromise": True},
                })})
                for _ in range(40):
                    if index in messages:
                        break
                    page.wait_for_timeout(50)
                reply = messages[index]
                assert not reply.get("error") and not reply["result"].get("exceptionDetails"), reply
                return reply["result"]["result"].get("value")

            def wait_for(expression):
                for _ in range(30):
                    result = evaluate(expression)
                    if result:
                        return result
                    page.wait_for_timeout(100)
                pytest.fail(f"Popup condition did not become true: {expression}")

            wait_for("document.getElementById('main') !== null")
            entry = pair(service.store)
            evaluate("document.getElementById('token').value=" + json.dumps(entry["token"]) + "; document.getElementById('pair').requestSubmit()")
            wait_for("document.getElementById('status').textContent.includes('Token saved')")
            evaluate("document.getElementById('main').click()")
            confirmed = wait_for("document.querySelectorAll('#links input').length === 2 && document.getElementById('page').value")
            assert confirmed == PAGE
            assert "PRIVATE-HIDDEN" not in evaluate("document.getElementById('text').value")
            evaluate("document.querySelector('#links input').checked=true; document.getElementById('capture').requestSubmit()")
            wait_for("document.getElementById('status').textContent.includes('Staged 1')")
            [row] = service.axon.list()["items"]
            assert row["proposal"]["links"] == [SELECTED] and row["proposal"]["role"] == "Systems Engineer"
            assert not service.applicant.rows()
            revoke(service.store)
            evaluate("document.getElementById('capture').requestSubmit()")
            wait_for("document.getElementById('status').textContent.includes('expired')")
        finally:
            context.close()
