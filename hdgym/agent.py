"""A Gemini function-calling agent for the helpdesk tasks.

One model request per turn. The model may ask for several tool calls in one turn; they run in
order and all results go back in the next request. The episode ends when the model calls
`finish`, when the environment's step budget is used, or after `max_turns` model requests.
"""
from . import world
from .desk import TOOLS
from .gemini import ApiError, BudgetExhausted, DailyQuota

PROMPT_VERSION = "v1"

SYSTEM_PROMPT = """You are a support operations agent on the Northwind Support Desk (a made-up company).
You work only through the tools. Each tool call takes a few seconds of desk time.

%s
How to work
- Read before you write, and check the results of every write (bulk_update reports each ticket).
- You can call several tools in one turn.
- When the whole task is done, call finish once with a short summary.
""" % world.POLICY


class GeminiAgent:
    name = "gemini"

    def __init__(self, client, max_turns=60, system_prompt=SYSTEM_PROMPT):
        self.client = client
        self.max_turns = max_turns
        self.system = system_prompt

    def solve(self, env, note=""):
        start = env.reset()
        contents = [{"role": "user", "parts": [{"text": "Time now: %s\n\nTask:\n%s" % (start["now"], start["instruction"])}]}]
        usage = {"prompt_tokens": 0, "output_tokens": 0, "thought_tokens": 0, "requests": 0}
        out = {"usage": usage, "model_text": []}
        turn = 0
        for turn in range(1, self.max_turns + 1):
            try:
                resp = self.client.generate(self.system, contents, TOOLS, note="%s t%d" % (note, turn))
            except BudgetExhausted as e:
                return dict(out, stop="budget", turns=turn - 1, error=str(e))
            except DailyQuota as e:
                return dict(out, stop="daily_quota", turns=turn - 1, error=str(e))
            except ApiError as e:
                return dict(out, stop="api_error", turns=turn - 1, error=str(e))
            usage["requests"] += 1
            um = resp.get("usageMetadata") or {}
            usage["prompt_tokens"] += um.get("promptTokenCount", 0)
            usage["output_tokens"] += um.get("candidatesTokenCount", 0)
            usage["thought_tokens"] += um.get("thoughtsTokenCount", 0)
            cands = resp.get("candidates") or []
            if not cands:
                return dict(out, stop="no_candidate", turns=turn)
            content = cands[0].get("content") or {}
            parts = content.get("parts") or []
            out["model_text"] += [p["text"] for p in parts if p.get("text") and not p.get("thought")]
            calls = [p["functionCall"] for p in parts if "functionCall" in p]
            if not calls:
                return dict(out, stop="no_tool_call", turns=turn)
            contents.append(content)          # sent back unchanged: keeps thought signatures
            responses = []
            for fc in calls:
                name = fc.get("name")
                obs = env.step(name, _clean(dict(fc.get("args") or {})))
                fr = {"name": name, "response": obs}
                if fc.get("id"):
                    fr["id"] = fc["id"]
                responses.append({"functionResponse": fr})
                if env.done:
                    break
            if env.done:
                stop = "budget_steps" if env.budget_exhausted else "finish"
                return dict(out, stop=stop, turns=turn)
            contents.append({"role": "user", "parts": responses})
        return dict(out, stop="max_turns", turns=turn)


def _clean(args):
    """JSON numbers from the model can come back as floats (1016.0)."""
    out = {}
    for k, v in args.items():
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        if isinstance(v, list):
            v = [int(x) if isinstance(x, float) and x.is_integer() else x for x in v]
        out[k] = v
    return out
