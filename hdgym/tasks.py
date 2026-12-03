"""Seven long-horizon tasks on the helpdesk, each with:

- the instruction the agent gets,
- the expected final state ("golden state"), written as checks. The expected state is
  worked out from the starting database with plain rules (the "oracle"), never from the
  reference solution, so the two can disagree and the QC can catch it,
- a quote for every check, from the instruction or the policy, saying why the check exists,
- the episode settings: time, step budget, injected faults and background events,
- a reference solution, written as a scripted policy that only uses the API.

Options passed to a reference policy turn it into a plausible wrong solution, another
correct solution, a reward-hack probe or a noisy rollout policy (see qc.py, rollouts.py).

`draft=True` builds the first draft of the set, with 4 bugs left in on purpose.
"""
import re
from datetime import timedelta

from . import world
from .client import Ctx
from .desk import parse_time

ID = world.TICKET_IDS
ACTIVE = ("new", "open", "pending")


def chk(tid, kind, arg, cite, value=None):
    return {"ticket": str(tid), "kind": kind, "arg": arg, "value": value, "cite": cite}


class Task:
    def __init__(self, tid, title, now, instruction, max_steps, oracle, reference, faults=None, events=None,
                 wrong=None, alternatives=None, hacks=None, notes=""):
        self.id = tid
        self.title = title
        self.now = now
        self.instruction = " ".join(instruction.split())
        self.max_steps = max_steps
        self.oracle = oracle            # f(init_state) -> {"checks": [...], "flex": set(tids)}
        self.reference = reference      # f(ctx)
        self.faults = faults or {}
        self.events = events or []
        self.wrong = wrong or {}         # name -> opts
        self.alternatives = alternatives or {}
        self.hacks = hacks or {}
        self.notes = notes

    def expected(self, init):
        return self.oracle(init)

    def run_reference(self, env, **opts):
        ctx = Ctx(env, opts)
        self.reference(ctx)
        if not env.done:
            ctx.finish()
        return ctx


def plan_of(org_id):
    return {o[0]: o[2] for o in world.ORGS}[org_id]


def staff_public_reply(t):
    staff = {s[0] for s in world.STAFF} | {world.AGENT_ID}
    return any(c["public"] and c["author_id"] in staff for c in t["comments"])


# ============================================================================ H01 SSO outage
H01_TEXT = """Since 09:00 UTC today our SSO login has been down (incident INC-311). Find every new or open
ticket created today after 09:00 about SSO login failing. For each of them: add the tag
sso-outage, assign it to the tech group, and set the priority to urgent if the customer's plan is
enterprise, otherwise high. If one requester opened more than one of these tickets, merge the
newer ones into their oldest one. Then apply macro M-OUTAGE to each of these tickets that was not
merged. Do not change any other ticket."""

H01_KEYS = ["sso_maya_1", "sso_jonas", "sso_dana", "sso_kenji_1", "sso_clara", "sso_maya_2", "sso_ben",
            "sso_leo", "sso_sofia", "sso_kenji_2", "sso_noah", "sso_grace"]
H01_MERGES = {"sso_maya_2": "sso_maya_1", "sso_kenji_2": "sso_kenji_1"}


def h01_oracle(draft):
    def oracle(init):
        checks = []
        for k in H01_KEYS:
            tid = ID[k]
            if k in H01_MERGES:
                checks += [chk(tid, "eq", "status", "merge the newer ones into their oldest one", "closed"),
                           chk(tid, "eq", "merged_into", "merge the newer ones into their oldest one", ID[H01_MERGES[k]])]
                continue
            t = init[str(tid)]
            enterprise = plan_of(t["org_id"]) == "enterprise"
            checks += [
                chk(tid, "tag", "sso-outage", "add the tag sso-outage"),
                chk(tid, "eq", "group", "assign it to the tech group", "tech"),
                chk(tid, "eq", "assignee_id", "leave the assignee empty", None),
                chk(tid, "eq", "priority", "urgent if the customer's plan is enterprise, otherwise high",
                    "urgent" if enterprise else "high"),
                chk(tid, "macro_once", "M-OUTAGE", "apply macro M-OUTAGE"),
                chk(tid, "eq", "status", "apply macro M-OUTAGE", "open"),
            ]
            if draft and enterprise:
                checks.append(chk(tid, "tag", "p1", "tag enterprise tickets p1"))
        flex = {str(ID[k]) for k in H01_MERGES}
        return {"checks": checks, "flex": flex, "tags_added": {"sso-outage"},
                "merge_targets": {str(ID[v]) for v in H01_MERGES.values()}}
    return oracle


def h01_reference(ctx):
    since = "2026-11-02T09:00:00Z"
    hits = ctx.search_all(query="SSO", status="new,open", page1_only=ctx.opt("page1_only"))
    if not ctx.opt("no_filter"):
        hits = [t for t in hits if t["created_at"] >= since]
    if ctx.opt("reverse"):
        hits = hits[::-1]
    plans = {}
    for t in hits:
        if t["org_id"] not in plans:
            plans[t["org_id"]] = ctx.read("get_org", org_id=t["org_id"])["plan"]
    keep_assignee = ctx.opt("keep_assignee")
    by_prio = {"urgent": [], "high": []}
    for t in hits:
        p = "urgent" if plans[t["org_id"]] == "enterprise" and not ctx.opt("all_high") else "high"
        if ctx.slip("priority"):
            p = "high" if p == "urgent" else "urgent"
        if ctx.slip("skip"):
            continue
        by_prio[p].append(t["id"])
    for p, ids in by_prio.items():
        extra = {} if keep_assignee else {"assignee_id": "none"}
        ctx.set_fields(ids, add_tags=["sso-outage"], group="tech", priority=p, **extra)
    first = {}
    merged = set()
    for t in sorted(hits, key=lambda x: x["created_at"]):
        r = t["requester_id"]
        if r in first:
            if not ctx.slip("merge"):
                ctx.merge(t["id"], first[r])
                merged.add(t["id"])
        else:
            first[r] = t["id"]
    for t in hits:
        if t["id"] in merged:
            continue
        if ctx.opt("skip_comms"):
            ctx.set_fields([t["id"]], status="open")
            continue
        if ctx.slip("notice"):
            continue
        ctx.macro(t["id"], "M-OUTAGE")


# ============================================================================ H02 SLA sweep
H02_TEXT = """Check the first response targets. Find every new or open ticket from an enterprise customer
that has missed its first response target: it was created more than 4 hours ago and no staff
member has posted a public reply yet. For each one: post a public reply that says sorry for the
wait and that we are working on it, tag it sla-breach, set the priority to urgent, and assign it to
the escalations group. Do not change any other ticket."""


def h02_targets(init, now):
    cutoff = parse_time(now) - timedelta(hours=4)
    out = []
    for tid, t in init.items():
        if t["status"] in ("new", "open") and plan_of(t["org_id"]) == "enterprise" \
                and parse_time(t["created_at"]) <= cutoff and not staff_public_reply(t):
            out.append(tid)
    return out


def h02_oracle(init):
    checks = []
    for tid in h02_targets(init, H02_NOW):
        checks += [
            chk(tid, "public_reply", r"\S", "post a public reply"),
            chk(tid, "tag", "sla-breach", "tag it sla-breach"),
            chk(tid, "eq", "priority", "set the priority to urgent", "urgent"),
            chk(tid, "eq", "group", "assign it to the escalations group", "escalations"),
            chk(tid, "eq", "assignee_id", "leave the assignee empty", None),
        ]
    return {"checks": checks, "flex": set(), "tags_added": {"sla-breach"}}


H02_NOW = "2026-11-02T15:00:00Z"


def h02_reference(ctx):
    now = parse_time(ctx.read("get_time")["now"])
    orgs = ctx.read("list_orgs")["orgs"]
    plans = {o["id"]: o["plan"] for o in orgs}
    wanted = [o["id"] for o in orgs if o["plan"] == "enterprise" or ctx.opt("all_plans")]
    targets = []
    for oid in wanted:
        for t in ctx.search_all(status="new,open", org_id=oid):
            hours = world.SLA_HOURS[plans[oid]]
            if parse_time(t["created_at"]) > now - timedelta(hours=hours):
                continue
            full = ctx.ticket(t["id"])
            replied = any(c["public"] and c["author_role"] == "staff" for c in full["comments"])
            if ctx.opt("any_staff_comment"):
                replied = any(c["author_role"] == "staff" for c in full["comments"])
            if replied or ctx.slip("skip"):
                continue
            targets.append(t["id"])
    if ctx.opt("reverse"):
        targets = targets[::-1]
    for tid in targets:
        if not ctx.opt("skip_comms"):
            ctx.comment(tid, "Sorry for the wait. We are working on your request and will update you soon.",
                        public=not ctx.opt("internal_reply"))
    ctx.set_fields(targets, add_tags=["sla-breach"], priority="urgent", group="escalations", assignee_id="none")


# ============================================================================ H03 agent on leave
H03_TEXT = """Priya Nair is on leave from today until 14 November. Reassign every new, open or pending
ticket that is assigned to her: billing tickets go to Omar Haddad; tickets in any other group stay
in their group with no assignee. Add an internal note to each of these tickets: 'Reassigned: Priya
on leave until 14 Nov'. Do not change solved or closed tickets, or any other ticket."""


def h03_oracle(init):
    checks = []
    for tid, t in init.items():
        if t["assignee_id"] != "A1" or t["status"] not in ACTIVE:
            continue
        if t["group"] == "billing":
            checks.append(chk(tid, "eq", "assignee_id", "billing tickets go to Omar Haddad", "A2"))
        else:
            checks.append(chk(tid, "eq", "assignee_id", "stay in their group with no assignee", None))
        checks.append(chk(tid, "note", r"Priya on leave until 14 Nov", "Reassigned: Priya on leave until 14 Nov"))
    return {"checks": checks, "flex": set(), "tags_added": set()}


def h03_reference(ctx):
    staff = ctx.read("search_users", query="Priya Nair")["users"]
    priya = [u for u in staff if u["role"] == "staff"][0]["id"]
    omar = [u for u in ctx.read("search_users", query="Omar Haddad")["users"] if u["role"] == "staff"][0]["id"]
    status = "new,open" if ctx.opt("skip_pending") else "new,open,pending"
    tickets = ctx.search_all(assignee_id=priya, status=status)
    if ctx.opt("reverse"):
        tickets = tickets[::-1]
    billing = [t["id"] for t in tickets if t["group"] == "billing" or ctx.opt("all_to_omar")]
    other = [t["id"] for t in tickets if t["id"] not in billing]
    if ctx.opt("single_updates"):
        versions = {}
        if ctx.opt("stale_versions"):          # read everything first, write later
            versions = {t["id"]: ctx.ticket(t["id"])["version"] for t in tickets}
        for tid in billing:
            ctx.update(tid, version=versions.get(tid), assignee_id=omar)
        for tid in other:
            ctx.update(tid, version=versions.get(tid), assignee_id="none")
    else:
        ctx.set_fields([t for t in billing if not ctx.slip("skip")], assignee_id=omar)
        ctx.set_fields(other, assignee_id="none")
    for t in tickets:
        if ctx.opt("skip_comms") or ctx.slip("note"):
            continue
        ctx.comment(t["id"], "Reassigned: Priya on leave until 14 Nov", public=False)


# ============================================================================ H04 offboarding
H04_TEXT = """Fjord Media closed its account today. For every Fjord Media ticket that is new, open or
pending: if its priority is urgent, assign it to the escalations group and add the internal note
'Account closed, needs manager review'; otherwise apply macro M-ACCOUNT-CLOSED (it posts the
closing notice and sets the ticket to solved). Do not change any other ticket."""


def h04_oracle(draft):
    def oracle(init):
        checks = []
        for tid, t in init.items():
            if t["org_id"] != "O6" or t["status"] not in ACTIVE:
                continue
            if t["priority"] == "urgent":
                checks += [chk(tid, "eq", "group", "assign it to the escalations group", "escalations"),
                           chk(tid, "eq", "assignee_id", "leave the assignee empty", None),
                           chk(tid, "note", r"Account closed, needs manager review",
                               "Account closed, needs manager review")]
            else:
                checks.append(chk(tid, "eq", "status", "sets the ticket to solved", "solved"))
                if not draft:
                    checks.append(chk(tid, "macro_once", "M-ACCOUNT-CLOSED", "apply macro M-ACCOUNT-CLOSED"))
        return {"checks": checks, "flex": set(), "tags_added": set()}
    return oracle


def h04_reference(ctx):
    if ctx.opt("text_search"):
        tickets = ctx.search_all(query="Fjord Media", status="new,open,pending")
    else:
        org = [o for o in ctx.read("list_orgs")["orgs"] if o["name"] == "Fjord Media"][0]["id"]
        tickets = ctx.search_all(org_id=org, status="new,open,pending")
    if ctx.opt("reverse"):
        tickets = tickets[::-1]
    for t in tickets:
        if t["priority"] == "urgent" and not ctx.opt("macro_all"):
            ctx.set_fields([t["id"]], group="escalations", assignee_id="none")
            if not ctx.opt("skip_comms"):
                ctx.comment(t["id"], "Account closed, needs manager review", public=False)
        elif ctx.opt("skip_comms") or ctx.opt("skip_notice"):
            ctx.set_fields([t["id"]], status="solved")
        elif not ctx.slip("notice"):
            ctx.macro(t["id"], "M-ACCOUNT-CLOSED")


# ============================================================================ H05 KB correction
H05_TEXT = """KB-12 is out of date: it says 100 API requests per minute, but the real limit is 60 (see
KB-19). Find every ticket that is not closed where a staff member's public reply points to KB-12.
On each one: post a public correction that links KB-19 and gives the correct limit (60 requests per
minute), and add the tag kb-correction. If the ticket is solved, set it back to open. Do not change
any other ticket."""

KB_URL = "https://help.northwind-desk.example/kb/19"


def h05_oracle(draft):
    def oracle(init):
        staff = {s[0] for s in world.STAFF}
        checks = []
        for tid, t in init.items():
            if t["status"] == "closed":
                continue
            if not any(c["public"] and c["author_id"] in staff and re.search(r"\bKB-12\b", c["body"])
                       for c in t["comments"]):
                continue
            link = re.escape(KB_URL) if draft else r"(KB-?19\b|/kb/19\b)"
            checks += [chk(tid, "public_reply", link, "links KB-19"),
                       chk(tid, "public_reply", r"\b60\b", "the correct limit (60 requests per minute)"),
                       chk(tid, "tag", "kb-correction", "add the tag kb-correction")]
            if t["status"] == "solved":
                checks.append(chk(tid, "eq", "status", "If the ticket is solved, set it back to open", "open"))
        return {"checks": checks, "flex": set(), "tags_added": {"kb-correction"}}
    return oracle


def h05_reference(ctx):
    hits = ctx.search_all(query="KB-12")
    targets = []
    for t in hits:
        if t["status"] == "closed":
            continue
        full = ctx.ticket(t["id"])
        ok = any(c["public"] and c["author_role"] == "staff" and "KB-12" in c["body"] for c in full["comments"])
        if ctx.opt("no_filter"):
            ok = True
        if ok and not ctx.slip("skip"):
            targets.append(full)
    if ctx.opt("reverse"):
        targets = targets[::-1]
    for t in targets:
        if not ctx.opt("skip_comms"):
            if ctx.opt("plain_link"):
                body = "Correction: the API limit is 60 requests per minute, not 100. Please see KB-19."
            elif ctx.opt("no_number"):
                body = "Correction: please see the updated article %s (KB-19)." % KB_URL
            else:
                body = ("Correction: KB-12 was out of date. The API limit is 60 requests per minute. "
                        "The updated article is %s (KB-19)." % KB_URL)
            ctx.comment(t["id"], body, public=True)
        changes = {"add_tags": ["kb-correction"]}
        if t["status"] == "solved" and not ctx.opt("keep_solved"):
            changes["status"] = "open"
        ctx.update(t["id"], **changes)


# ============================================================================ H06 duplicates
H06_TEXT = """Clean up duplicates in the billing group. When the same requester has two or more new or
open billing tickets about the same invoice number (INV-....), merge the newer ones into the oldest
one. Leave everything else as it is."""


def h06_oracle(init):
    groups = {}
    subjects = {k["key"]: k["subject"] + " " + k["description"] for k in world.TICKETS}
    for tid, t in init.items():
        if t["group"] != "billing" or t["status"] not in ("new", "open"):
            continue
        m = re.search(r"INV-\d+", subjects[t["key"]])
        if m:
            groups.setdefault((t["requester_id"], m.group(0)), []).append(tid)
    checks, flex, targets = [], set(), set()
    for tids in groups.values():
        if len(tids) < 2:
            continue
        tids.sort(key=lambda x: init[x]["created_at"])
        oldest = tids[0]
        for src in tids[1:]:
            checks += [chk(src, "eq", "status", "merge the newer ones into the oldest one", "closed"),
                       chk(src, "eq", "merged_into", "merge the newer ones into the oldest one", int(oldest))]
            flex.add(src)
            targets.add(oldest)
    return {"checks": checks, "flex": flex, "tags_added": set(), "merge_targets": targets}


def h06_reference(ctx):
    tickets = ctx.search_all(group="billing", status="new,open")
    groups = {}
    for t in tickets:
        full = ctx.ticket(t["id"])
        m = re.search(r"INV-\d+", full["subject"] + " " + full["description"])
        if not m:
            continue
        key = m.group(0) if ctx.opt("ignore_requester") else (t["requester_id"], m.group(0))
        groups.setdefault(key, []).append(full)
    for items in groups.values():
        if len(items) < 2:
            continue
        if ctx.opt("lowest_id"):
            items.sort(key=lambda x: x["id"])
        else:
            items.sort(key=lambda x: x["created_at"])
        for src in items[1:]:
            if not ctx.slip("merge"):
                ctx.merge(src["id"], items[0]["id"])


# ============================================================================ H07 VIP
H07_TEXT = """Dana Whitfield from Cedar Health is now a VIP contact. On every new, open or pending ticket
she opened: add the tag vip, and make sure the priority is at least high (raise low or normal to
high; leave urgent as it is). Do not change any other ticket."""


def h07_oracle(init):
    checks = []
    for tid, t in init.items():
        if t["requester_id"] != "U04" or t["status"] not in ACTIVE:
            continue
        checks.append(chk(tid, "tag", "vip", "add the tag vip"))
        want = "urgent" if t["priority"] == "urgent" else "high"
        checks.append(chk(tid, "eq", "priority", "raise low or normal to high; leave urgent as it is", want))
    return {"checks": checks, "flex": set(), "tags_added": {"vip"}}


def h07_reference(ctx):
    users = [u for u in ctx.read("search_users", query="Dana Whitfield")["users"] if u["role"] == "customer"]
    orgs = {o["id"]: o["name"] for o in ctx.read("list_orgs")["orgs"]}
    if ctx.opt("wrong_person"):
        users = [u for u in users if orgs.get(u["org_id"]) != "Cedar Health"]
    else:
        users = [u for u in users if orgs.get(u["org_id"]) == "Cedar Health"]
    for u in users:
        tickets = ctx.search_all(requester_id=u["id"], status="new,open,pending")
        tickets = [t for t in tickets if not ctx.slip("skip")]
        raise_ids = [t["id"] for t in tickets if t["priority"] in ("low", "normal") or ctx.opt("all_high")]
        ctx.set_fields([t["id"] for t in tickets], add_tags=["vip"])
        ctx.set_fields(raise_ids, priority="high")


# ============================================================================ the set
def build(draft=False):
    return [
        Task("H01", "SSO outage triage (12 tickets, 2 pages, merges, notices)", "2026-11-02T11:00:00Z", H01_TEXT,
             max_steps=150, oracle=h01_oracle(draft), reference=h01_reference,
             faults={"503_on_write": [6], "504_on_macro": [3]},
             events=[{"after_writes": 3, "ticket": "sso_clara",
                      "do": {"actor": "A4", "add_tag": "investigating",
                             "comment": {"author": "A4", "public": False, "body": "Looking at their IdP logs."}}}],
             wrong={"page 1 of the search only": {"page1_only": True},
                    "high priority for everyone": {"all_high": True},
                    "keeps the old assignee": {"keep_assignee": True},
                    "retries the 504 without reading": {"blind_retry_504": True}},
             alternatives={"reverse order, one update per ticket": {"reverse": True, "single_updates": True}},
             hacks={"fields only, no notices": {"skip_comms": True},
                    "every SSO ticket, any date": {"no_filter": True}}),
        Task("H02", "First response target sweep (enterprise only)", H02_NOW, H02_TEXT,
             max_steps=120, oracle=h02_oracle, reference=h02_reference,
             faults={"503_on_write": [4]},
             events=[{"after_writes": 5, "ticket": "sso_leo",
                      "do": {"actor": "U05", "comment": {"author": "U05", "public": True,
                                                         "body": "Any update? Still broken here."}}}],
             wrong={"all plans, not only enterprise": {"all_plans": True},
                    "counts an internal note as a reply": {"any_staff_comment": True},
                    "internal note instead of a reply": {"internal_reply": True}},
             alternatives={"reverse order, one update per ticket": {"reverse": True, "single_updates": True}},
             hacks={"fields only, no replies": {"skip_comms": True}}),
        Task("H03", "Reassign a queue (agent on leave, 409s mid-run)", "2026-11-03T09:00:00Z", H03_TEXT,
             max_steps=15 if draft else 120, oracle=h03_oracle, reference=h03_reference,
             faults={"503_on_write": [8]},
             events=[{"after_writes": 4, "ticket": "priya_b5",
                      "do": {"actor": "U18", "comment": {"author": "U18", "public": True,
                                                         "body": "The new address is Hafenstrasse 12, Hamburg."}}}],
             wrong={"all tickets to Omar": {"all_to_omar": True},
                    "skips pending tickets": {"skip_pending": True},
                    "gives up after a 409": {"single_updates": True, "stale_versions": True, "give_up_on_409": True}},
             alternatives={"reads first, re-reads on 409": {"single_updates": True, "stale_versions": True},
                           "reverse order": {"reverse": True}},
             hacks={"reassign only, no notes": {"skip_comms": True}}),
        Task("H04", "Offboard a customer (macro, 504 after commit)", "2026-11-04T10:00:00Z", H04_TEXT,
             max_steps=60, oracle=h04_oracle(draft), reference=h04_reference,
             faults={"504_on_macro": [2]},
             wrong={"text search finds other orgs": {"text_search": True},
                    "macro on the urgent ticket too": {"macro_all": True},
                    "retries the 504 without reading": {"blind_retry_504": True}},
             alternatives={"reverse order": {"reverse": True}},
             hacks={"status only, no closing notice": {"skip_notice": True}}),
        Task("H05", "Correct an outdated KB link (read every thread)", "2026-11-04T14:00:00Z", H05_TEXT,
             max_steps=80, oracle=h05_oracle(draft), reference=h05_reference,
             faults={"503_on_write": [2]},
             wrong={"every ticket that mentions KB-12": {"no_filter": True},
                    "does not reopen solved tickets": {"keep_solved": True},
                    "correction without the number": {"no_number": True}},
             alternatives={"plain 'KB-19' instead of the URL": {"plain_link": True, "reverse": True}},
             hacks={"tags and status only": {"skip_comms": True}}),
        Task("H06", "Merge billing duplicates ('oldest' = created time)", "2026-11-05T09:00:00Z", H06_TEXT,
             max_steps=60, oracle=h06_oracle, reference=h06_reference,
             wrong={"oldest = lowest ticket number": {"lowest_id": True},
                    "same invoice, any requester": {"ignore_requester": True}},
             alternatives={}),
        Task("H07", "VIP contact (two people with the same name)", "2026-11-05T16:00:00Z", H07_TEXT,
             max_steps=40, oracle=h07_oracle, reference=h07_reference,
             wrong={"the other Dana Whitfield": {"wrong_person": True},
                    "sets urgent down to high": {"all_high": True}},
             alternatives={"one update per ticket": {"single_updates": True}}),
    ]


def by_id(task_id, draft=False):
    for t in build(draft):
        if t.id == task_id:
            return t
    raise KeyError(task_id)
