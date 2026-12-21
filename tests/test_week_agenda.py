"""Week projections use actual scheduler semantics but never consume its cursor."""
import http.client
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path

from aios.routines import RoutineStore
from aios.service import project_week
from aios.workbench import make_server

ROOT = Path(__file__).resolve().parents[1]
AT = datetime.fromisoformat("2026-03-07T18:00:00+00:00")
BROWSER = os.environ.get("DUSK_TEST_WEEK_CHROMIUM")
TITLE = "Market, close; 東京 🪴\\night " * 6


class WeekTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = RoutineStore(Path(self.temp.name) / "routines.db")

    def test_spring_gap_timezone_and_no_mutation(self):
        self.store.add("Before/after gap", "02:30", tz="America/New_York", days=[5,6,0], now=AT)
        self.store.add("Tokyo Monday", "00:15", tz="Asia/Tokyo", days=[0], now=AT)
        self.store.add("Timed UTC", "18:15", tz="UTC", days=[5], now=AT)
        self.store.add("Fixed offset", "00:00", tz="+05:30", days=[6], now=AT)
        old = self.store.add("Paused", "09:00", now=AT)
        self.store.pause(old["id"])
        self.store.add("Already due", "23:00", now=datetime.fromisoformat("2026-03-06T00:00:00+00:00"))
        initial = self.store.path.read_bytes()
        w = project_week(self.store.path, now=AT)
        self.assertEqual(w["days"], [f"2026-03-{n:02}" for n in range(7,14)])
        self.assertEqual(w["pending"], 1)
        self.assertEqual([e["day"]+" "+e["clock"] for e in w["events"] if e["title"] == "Before/after gap"],
                         ["2026-03-09 12:00"])  # nonexistent NY Sun 02:30 skipped
        self.assertEqual([e["day"]+" "+e["clock"] for e in w["events"] if e["title"] == "Tokyo Monday"],
                         ["2026-03-08 20:45"])
        self.assertEqual([e["day"]+" "+e["clock"] for e in w["events"] if e["title"] == "Fixed offset"],
                         ["2026-03-08 00:00"])
        self.assertNotIn("Paused",{e["title"] for e in w["events"]})
        self.assertEqual(self.store.history(), [])
        self.assertEqual(self.store.path.read_bytes(), initial)
        self.assertEqual(w, project_week(self.store.path, now=AT))

    def test_fold_uses_first_occurrence_and_skipped_cursor_stays_skipped(self):
        now = datetime.fromisoformat("2026-10-31T06:00:00+00:00")
        self.store.add("Fall", "01:30", tz="America/New_York", days=[6], now=now)
        skip = self.store.add("Skipped", "14:00", tz="UTC", days=[6], now=now)
        self.store.skip(skip["id"], now=now, expected_next_at=skip["next_at"])
        w = project_week(self.store.path, now=now)
        self.assertEqual([e["utc"] for e in w["events"]], ["2026-11-01T05:30:00.000000Z"])
        self.assertEqual(self.store.history()[0]["status"], "skipped")

    def test_partial_data_preserves_healthy_rows_and_bounds_size(self):
        self.store.add("Healthy", "02:00", tz="UTC", now=AT)
        missing = self.store.add("Changed zone", "02:01", now=AT)
        with sqlite3.connect(self.store.path) as db:
            db.execute("UPDATE routine_schedule SET tz=? WHERE id=?", ("No/SuchZone", missing["id"]))
        w = project_week(self.store.path, now=AT)
        self.assertEqual(w["unknown"], 1)
        self.assertEqual({e["title"] for e in w["events"]}, {"Healthy"})
        for n in range(90):
            self.store.add("R"+str(n), "03:00", tz="UTC", now=AT)
        w = project_week(self.store.path, now=AT)
        self.assertEqual(len(w["events"]),512)
        self.assertGreater(w["omitted"],0)
        self.assertEqual(w["events"], sorted(w["events"],key=lambda e:(e["utc"],e["id"])))
        self.assertEqual(self.store.history(), [])

    def serve(self):
        server = make_server(ROOT / "ui", week=lambda: project_week(self.store.path, now=AT))
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        return server

    def test_real_http_is_read_only_and_host_scoped(self):
        self.store.add("due earlier", "23:00", now=datetime(2026,3,5,tzinfo=UTC))
        state = self.store.path.read_bytes()
        server=self.serve()
        conn=http.client.HTTPConnection(*server.server_address, timeout=3)
        self.addCleanup(conn.close)
        for path,code,headers in [("/api/week",200,{}),("/api/week",403,{"Host":"example.test"}),
                                  ("/api/week?span=all",404,{})]:
            conn.request("GET",path,headers=headers)
            response=conn.getresponse(); self.assertEqual(response.status,code)
            data=response.read()
            if code==200:
                self.assertEqual(response.getheader("Cache-Control"),"no-store")
                self.assertEqual(json.loads(data),project_week(self.store.path, now=AT))
        self.assertEqual(self.store.history(), [])
        self.assertEqual(self.store.path.read_bytes(), state)

    @unittest.skipUnless(shutil.which("node"), "Node.js required")
    def test_week_dom_and_calendar_bytes(self):
        self.store.add(TITLE, "23:45", now=AT)
        result=subprocess.run([shutil.which("node"),ROOT/"tests/week_agenda_dom.cjs"],
                              input=json.dumps(project_week(self.store.path, now=AT)),capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)

    @unittest.skipUnless(BROWSER,"set DUSK_TEST_WEEK_CHROMIUM for real browser")
    def test_browser_keyboard_navigation_cancel_and_download(self):
        from playwright.sync_api import sync_playwright, expect
        self.store.add(TITLE, "23:45", now=AT)
        initial=self.store.path.read_bytes()
        server=self.serve()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=BROWSER,headless=True)
            try:
                page=browser.new_page(timezone_id="America/Los_Angeles")
                requests=[]; downloads=[]
                page.on("request",lambda r: requests.append((r.method,r.url)))
                page.on("download",lambda d: downloads.append(d))
                base="http://127.0.0.1:"+str(server.server_port)
                page.goto(base)
                nav=page.get_by_role("navigation").get_by_role("link",name="Week",exact=True)
                nav.focus(); page.keyboard.press("Enter")
                expect(page.get_by_role("heading",name="Week",exact=True)).to_be_focused()
                expect(page.locator(".agenda-day")).to_have_count(7)
                expect(page.locator(".agenda-day ol li")).to_have_count(7)
                button=page.get_by_role("button",name="Export week…")
                button.click()
                expect(page.get_by_role("dialog")).to_be_visible()
                page.keyboard.press("Escape")
                self.assertFalse(downloads)
                button.click()
                with page.expect_download() as capture:
                    page.get_by_role("button",name="Download calendar file").click()
                download=capture.value
                self.assertEqual(download.suggested_filename,"Dusk-Week-2026-03-07.ics")
                self.assertEqual(Path(download.path()).read_bytes().count(b"BEGIN:VEVENT"),7)
                self.assertTrue(all(method=="GET" and (u.startswith(base+"/") or u.startswith("blob:"+base+"/"))
                                    for method,u in requests),requests)
                self.assertEqual(self.store.path.read_bytes(),initial)
            finally: browser.close()
