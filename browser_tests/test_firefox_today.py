"""Run from repository root: python -m unittest discover -s browser_tests -p test_firefox_today.py."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from playwright.sync_api import sync_playwright
from aios.service import LocalService
from aios.workbench import make_server


class FirefoxToday(unittest.TestCase):
    def test_complete_reopen(self):
        ui = Path(__file__).resolve().parents[1] / "ui"
        with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
            state = Path(temp)
            service = LocalService(state)
            target, control = [service.routines.add_today(t)["id"] for t in ("Target", "Control")]

            def rows():
                with closing(sqlite3.connect((state / "routines.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
                    return dict(db.execute("SELECT id, completed_at FROM routine_entry"))

            with make_server(ui, service.project_status, command=service.command) as server:
                origin = f"http://127.0.0.1:{server.server_port}"
                posts = []

                class Observe(server.RequestHandlerClass):
                    def do_POST(self):
                        posts.append((self.path, self.headers.get_all("Origin")))
                        super().do_POST()

                server.RequestHandlerClass = Observe
                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    browser = pw.firefox.launch(headless=True)
                    page = browser.new_page(service_workers="block")
                    page.set_default_timeout(8000)
                    doc = page.goto(origin + "/#today")
                    self.assertEqual(doc.header_value("referrer-policy"), "no-referrer")
                    self.assertEqual(rows(), {target: None, control: None})
                    for i, (action, after) in enumerate([("Complete", "Reopen"), ("Reopen", "Complete")], 1):
                        with page.expect_response(lambda r: r.url == origin + "/api/command" and r.request.method == "POST") as result:
                            page.get_by_role("button", name=action + ": Target", exact=True).click()
                        self.assertEqual(posts, [("/api/command", [origin])] * i)
                        self.assertEqual(result.value.status, 200)
                        page.get_by_role("button", name=after + ": Target", exact=True).wait_for()
                        saved = rows()
                        self.assertEqual(set(saved), {target, control})
                        self.assertIsNone(saved[control])
                        self.assertEqual(saved[target] is not None, action == "Complete")
                    browser.close()
                finally:
                    server.shutdown()
                    worker.join(2)
