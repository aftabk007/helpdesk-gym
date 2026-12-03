import io
import json
import os
import tempfile
import unittest
import urllib.error

from hdgym.gemini import ApiError, Budget, BudgetExhausted, DailyQuota, GeminiClient, load_api_key
from hdgym.desk import TOOLS

FAKE_KEY = "test-key-not-real-123"


class FakeResp:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    """Plays back a list of (status, body). Records every request."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        status, body = self.script.pop(0)
        if status == 200:
            return FakeResp(body)
        raise urllib.error.HTTPError(req.full_url, status, "err", {}, io.BytesIO(json.dumps(body).encode()))


OK = {"candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": "finish", "args": {}}}]}}]}


class GeminiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.budget_path = os.path.join(self.tmp, "budget.json")
        self.sleeps = []

    def client(self, script, cap=100):
        opener = FakeOpener(script)
        c = GeminiClient(FAKE_KEY, Budget(self.budget_path, cap=cap), opener=opener,
                         sleep=self.sleeps.append, clock=lambda: 0.0, min_interval=0)
        return c, opener

    def test_budget_persists_and_refuses_over_cap(self):
        b = Budget(self.budget_path, cap=2)
        b.take("a")
        b2 = Budget(self.budget_path, cap=2)        # a new process sees the saved count
        self.assertEqual(b2.used, 1)
        b2.take("b")
        with self.assertRaises(BudgetExhausted):
            b2.take("c")
        self.assertEqual(Budget(self.budget_path, cap=2).used, 2)

    def test_session_limit(self):
        b = Budget(self.budget_path, cap=100, session_limit=1)
        b.take()
        self.assertEqual(b.remaining(), 0)
        with self.assertRaises(BudgetExhausted):
            b.take()

    def test_429_backs_off_and_every_attempt_counts(self):
        c, opener = self.client([(429, {"error": {"message": "slow down"}}), (200, OK)])
        out = c.generate("sys", [], TOOLS)
        self.assertEqual(out, OK)
        self.assertEqual(self.sleeps, [20])
        self.assertEqual(c.budget.used, 2)
        self.assertEqual([e["status"] for e in c.budget.data["log"]], [429, 200])

    def test_daily_quota_stops_without_retry(self):
        c, _ = self.client([(429, {"error": {"message": "Quota exceeded: GenerateRequestsPerDayPerProjectPerModel"}})])
        with self.assertRaises(DailyQuota):
            c.generate("sys", [], TOOLS)
        self.assertEqual(c.budget.used, 1)
        self.assertEqual(self.sleeps, [])

    def test_bad_request_is_not_retried(self):
        c, _ = self.client([(400, {"error": {"message": "Invalid JSON payload"}})])
        with self.assertRaises(ApiError) as ctx:
            c.generate("sys", [], TOOLS)
        self.assertIn("Invalid JSON", str(ctx.exception))
        self.assertEqual(c.budget.used, 1)

    def test_gives_up_after_three_retries(self):
        c, _ = self.client([(503, {})] * 4)
        with self.assertRaises(ApiError):
            c.generate("sys", [], TOOLS)
        self.assertEqual(self.sleeps, [20, 40, 60])
        self.assertEqual(c.budget.used, 4)

    def test_budget_checked_before_sending(self):
        c, opener = self.client([(200, OK)], cap=0)
        with self.assertRaises(BudgetExhausted):
            c.generate("sys", [], TOOLS)
        self.assertEqual(opener.requests, [])

    def test_key_in_header_not_url_and_body_shape(self):
        c, opener = self.client([(200, OK)])
        c.generate("system text", [{"role": "user", "parts": [{"text": "hi"}]}], TOOLS)
        req = opener.requests[0]
        self.assertNotIn(FAKE_KEY, req.full_url)
        self.assertEqual(req.get_header("X-goog-api-key"), FAKE_KEY)
        body = json.loads(req.data.decode())
        self.assertEqual(body["toolConfig"]["functionCallingConfig"]["mode"], "ANY")
        self.assertEqual(body["generationConfig"]["thinkingConfig"]["thinkingLevel"], "low")
        names = [d["name"] for d in body["tools"][0]["functionDeclarations"]]
        self.assertIn("bulk_update", names)
        self.assertNotIn(FAKE_KEY, repr(c))
        with open(self.budget_path) as f:
            self.assertNotIn(FAKE_KEY, f.read())

    def test_load_api_key_from_file(self):
        p = os.path.join(self.tmp, ".env")
        with open(p, "w") as f:
            f.write("OTHER=1\nGEMINI_API_KEY=abc123\n")
        self.assertEqual(load_api_key(p), "abc123")


if __name__ == "__main__":
    unittest.main()
