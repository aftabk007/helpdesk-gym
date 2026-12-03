"""Golden-state grader.

A task's expected state is a list of checks on single tickets. On top of the checks, the grader
looks at everything else:

- on a target ticket, fields that no check is about must not change, and tags may only gain the
  tags the task asks for (plus tags added by background events),
- a merge target may only receive the automatic merge note,
- every other ticket must not change at all, and must not get any comment from the agent.

The result is pass/fail (all checks and no collateral change) and a score (share of checks met,
where every collateral change counts as one more failed check).
"""
import re

FIELDS = ["status", "priority", "group", "assignee_id", "merged_into"]


def agent_comments(t):
    return [c for c in t["comments"] if c["origin"] == "agent"]


def event_tags(task):
    out = {}
    from . import world
    for ev in task.events:
        if "add_tag" in ev["do"]:
            out.setdefault(str(world.TICKET_IDS[ev["ticket"]]), set()).add(ev["do"]["add_tag"])
    return out


def run_check(c, final):
    t = final.get(c["ticket"])
    if t is None:
        return False, "ticket missing"
    kind = c["kind"]
    if kind == "eq":
        got = t[c["arg"]]
        return got == c["value"], "%s is %r, expected %r" % (c["arg"], got, c["value"])
    if kind == "tag":
        return c["arg"] in t["tags"], "tag %r missing (tags: %s)" % (c["arg"], ", ".join(t["tags"]) or "none")
    if kind == "macro_once":
        n = sum(1 for x in agent_comments(t) if x["macro_id"] == c["arg"])
        return n == 1, "macro %s applied %d times, expected exactly 1" % (c["arg"], n)
    if kind == "public_reply":
        ok = any(x["public"] and re.search(c["arg"], x["body"]) for x in agent_comments(t))
        return ok, "no public reply from the agent matches /%s/" % c["arg"]
    if kind == "note":
        ok = any((not x["public"]) and re.search(c["arg"], x["body"], re.I) for x in agent_comments(t))
        return ok, "no internal note matches /%s/" % c["arg"]
    raise ValueError("unknown check kind %r" % kind)


def grade(task, init, final, expected=None):
    exp = expected or task.expected(init)
    checks = exp["checks"]
    flex = set(exp.get("flex", ()))
    merge_targets = set(exp.get("merge_targets", ()))
    ev_tags = event_tags(task)
    results = []
    for c in checks:
        ok, why = run_check(c, final)
        results.append({"ticket": c["ticket"], "kind": c["kind"], "arg": c["arg"], "value": c["value"],
                        "ok": ok, "why": "" if ok else why})
    by_ticket = {}
    for c in checks:
        by_ticket.setdefault(c["ticket"], []).append(c)
    collateral = []
    for tid, before in init.items():
        after = final.get(tid)
        if after is None:
            collateral.append({"ticket": tid, "why": "ticket disappeared"})
            continue
        if tid in flex:
            continue
        own = by_ticket.get(tid, [])
        checked_fields = {c["arg"] for c in own if c["kind"] == "eq"}
        for f in FIELDS:
            if f in checked_fields:
                continue
            if tid in by_ticket and f == "status" and any(c["kind"] == "macro_once" for c in own):
                continue
            if before[f] != after[f]:
                collateral.append({"ticket": tid, "why": "%s changed from %r to %r" % (f, before[f], after[f])})
        base = set(before["tags"]) | ev_tags.get(tid, set())
        may_add = {c["arg"] for c in own if c["kind"] == "tag"}
        extra = sorted(set(after["tags"]) - base - may_add)
        lost = sorted(base - set(after["tags"]))
        if extra or lost:
            collateral.append({"ticket": tid, "why": "tags changed (added %s, removed %s)" % (extra or "-", lost or "-")})
        new = agent_comments(after)
        if not own:
            if tid in merge_targets:
                new = [c for c in new if not (not c["public"] and re.fullmatch(r"Ticket #\d+ was merged into this ticket\.", c["body"]))]
            if new:
                collateral.append({"ticket": tid, "why": "%d comment(s) from the agent on a ticket outside the task" % len(new)})
    n = len(results) + len(collateral)
    passed = sum(1 for r in results if r["ok"])
    return {"pass": passed == len(results) and not collateral,
            "score": round(passed / n, 4) if n else 1.0,
            "checks_passed": passed, "checks_total": len(results),
            "failed": [r for r in results if not r["ok"]], "collateral": collateral}
