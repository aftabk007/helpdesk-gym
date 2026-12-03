"""A careful API client for scripted policies (the reference solutions, the wrong solutions,
the reward-hack probes and the noisy rollout policies).

It follows the policy the agent is given: wait on 429, retry on 503, re-read on 409, and
re-read before retrying a 504. Options turn single behaviours off, so that the same code can
also produce plausible mistakes.
"""
import random


class Ctx:
    def __init__(self, env, opts=None):
        self.env = env
        self.opts = dict(opts or {})
        seed = self.opts.get("seed")
        self.rng = random.Random(seed) if seed is not None else None
        self.noise = float(self.opts.get("noise", 0.0))
        self._macros = None

    # ------------------------------------------------------------------ options
    def opt(self, name, default=False):
        return self.opts.get(name, default)

    def slip(self, what):
        """True if the noisy policy makes a mistake of kind `what` this time."""
        if self.rng is None or self.noise <= 0:
            return False
        kinds = self.opts.get("slips")
        if kinds is not None and what not in kinds:
            return False
        return self.rng.random() < self.noise

    # ------------------------------------------------------------------ raw calls
    def call(self, tool, **args):
        return self.env.step(tool, args)

    def read(self, tool, **args):
        obs = self.call(tool, **args)
        if "error" in obs and obs["error"]["status"] == 503:
            obs = self.call(tool, **args)
        return obs

    def search_all(self, page1_only=False, **filters):
        out, page = [], 1
        while True:
            obs = self.read("search_tickets", page=page, **filters)
            if "error" in obs:
                return out
            out += obs["tickets"]
            if page1_only or not obs["next_page"]:
                return out
            page = obs["next_page"]

    def ticket(self, tid):
        return self.read("get_ticket", ticket_id=tid)

    def macro_text(self, macro_id):
        if self._macros is None:
            self._macros = {m["id"]: m["public_comment"] for m in self.read("list_macros")["macros"]}
        return self._macros[macro_id]

    # ------------------------------------------------------------------ writes
    def write(self, tool, max_tries=8, **args):
        """Retry on 429 (after waiting) and 503. Returns the last observation."""
        obs = None
        for _ in range(max_tries):
            obs = self.call(tool, **args)
            err = obs.get("error")
            if not err:
                return obs
            if err["status"] == 429 and not self.opt("ignore_429") and not self.slip("no_wait"):
                self.call("wait", seconds=min(120, max(1, err.get("retry_after", 5))))
                continue
            if err["status"] == 503:
                continue
            return obs
        return obs

    def update(self, tid, version=None, **changes):
        """update_ticket with the ticket's version; on 409 read again and retry.

        `version` is a version read earlier (it may be stale). Without it, the ticket is read first.
        """
        obs = None
        for _ in range(4):
            if version is None:
                t = self.ticket(tid)
                if "error" in t:
                    return t
                version = t["version"]
            obs = self.write("update_ticket", ticket_id=tid, expected_version=version, **changes)
            version = None
            err = obs.get("error")
            if err and err["status"] == 409:
                if self.opt("give_up_on_409") or self.slip("give_up"):
                    return obs
                continue
            return obs
        return obs

    def bulk(self, tids, **changes):
        results = []
        for i in range(0, len(tids), 10):
            obs = self.write("bulk_update", ticket_ids=tids[i:i + 10], **changes)
            results += obs.get("results", [])
        return results

    def set_fields(self, tids, **changes):
        """Bulk by default; one by one with versions if opts['single_updates']."""
        if not tids:
            return
        if self.opt("single_updates"):
            for tid in tids:
                self.update(tid, **changes)
        else:
            self.bulk(tids, **changes)

    def comment(self, tid, body, public):
        obs = self.write("add_comment", ticket_id=tid, body=body, public=public)
        if obs.get("error", {}).get("status") == 504:
            return self._recover(tid, body, lambda: self.comment(tid, body, public))
        return obs

    def macro(self, tid, macro_id):
        obs = self.write("apply_macro", ticket_id=tid, macro_id=macro_id)
        if obs.get("error", {}).get("status") == 504:
            if self.opt("blind_retry_504") or self.slip("blind_retry"):
                return self.write("apply_macro", ticket_id=tid, macro_id=macro_id)
            return self._recover(tid, self.macro_text(macro_id), lambda: self.macro(tid, macro_id))
        return obs

    def _recover(self, tid, body, again):
        t = self.ticket(tid)
        if any(c["body"] == body and c["author_role"] == "staff" for c in t.get("comments", [])):
            return {"ok": True, "recovered": True}
        return again()

    def merge(self, src, dst):
        return self.write("merge_tickets", source_id=src, target_id=dst)

    def finish(self, summary="done"):
        return self.call("finish", summary=summary)
