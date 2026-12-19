"""Opt-in real browser on loopback: DUSK_TEST_BRIEF_CHROMIUM=/path/to/chromium."""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from aios.service import LocalService
from aios.workbench import make_server

BROWSER = os.environ.get("DUSK_TEST_BRIEF_CHROMIUM")
AT = datetime(2026, 12, 19, 2, 30, tzinfo=UTC)  # 08:00 Kolkata; previous day in Los Angeles.
ROOT = Path(__file__).resolve().parents[1]


def populate(service):
    store = service.routines
    old = AT - timedelta(days=1)
    # Midnight Kolkata boundary: 18:29Z is yesterday; 18:30Z is today.
    store.add_today("Earlier unfinished task", now=AT.replace(day=18,hour=18,minute=29))
    store.add_today("Just after midnight", now=AT.replace(day=18,hour=18,minute=30))
    done = store.add_today("Finished task", now=old)
    store.complete(done["id"], now=AT)
    store.add("Next morning", "00:00", now=AT)
    store.add("At dinner", "19:00", now=AT)
    store.add("Soon <not markup>", "03:00", tz="UTC", now=AT)
    store.add("Due now", "08:00", now=AT)
    store.add("Undelivered yesterday", "10:00", now=old)
    row = store.add("Paused should stay hidden", "09:00", now=AT)
    store.pause(row["id"])


@unittest.skipUnless(shutil.which("node"), "Node.js required for DOM check")
class TodayBriefOfflineTest(unittest.TestCase):
    def test_service_projection_and_agenda_render(self):
        with tempfile.TemporaryDirectory() as temp:
            service = LocalService(Path(temp))
            populate(service)
            with patch('aios.routines._utc', side_effect=lambda v: AT if v is None else v.astimezone(UTC)):
                status = service.project_status()
                service.command({"command":"complete-today","id":1,"done":True})
                after = service.project_status()
            result = subprocess.run(
                [shutil.which("node"), ROOT / "tests" / "today_brief_dom.cjs"],
                input=json.dumps({"now":AT.isoformat(),"status":status,"after":after}),
                capture_output=True,text=True,timeout=15,
                env={**os.environ,"TZ":"America/Los_Angeles"})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(),"PASS TODAY_BRIEF_LOCAL_DATA_RENDER")


@unittest.skipUnless(BROWSER, "set DUSK_TEST_BRIEF_CHROMIUM to run browser proof")
class TodayBriefBrowserTest(unittest.TestCase):
    def test_brief_from_real_local_rows(self):
        from playwright.sync_api import sync_playwright, expect
        with tempfile.TemporaryDirectory() as temp:
            service = LocalService(Path(temp))
            populate(service)
            # Only the date/time is controlled; all projections, commands, state
            # and actual HTTP endpoints use the production LocalService/SQLite.
            with patch('aios.routines._utc', side_effect=lambda v: AT if v is None else v.astimezone(UTC)):
                with make_server(ROOT / "ui", service.project_status, command=service.command) as server:
                    worker = threading.Thread(target=server.serve_forever,daemon=True)
                    worker.start()
                    try:
                        with sync_playwright() as pw:
                            browser = pw.chromium.launch(executable_path=BROWSER,headless=True)
                            try:
                                page = browser.new_page(timezone_id="America/Los_Angeles")
                                page.clock.set_fixed_time(AT)
                                requests = []
                                page.on("request",lambda req: requests.append((req.method,req.url)))
                                url = f"http://127.0.0.1:{server.server_port}"
                                page.goto(url+"/#today")
                                brief = page.locator("section").filter(has=page.get_by_role("heading",name="Daily brief"))
                                expect(brief).to_contain_text("2 open tasks · 1 carried over · 1 completed.")
                                expect(brief).to_contain_text("Times in Asia/Kolkata")
                                expect(brief.locator("ol li time")).to_have_text(["08:00","08:30","19:00"])
                                expect(brief.locator("ol .brief-title")).to_have_text(["Due now","Soon <not markup>","At dinner"])
                                expect(brief.locator("ol li small")).to_have_text(["Due at last refresh; not yet posted"])
                                expect(brief).to_contain_text("Next after today: Next morning")
                                expect(brief).to_contain_text("1 earlier reminder is still due at last refresh.")
                                expect(brief).not_to_contain_text("Paused should stay hidden")
                                self.assertTrue(all(method == "GET" and target.startswith(url+"/") for method,target in requests))
                                service.command({"command":"complete-today","id":1,"done":True})
                                page.get_by_role("button",name="Refresh").click()
                                expect(brief).to_contain_text("1 open task · 2 completed.")
                                expect(brief).not_to_contain_text("carried over")
                                brief.get_by_role("link",name="Manage routines").focus()
                                page.keyboard.press("Enter")
                                expect(page.get_by_role("heading",name="Routines",exact=True)).to_be_visible()
                            finally:
                                browser.close()
                    finally:
                        server.shutdown()
                        worker.join(2)
