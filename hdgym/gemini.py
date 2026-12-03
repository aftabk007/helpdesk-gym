"""Gemini REST client (urllib only) with a hard request budget.

Every HTTP attempt counts, including retries after a 429. The count is saved to a
JSON file before each request is sent, so it survives crashes and restarts. When the
count reaches the cap, no more requests are sent.

The API key goes in the x-goog-api-key header. It is never put in the URL, printed,
or written to any file by this code.
"""
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models/"
DEFAULT_MODEL = "gemini-3.5-flash-lite"


class BudgetExhausted(Exception):
    pass


class DailyQuota(Exception):
    pass


class ApiError(Exception):
    pass


class Budget:
    """A request counter saved in a JSON file. take() before every HTTP request."""

    def __init__(self, path, cap=100, session_limit=None):
        self.path = path
        self.cap = cap
        self.session_limit = session_limit   # optional lower limit for this process only
        self.session_used = 0
        self.data = {"cap": cap, "used": 0, "log": []}
        if os.path.exists(path):
            with open(path) as f:
                self.data = json.load(f)
        self.data["cap"] = cap

    @property
    def used(self):
        return self.data["used"]

    def remaining(self):
        left = max(0, self.cap - self.data["used"])
        if self.session_limit is not None:
            left = min(left, max(0, self.session_limit - self.session_used))
        return left

    def take(self, note=""):
        if self.data["used"] >= self.cap:
            raise BudgetExhausted("request budget used up (%d of %d)" % (self.data["used"], self.cap))
        if self.session_limit is not None and self.session_used >= self.session_limit:
            raise BudgetExhausted("limit for this run reached (%d requests)" % self.session_limit)
        self.data["used"] += 1
        self.session_used += 1
        self.data["log"].append({"n": self.data["used"], "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                 "note": note, "status": None})
        self._save()
        return self.data["used"]

    def mark(self, status):
        """Write the HTTP status of the last request."""
        if self.data["log"]:
            self.data["log"][-1]["status"] = status
            self._save()

    def _save(self):
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.data, f, indent=1)
        os.replace(tmp, self.path)


def load_api_key(env_file=None):
    """GEMINI_API_KEY from the environment, or from a KEY=value file."""
    if env_file:
        with open(env_file) as f:
            for line in f:
                line = line.strip()
                if line.startswith("GEMINI_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
        raise ApiError("GEMINI_API_KEY not found in %s" % env_file)
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise ApiError("set GEMINI_API_KEY or pass --env-file")
    return key


def to_function_declarations(tools):
    """MCP-style tool list -> Gemini functionDeclarations."""
    out = []
    for t in tools:
        params = dict(t["inputSchema"])
        out.append({"name": t["name"], "description": t["description"], "parameters": params})
    return out


class GeminiClient:
    def __init__(self, api_key, budget, model=DEFAULT_MODEL, thinking="low", min_interval=6.0,
                 backoff=(20, 40, 60), opener=None, sleep=time.sleep, clock=time.monotonic, timeout=90):
        self._key = api_key
        self.budget = budget
        self.model = model
        self.thinking = thinking
        self.min_interval = min_interval
        self.backoff = list(backoff)
        self.opener = opener or urllib.request.urlopen
        self.sleep = sleep
        self.clock = clock
        self.timeout = timeout
        self._last = None
        self.stats = {"requests": 0, "http_429": 0, "http_5xx": 0}

    def __repr__(self):  # never show the key
        return "GeminiClient(model=%r)" % self.model

    def build_body(self, system, contents, tools):
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "tools": [{"functionDeclarations": to_function_declarations(tools)}],
            "toolConfig": {"functionCallingConfig": {"mode": "ANY"}},
        }
        if self.thinking:
            body["generationConfig"] = {"thinkingConfig": {"thinkingLevel": self.thinking}}
        return body

    def _pace(self):
        if self._last is not None and self.min_interval > 0:
            wait = self.min_interval - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
        self._last = self.clock()

    def generate(self, system, contents, tools, note=""):
        data = json.dumps(self.build_body(system, contents, tools)).encode()
        url = API_ROOT + self.model + ":generateContent"
        retries = 0
        while True:
            self.budget.take(note)          # raises BudgetExhausted before sending
            self._pace()
            self.stats["requests"] += 1
            req = urllib.request.Request(url, data=data, method="POST", headers={
                "Content-Type": "application/json", "x-goog-api-key": self._key})
            try:
                with self.opener(req, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read().decode())
                self.budget.mark(200)
                return payload
            except urllib.error.HTTPError as e:
                status = e.code
                text = ""
                try:
                    text = e.read().decode(errors="replace")
                except Exception:
                    pass
                self.budget.mark(status)
                if status == 429:
                    self.stats["http_429"] += 1
                    if "PerDay" in text or "per day" in text.lower():
                        raise DailyQuota("daily quota reached (HTTP 429)")
                elif status >= 500:
                    self.stats["http_5xx"] += 1
                else:
                    raise ApiError("HTTP %d: %s" % (status, _short(text)))
                if retries >= len(self.backoff):
                    raise ApiError("HTTP %d after %d retries" % (status, retries))
                self.sleep(self.backoff[retries])
                retries += 1
            except urllib.error.URLError as e:
                self.budget.mark("network")
                raise ApiError("network error: %s" % e.reason)


def _short(text, n=300):
    try:
        msg = json.loads(text)["error"]["message"]
    except Exception:
        msg = text
    return " ".join(str(msg).split())[:n]
