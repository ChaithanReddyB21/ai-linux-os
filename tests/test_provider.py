"""All calls use synthetic text, an injected transport or a mocked HTTPS connection."""
from dataclasses import replace
import json
from pathlib import Path
import ssl
import tempfile
import unittest
from unittest.mock import Mock, patch

from aios.provider import Plan, ProviderError, preview_plan, request_plan
from aios.usage import BudgetError, UsageLedger


def response():
    return {
        "modelVersion": "gemini-3.1-flash-lite",
        "usageMetadata": {
            "promptTokenCount": 100, "cachedContentTokenCount": 40,
            "candidatesTokenCount": 20, "thoughtsTokenCount": 10,
            "totalTokenCount": 130,
        },
        "candidates": [{
            "finishReason": "STOP",
            "content": {"role": "model", "parts": [{
                "text": json.dumps({"summary": "Review", "steps": ["Read the draft"]}),
            }]},
        }],
    }


def payload():
    return json.dumps(response()).encode()


class PlanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "usage.sqlite3"
        self.ledger = UsageLedger(self.db, api_enabled=True, token_limit=10_000_000,
                                  budget_micros=3_000_000)
        self.preview = preview_plan("call-1", "Private synthetic prompt")
        self.key = "mock-not-a-secret"
        self.transport = Mock(return_value=(200, payload()))
        tls = patch("aios.provider.HTTPSConnection")
        self.tls = tls.start()
        self.addCleanup(tls.stop)

    def request(self, **changes):
        options = dict(ledger=self.ledger, preview=self.preview, api_key=self.key,
                       approved_digest=self.preview.digest, transport=self.transport)
        options.update(changes)
        return request_plan(**options)

    def test_preview_local_only(self):
        self.assertEqual(self.preview.token_bound, 1_049_600)
        self.assertEqual(self.preview.max_micros, 263_680)
        self.assertNotIn(self.preview.prompt, repr(self.preview))
        self.assertFalse(self.db.exists())
        self.tls.assert_not_called()
        for prompt in ["", " ", "अ" * 3000, chr(0xdfff), None]:
            with self.assertRaises(ProviderError):
                preview_plan("call", prompt)
        with self.assertRaises(ProviderError):
            preview_plan("name@example.com", "task")

    def test_denied_and_stale_requests_make_no_connection_or_charge(self):
        for change in ({"approved_digest": ""}, {"approved_digest": "é"},
                       {"preview": replace(self.preview, prompt="changed")},
                       {"preview": replace(self.preview, call_id="call-2")},
                       {"api_key": ""}, {"api_key": "bad\r\nheader: value"}):
            with self.assertRaises(ProviderError):
                self.request(**change)
        with patch("aios.provider.time.time", return_value=self.preview.expires_at):
            with self.assertRaises(ProviderError):
                self.request()
        for limits in ({}, {"api_enabled": True, "token_limit": 2_000_000, "budget_micros": 1},
                       {"api_enabled": True, "token_limit": 5, "budget_micros": 1_000_000}):
            with self.assertRaises(BudgetError):
                self.request(ledger=UsageLedger(self.db, **limits))
        self.transport.assert_not_called()
        self.assertEqual(self.ledger.pending(), [])

    def test_dispatch_claim_precedes_post_and_counts_all_tokens(self):
        def observe(body, key, timeout):
            row = self.ledger.receipt("call-1")
            self.assertEqual(row["state"], "unknown")
            self.assertEqual(row["reserved_micros"], self.preview.max_micros)
            self.assertEqual(body, self.preview.body)
            self.assertEqual(key, self.key)
            self.assertEqual(timeout, 20)
            self.assertNotIn(self.key.encode(), body)
            self.assertNotIn(b"call-1", body)
            req = json.loads(body)
            self.assertEqual(req["contents"][0]["parts"][0]["text"], self.preview.prompt)
            self.assertNotIn("tools", req)
            self.assertEqual(req["generationConfig"]["responseFormat"]["text"]["mimeType"],
                             "APPLICATION_JSON")
            return 200, payload()
        self.transport.side_effect = observe
        result = self.request()
        self.assertEqual(result, Plan("Review", ("Read the draft",)))
        row = self.ledger.receipt("call-1")
        self.assertEqual(row["state"], "settled")
        self.assertEqual(row["cached_input_tokens"], 40)
        self.assertEqual(row["input_tokens"], 100)
        self.assertEqual(row["output_tokens"], 30)
        self.assertEqual(row["computed_micros"], 61)
        self.assertIsNone(row["reported_micros"])
        self.assertEqual(row["model"], self.preview.model)
        for value in [self.key, self.preview.prompt, result.steps[0]]:
            self.assertNotIn(value.encode(), self.db.read_bytes())
        with self.assertRaises(BudgetError):
            self.request()
        self.transport.assert_called_once()

    def test_direct_tls_no_redirects(self):
        connection = self.tls.return_value
        reply = connection.getresponse.return_value
        reply.status = 307
        with self.assertRaisesRegex(ProviderError, "unknown"):
            request_plan(self.ledger, self.preview, api_key=self.key,
                         approved_digest=self.preview.digest)
        self.tls.assert_called_once()
        self.assertEqual(self.tls.call_args.args, ("generativelanguage.googleapis.com", 443))
        context = self.tls.call_args.kwargs["context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        connection.request.assert_called_once_with(
            "POST", "/v1beta/models/gemini-3.1-flash-lite:generateContent",
            self.preview.body, {"Content-Type": "application/json", "x-goog-api-key": self.key})
        self.assertEqual(self.ledger.summary()["unknown_calls"], 1)
        reply.read.assert_not_called()
        connection.close.assert_called_once()

    def test_bounded_json_read(self):
        reply = self.tls.return_value.getresponse.return_value
        reply.status = 200
        reply.headers.get_content_type.return_value = "application/json"
        reply.length = None
        reply.read.return_value = payload()
        plan = request_plan(self.ledger, self.preview, api_key=self.key,
                            approved_digest=self.preview.digest)
        reply.read.assert_called_once_with(65537)
        self.assertEqual(plan.steps, ("Read the draft",))

    def test_timeout_redacted_and_not_retried_after_restart(self):
        self.transport.side_effect = TimeoutError(self.key + self.preview.prompt)
        with self.assertRaisesRegex(ProviderError, "unknown") as err:
            self.request()
        self.assertIsNone(err.exception.__context__)
        self.assertNotIn(self.key, str(err.exception))
        self.assertNotIn(self.preview.prompt, str(err.exception))
        self.assertEqual(self.ledger.summary()["held_micros"], self.preview.max_micros)
        with self.assertRaises(BudgetError):
            self.request(ledger=replace(self.ledger))
        self.transport.assert_called_once()

    def test_uncertain_receipts_stay_held(self):
        for patch_usage in [{"totalTokenCount": 129}, {"cachedContentTokenCount": 101},
                            {"thoughtsTokenCount": -1}, {"candidatesTokenCount": True},
                            {"promptTokenCount": None}, {"toolUsePromptTokenCount": 1}]:
            with self.subTest(meter=patch_usage):
                reply = response()
                reply["usageMetadata"].update(patch_usage)
                self.transport.return_value = (200, json.dumps(reply).encode())
                self._assert_unconfirmed()

    def _assert_unconfirmed(self):
        with self.assertRaisesRegex(ProviderError, "unknown"):
            self.request()
        self.assertEqual(self.ledger.receipt(self.preview.call_id)["state"], "unknown")
        self.preview = preview_plan(f"call-{self.transport.call_count+1}", "Task")

    def test_unknown_envelopes_are_not_treated_as_free(self):
        for status, raw in [(200, b'{"usageMetadata":{}}'), (502, payload()),
                            (200, b'{"a":1,"a":1}'), (200, b"x" * 65537),
                            (200, payload().replace(b"flash-lite", b"other"))]:
            with self.subTest(status=status, size=len(raw)):
                self.transport.return_value = (status, raw)
                self._assert_unconfirmed()

    def test_known_cost_counted_even_when_proposal_rejected(self):
        for i, bad in enumerate([
            {"summary": "ok", "steps": [], "command": "unexpected"},
            {"summary": "ok", "steps": [{"shell": "unexpected"}]},
            {"summary": "ok", "steps": ["x" * 241]},
            {"summary": "ok", "steps": ["a\nb"]},
            {"summary": "ok", "steps": []},
            {"summary": "ok", "steps": ["item"] * 7},
        ]):
            with self.subTest(index=i):
                self.preview = preview_plan(f"bad-{i}", "Task")
                reply = response()
                reply["candidates"][0]["content"]["parts"][0]["text"] = json.dumps(bad)
                self.transport.return_value = (200, json.dumps(reply).encode())
                with self.assertRaisesRegex(ProviderError, "usage recorded"):
                    self.request()
                self.assertEqual(self.ledger.receipt(f"bad-{i}")["state"], "settled")
        self.assertEqual(self.ledger.summary()["spent_micros"], 6 * 61)

    def test_partial_or_tool_outputs_never_return_plans(self):
        for i, mutation in enumerate(["truncated", "tool", "duplicate"]):
            with self.subTest(case=mutation):
                self.preview = preview_plan(f"reject-{i}", "Task")
                reply = response()
                c = reply["candidates"][0]
                if mutation == "truncated":
                    c["finishReason"] = "MAX_TOKENS"
                if mutation == "tool":
                    c["content"]["parts"][0]["functionCall"] = {"name": "unexpected"}
                if mutation == "duplicate":
                    c["content"]["parts"][0]["text"] = '{"summary":"a","steps":[],"steps":["x"]}'
                self.transport.return_value = (200, json.dumps(reply).encode())
                with self.assertRaisesRegex(ProviderError, "usage recorded"):
                    self.request()
                self.assertEqual(self.ledger.receipt(f"reject-{i}")["state"], "settled")

    def test_late_output_is_billed_but_not_returned(self):
        with patch("aios.provider.time.monotonic", side_effect=[5, 26]):
            with self.assertRaisesRegex(ProviderError, "Late result"):
                self.request()
        self.assertEqual(self.ledger.receipt("call-1")["latency_ms"], 21_000)
        self.assertEqual(self.ledger.summary()["spent_micros"], 61)


if __name__ == "__main__":
    unittest.main()
