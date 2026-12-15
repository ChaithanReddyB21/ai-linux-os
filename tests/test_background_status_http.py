"""Synthetic loopback regression for the existing Workbench status route."""
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from aios.service import LocalService
from aios.workbench import make_server


class ReadOnlyStatusHTTP(unittest.TestCase):
    @contextmanager
    def serve(self, root, service=None, provider=None):
        options = {}
        if service is not None:
            options["status"] = service.project_status
            options["command"] = service.command
        if provider is not None:
            options["background_status"] = provider
        with make_server(root, **options) as server:
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                yield server.server_port
            finally:
                server.shutdown()
                t.join(timeout=3)
                self.assertFalse(t.is_alive())

    def request(self, port, method="GET", path="/api/status", *, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            c.request(method, path, body=body, headers=headers or {})
            r = c.getresponse()
            return r.status, dict(r.getheaders()), r.read()
        finally:
            c.close()

    def test_default_get_is_unavailable_without_any_status_probe(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
                "aios.background_routines.subprocess.run", side_effect=AssertionError) as forbidden:
            with self.serve(Path(tmp)) as port:
                code, headers, raw = self.request(port)
            self.assertEqual(code, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
            doc = json.loads(raw)
            self.assertEqual(doc["background_routines"], {"state":"unavailable"})
            self.assertNotIn("command_token", doc)
            forbidden.assert_not_called()

    def test_host_boundary_precedes_background_probe_even_duplicate_host(self):
        provider = Mock(return_value={"state":"on"})
        with tempfile.TemporaryDirectory() as tmp, self.serve(Path(tmp), provider=provider) as port:
            code, headers, body = self.request(port, headers={"Host":"untrusted.invalid"})
            self.assertEqual((code,headers["Cache-Control"],body),(403,"no-store",b"Loopback access only"))
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                c.putrequest("GET", "/api/status", skip_host=True)
                c.putheader("Host",f"127.0.0.1:{port}")
                c.putheader("Host",f"localhost:{port}")
                c.endheaders()
                result=c.getresponse()
                self.assertEqual(result.status,403)
                result.read()
            finally:
                c.close()
        provider.assert_not_called()

    def test_enum_only_including_failure_and_malformed_provider(self):
        provider = Mock(side_effect=[{"state":"on","private_path":"/private/fixture","error":"private exception"},
                                     {"state":"off"}, {"state":"<private markup>"},
                                     ["on"], OSError("Private socket")])
        with tempfile.TemporaryDirectory() as tmp, self.serve(Path(tmp), provider=provider) as port:
            for expected in ("on","off","unavailable","unavailable","unavailable"):
                code, headings, raw = self.request(port)
                self.assertEqual((code,headings["Cache-Control"]),(200,"no-store"))
                self.assertEqual(json.loads(raw)["background_routines"],{"state":expected})
                self.assertNotIn(b"private",raw.lower())

    def test_existing_post_still_requires_csrf_and_does_not_activate_background(self):
        provider = Mock(return_value={"state":"off"})
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            available=lambda name: name=="routines"
            with patch("aios.service._available",side_effect=available):
                app=LocalService(root/"ordinary-workbench-state")
            with self.serve(root, service=app, provider=provider) as port:
                first=json.loads(self.request(port)[2])
                self.assertEqual(first["background_routines"],{"state":"off"})
                self.assertEqual(first["today"],[])
                headers={"Content-Type":"application/json","Origin":f"http://127.0.0.1:{port}"}
                body=json.dumps({"command":"add-today","title":"Synthetic existing behavior"})
                self.assertEqual(self.request(port,"POST","/api/command",headers=headers,body=body)[0],403)
                headers["X-AIOS-CSRF"]=first["command_token"]
                ok, cache, data=self.request(port,"POST","/api/command",headers=headers,body=body)
                self.assertEqual((ok,cache["Cache-Control"]),(200,"no-store"))
                self.assertTrue(json.loads(data)["ok"])
                # There is neither a new endpoint nor a new command.
                probe=json.dumps({"command":"enable-background-routines"})
                self.assertEqual(self.request(port,"POST","/api/background-routines",headers=headers,body=probe)[0],404)
                self.assertEqual(self.request(port,"POST","/api/command",headers=headers,body=probe)[0],400)
                self.assertEqual(provider.call_count,1)
                last=json.loads(self.request(port)[2])
                self.assertEqual([task["title"] for task in last["today"]],["Synthetic existing behavior"])
                self.assertEqual(provider.call_count,2)
                self.assertFalse((app.state_dir/"background-routines.enabled").exists())
                # The local projection used by the status CLI still has no new field.
                self.assertNotIn("background_routines",app.project_status())


if __name__=="__main__":
    unittest.main()
