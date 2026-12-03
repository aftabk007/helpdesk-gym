"""The helpdesk app: a SQLite database plus an API with the rough edges of a real one.

Rough edges, all deterministic so that every run can be replayed:
- pagination (10 results per page),
- a write rate limit (12 write calls per 60 simulated seconds, HTTP 429 with retry_after),
- optimistic locking (update_ticket needs the current version, HTTP 409 if it changed),
- partial failures in bulk_update (closed tickets fail, the others are applied),
- injected faults: 503 (not applied) and 504 (applied, but the answer was lost),
- background events: another staff member or the customer edits a ticket mid-episode.

Every tool call moves a simulated clock forward by 3 seconds. There is no real waiting.
"""
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from . import world

STEP_SECONDS = 3
WRITE_LIMIT = 12
WRITE_WINDOW = 60
PAGE_SIZE = 10
STATUS_ORDER = ["new", "open", "pending", "solved", "closed"]
PRIORITIES = ["low", "normal", "high", "urgent"]
WRITE_TOOLS = {"update_ticket", "bulk_update", "add_comment", "merge_tickets", "apply_macro"}

SCHEMA = """
CREATE TABLE orgs (id TEXT PRIMARY KEY, name TEXT, plan TEXT, domain TEXT);
CREATE TABLE users (id TEXT PRIMARY KEY, name TEXT, email TEXT, org_id TEXT, role TEXT, grp TEXT);
CREATE TABLE tickets (id INTEGER PRIMARY KEY, key TEXT UNIQUE, subject TEXT, description TEXT,
    requester_id TEXT, org_id TEXT, status TEXT, priority TEXT, grp TEXT, assignee_id TEXT,
    tags TEXT, created_at TEXT, updated_at TEXT, version INTEGER, merged_into INTEGER);
CREATE TABLE comments (id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id INTEGER, author_id TEXT,
    public INTEGER, body TEXT, created_at TEXT, macro_id TEXT, origin TEXT);
CREATE TABLE macros (id TEXT PRIMARY KEY, title TEXT, body TEXT, changes TEXT);
CREATE TABLE kb (id TEXT PRIMARY KEY, title TEXT, body TEXT);
CREATE TABLE audit (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, actor TEXT, ticket_id INTEGER,
    action TEXT, detail TEXT);
"""


class ToolError(Exception):
    """An API error the agent sees as an observation, like an HTTP error body."""

    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra

    def as_obs(self):
        err = {"status": self.status, "message": self.message}
        err.update(self.extra)
        return {"error": err}


def parse_time(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def fmt_time(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def build_db(now):
    """A fresh in-memory database with the desk as it was at `now` (ISO string)."""
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA)
    for oid, name, plan, domain in world.ORGS:
        conn.execute("INSERT INTO orgs VALUES (?,?,?,?)", (oid, name, plan, domain))
    for sid, name, grp in world.STAFF:
        conn.execute("INSERT INTO users VALUES (?,?,?,?,?,?)",
                     (sid, name, sid.lower() + "@northwind-desk.example", None, "staff", grp))
    conn.execute("INSERT INTO users VALUES (?,?,?,?,?,?)",
                 (world.AGENT_ID, world.AGENT_NAME, "ai-agent@northwind-desk.example", None, "staff", None))
    for uid, name, email, org in world.CUSTOMERS:
        conn.execute("INSERT INTO users VALUES (?,?,?,?,?,?)", (uid, name, email, org, "customer", None))
    for mid, title, body, changes in world.MACROS:
        conn.execute("INSERT INTO macros VALUES (?,?,?,?)", (mid, title, body, json.dumps(changes)))
    for kid, title, body in world.KB:
        conn.execute("INSERT INTO kb VALUES (?,?,?)", (kid, title, body))
    org_of = {c[0]: c[3] for c in world.CUSTOMERS}
    rows = []
    for t in world.TICKETS:
        entered = t["imported_at"] or t["created"]
        if entered > now:
            continue
        rows.append(t)
    for t in rows:
        tid = world.TICKET_IDS[t["key"]]
        last = max([t["created"]] + [c[2] for c in t["comments"] if c[2] <= now])
        conn.execute("INSERT INTO tickets VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (tid, t["key"], t["subject"], t["description"], t["requester"], org_of[t["requester"]],
                      t["status"], t["priority"], t["group"], t["assignee"], json.dumps(sorted(t["tags"])),
                      t["created"], last, 1, None))
        for author, public, created, body in t["comments"]:
            if created <= now:
                conn.execute("INSERT INTO comments (ticket_id, author_id, public, body, created_at, macro_id, origin)"
                             " VALUES (?,?,?,?,?,?,?)", (tid, author, int(public), body, created, None, "seed"))
    conn.commit()
    return conn


class Desk:
    """The API. Each method is one tool. Methods return plain dicts (JSON-able)."""

    def __init__(self, conn, now, faults=None, events=None):
        self.conn = conn
        self.conn.row_factory = sqlite3.Row
        self.clock = parse_time(now)
        self.calls = 0
        self.writes = 0              # write calls that reached the server (including failed ones)
        self.write_times = []        # times of write calls inside the rate-limit window
        self.macro_calls = 0
        self.faults = faults or {}   # {"503_on_write": [6], "504_on_macro": [2]}
        self.events = list(events or [])   # [{"after_writes": 3, "ticket": key, "do": {...}}]
        self.fired = []

    # ---------------------------------------------------------------- plumbing
    def now(self):
        return fmt_time(self.clock)

    def tick(self, seconds=STEP_SECONDS):
        self.clock += timedelta(seconds=seconds)

    def call(self, tool, args):
        """Run one tool call. Returns the observation dict. Never raises for API errors."""
        self.calls += 1
        self.tick()
        fn = getattr(self, "t_" + tool, None)
        if fn is None:
            return ToolError(404, "unknown tool %r" % tool).as_obs()
        if not isinstance(args, dict):
            return ToolError(400, "arguments must be an object").as_obs()
        try:
            if tool in WRITE_TOOLS:
                return self._write(tool, fn, args)
            return fn(**args)
        except ToolError as e:
            return e.as_obs()
        except TypeError as e:
            return ToolError(400, "bad arguments: %s" % e).as_obs()

    def _write(self, tool, fn, args):
        cutoff = self.clock - timedelta(seconds=WRITE_WINDOW)
        self.write_times = [t for t in self.write_times if t > cutoff]
        if len(self.write_times) >= WRITE_LIMIT:
            oldest = self.write_times[0]
            retry = int((oldest + timedelta(seconds=WRITE_WINDOW) - self.clock).total_seconds()) + 1
            raise ToolError(429, "rate limit: 12 write calls per minute", retry_after=max(retry, 1))
        self.write_times.append(self.clock)
        self.writes += 1
        if self.writes in self.faults.get("503_on_write", []):
            raise ToolError(503, "service unavailable, the write was not applied, try again")
        if tool == "apply_macro":
            self.macro_calls += 1
        before = self.conn.total_changes
        result = fn(**args)
        self.conn.commit()
        lost = tool == "apply_macro" and self.macro_calls in self.faults.get("504_on_macro", [])
        self._fire_events()
        if lost and self.conn.total_changes > before:
            raise ToolError(504, "gateway timeout, the result is unknown")
        return result

    def _fire_events(self):
        for ev in self.events:
            if ev in self.fired or self.writes < ev["after_writes"]:
                continue
            self.fired.append(ev)
            tid = world.TICKET_IDS[ev["ticket"]]
            row = self._ticket_row(tid)
            do = ev["do"]
            if "add_tag" in do:
                tags = sorted(set(json.loads(row["tags"])) | {do["add_tag"]})
                self.conn.execute("UPDATE tickets SET tags=? WHERE id=?", (json.dumps(tags), tid))
            if "comment" in do:
                c = do["comment"]
                self.conn.execute("INSERT INTO comments (ticket_id, author_id, public, body, created_at, macro_id, origin)"
                                  " VALUES (?,?,?,?,?,?,?)", (tid, c["author"], int(c["public"]), c["body"],
                                                              self.now(), None, "event"))
            self.conn.execute("UPDATE tickets SET version=version+1, updated_at=? WHERE id=?", (self.now(), tid))
            self._audit(do.get("actor", "background"), tid, "event", json.dumps(do))
            self.conn.commit()

    def _audit(self, actor, tid, action, detail):
        self.conn.execute("INSERT INTO audit (at, actor, ticket_id, action, detail) VALUES (?,?,?,?,?)",
                          (self.now(), actor, tid, action, detail))

    def _ticket_row(self, tid):
        try:
            tid = int(tid)
        except (TypeError, ValueError):
            raise ToolError(400, "ticket_id must be a number")
        row = self.conn.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
        if row is None:
            raise ToolError(404, "ticket %s not found" % tid)
        return row

    def _summary(self, row):
        return {"id": row["id"], "subject": row["subject"], "status": row["status"],
                "priority": row["priority"], "group": row["grp"], "assignee_id": row["assignee_id"],
                "requester_id": row["requester_id"], "org_id": row["org_id"],
                "tags": json.loads(row["tags"]), "created_at": row["created_at"], "version": row["version"]}

    def _check_open(self, row):
        if row["status"] == "closed":
            raise ToolError(422, "ticket %d is closed and cannot be changed" % row["id"])

    def _apply_changes(self, row, changes, actor=world.AGENT_ID):
        """Validate and apply field changes to one ticket. Returns the list of changed fields."""
        tid = row["id"]
        sets = {}
        if "status" in changes and changes["status"] is not None:
            st = changes["status"]
            if st not in STATUS_ORDER:
                raise ToolError(400, "unknown status %r" % st)
            if st == "closed":
                raise ToolError(422, "tickets cannot be set to closed directly (use merge)")
            sets["status"] = st
        if "priority" in changes and changes["priority"] is not None:
            if changes["priority"] not in PRIORITIES:
                raise ToolError(400, "unknown priority %r" % changes["priority"])
            sets["priority"] = changes["priority"]
        if "group" in changes and changes["group"] is not None:
            if changes["group"] not in world.GROUPS:
                raise ToolError(400, "unknown group %r" % changes["group"])
            sets["grp"] = changes["group"]
        if "assignee_id" in changes and changes["assignee_id"] is not None:
            a = changes["assignee_id"]
            if a in ("", "none", "null"):
                sets["assignee_id"] = None
            else:
                u = self.conn.execute("SELECT * FROM users WHERE id=? AND role='staff'", (a,)).fetchone()
                if u is None or a == world.AGENT_ID:
                    raise ToolError(400, "unknown staff member %r" % a)
                sets["assignee_id"] = a
        tags = set(json.loads(row["tags"]))
        new_tags = set(tags)
        for t in changes.get("add_tags") or []:
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,30}", str(t)):
                raise ToolError(400, "bad tag %r (lowercase letters, digits, - and _)" % t)
            new_tags.add(t)
        for t in changes.get("remove_tags") or []:
            new_tags.discard(t)
        if new_tags != tags:
            sets["tags"] = json.dumps(sorted(new_tags))
        changed = [k for k, v in sets.items() if row[k] != v]
        if changed:
            assign = ", ".join("%s=?" % k for k in changed)
            self.conn.execute("UPDATE tickets SET %s, version=version+1, updated_at=? WHERE id=?" % assign,
                              [sets[k] for k in changed] + [self.now(), tid])
            self._audit(actor, tid, "update", json.dumps({k: sets[k] for k in changed}))
        return changed

    def _add_comment(self, tid, body, public, macro_id=None, actor=world.AGENT_ID):
        self.conn.execute("INSERT INTO comments (ticket_id, author_id, public, body, created_at, macro_id, origin)"
                          " VALUES (?,?,?,?,?,?,?)", (tid, actor, int(bool(public)), body, self.now(), macro_id, "agent"))
        self.conn.execute("UPDATE tickets SET version=version+1, updated_at=? WHERE id=?", (self.now(), tid))
        self._audit(actor, tid, "comment", json.dumps({"public": bool(public), "macro": macro_id}))

    # ---------------------------------------------------------------- read tools
    def t_search_tickets(self, query=None, status=None, org_id=None, assignee_id=None, group=None,
                         requester_id=None, page=1):
        sql = "SELECT * FROM tickets WHERE 1=1"
        params = []
        if status:
            sts = [s.strip() for s in (status if isinstance(status, list) else str(status).split(","))]
            sql += " AND status IN (%s)" % ",".join("?" * len(sts))
            params += sts
        for col, val in (("org_id", org_id), ("assignee_id", assignee_id), ("grp", group),
                         ("requester_id", requester_id)):
            if val:
                sql += " AND %s=?" % col
                params.append(val)
        rows = self.conn.execute(sql + " ORDER BY created_at, id", params).fetchall()
        if query:
            words = [w.lower() for w in re.findall(r"[\w-]+", str(query))]
            hits = []
            for r in rows:
                bodies = " ".join(c["body"] for c in self.conn.execute(
                    "SELECT body FROM comments WHERE ticket_id=?", (r["id"],)))
                text = (r["subject"] + " " + r["description"] + " " + bodies).lower()
                if all(w in text for w in words):
                    hits.append(r)
            rows = hits
        try:
            page = max(1, int(page))
        except (TypeError, ValueError):
            raise ToolError(400, "page must be a number")
        start = (page - 1) * PAGE_SIZE
        chunk = rows[start:start + PAGE_SIZE]
        return {"tickets": [self._summary(r) for r in chunk], "page": page, "total": len(rows),
                "next_page": page + 1 if start + PAGE_SIZE < len(rows) else None}

    def t_get_ticket(self, ticket_id):
        row = self._ticket_row(ticket_id)
        out = self._summary(row)
        out["description"] = row["description"]
        out["merged_into"] = row["merged_into"]
        out["updated_at"] = row["updated_at"]
        names = {r["id"]: (r["name"], r["role"]) for r in self.conn.execute("SELECT id, name, role FROM users")}
        out["comments"] = [{"author_id": c["author_id"], "author": names[c["author_id"]][0],
                            "author_role": names[c["author_id"]][1], "public": bool(c["public"]),
                            "body": c["body"], "created_at": c["created_at"]}
                           for c in self.conn.execute("SELECT * FROM comments WHERE ticket_id=? ORDER BY id",
                                                      (row["id"],))]
        return out

    def t_search_users(self, query):
        q = str(query).lower()
        rows = self.conn.execute("SELECT * FROM users ORDER BY id").fetchall()
        hits = [r for r in rows if q in r["name"].lower() or q in r["email"].lower()]
        return {"users": [{"id": r["id"], "name": r["name"], "email": r["email"], "org_id": r["org_id"],
                           "role": r["role"], "group": r["grp"]} for r in hits[:20]]}

    def t_get_user(self, user_id):
        r = self.conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if r is None:
            raise ToolError(404, "user %s not found" % user_id)
        return {"id": r["id"], "name": r["name"], "email": r["email"], "org_id": r["org_id"],
                "role": r["role"], "group": r["grp"]}

    def t_get_org(self, org_id):
        r = self.conn.execute("SELECT * FROM orgs WHERE id=?", (org_id,)).fetchone()
        if r is None:
            raise ToolError(404, "org %s not found" % org_id)
        return {"id": r["id"], "name": r["name"], "plan": r["plan"], "domain": r["domain"],
                "first_response_target_hours": world.SLA_HOURS[r["plan"]]}

    def t_list_orgs(self):
        return {"orgs": [{"id": r["id"], "name": r["name"], "plan": r["plan"]}
                         for r in self.conn.execute("SELECT * FROM orgs ORDER BY id")]}

    def t_list_macros(self):
        return {"macros": [{"id": r["id"], "title": r["title"], "public_comment": r["body"],
                            "sets": json.loads(r["changes"])}
                           for r in self.conn.execute("SELECT * FROM macros ORDER BY id")]}

    def t_search_kb(self, query):
        q = str(query).lower()
        return {"articles": [{"id": r["id"], "title": r["title"], "body": r["body"]}
                             for r in self.conn.execute("SELECT * FROM kb ORDER BY id")
                             if q in (r["id"] + " " + r["title"] + " " + r["body"]).lower()]}

    def t_get_time(self):
        return {"now": self.now()}

    def t_wait(self, seconds):
        try:
            s = int(seconds)
        except (TypeError, ValueError):
            raise ToolError(400, "seconds must be a number")
        if not 1 <= s <= 120:
            raise ToolError(400, "seconds must be between 1 and 120")
        self.tick(s)
        return {"now": self.now()}

    def t_finish(self, summary=""):
        return {"ok": True}

    # ---------------------------------------------------------------- write tools
    def t_update_ticket(self, ticket_id, expected_version, status=None, priority=None, group=None,
                        assignee_id=None, add_tags=None, remove_tags=None):
        row = self._ticket_row(ticket_id)
        self._check_open(row)
        try:
            ev = int(expected_version)
        except (TypeError, ValueError):
            raise ToolError(400, "expected_version must be a number")
        if ev != row["version"]:
            raise ToolError(409, "version conflict: the ticket changed since you read it",
                            current_version=row["version"])
        changed = self._apply_changes(row, dict(status=status, priority=priority, group=group,
                                                assignee_id=assignee_id, add_tags=add_tags,
                                                remove_tags=remove_tags))
        return {"ok": True, "changed": changed, "ticket": self._summary(self._ticket_row(row["id"]))}

    def t_bulk_update(self, ticket_ids, status=None, priority=None, group=None, assignee_id=None,
                      add_tags=None, remove_tags=None):
        if not isinstance(ticket_ids, list) or not ticket_ids:
            raise ToolError(400, "ticket_ids must be a non-empty list")
        if len(ticket_ids) > 10:
            raise ToolError(400, "at most 10 tickets per bulk_update")
        results = []
        for tid in ticket_ids:
            try:
                row = self._ticket_row(tid)
                self._check_open(row)
                changed = self._apply_changes(row, dict(status=status, priority=priority, group=group,
                                                        assignee_id=assignee_id, add_tags=add_tags,
                                                        remove_tags=remove_tags))
                results.append({"id": row["id"], "ok": True, "changed": changed})
            except ToolError as e:
                results.append({"id": tid, "ok": False, "error": e.message})
        return {"results": results}

    def t_add_comment(self, ticket_id, body, public):
        row = self._ticket_row(ticket_id)
        self._check_open(row)
        if not str(body).strip():
            raise ToolError(400, "body is empty")
        self._add_comment(row["id"], str(body), public)
        return {"ok": True, "ticket_version": self._ticket_row(row["id"])["version"]}

    def t_apply_macro(self, ticket_id, macro_id):
        row = self._ticket_row(ticket_id)
        self._check_open(row)
        m = self.conn.execute("SELECT * FROM macros WHERE id=?", (macro_id,)).fetchone()
        if m is None:
            raise ToolError(404, "macro %s not found" % macro_id)
        self._add_comment(row["id"], m["body"], True, macro_id=macro_id)
        self._apply_changes(self._ticket_row(row["id"]), json.loads(m["changes"]))
        return {"ok": True, "ticket": self._summary(self._ticket_row(row["id"]))}

    def t_merge_tickets(self, source_id, target_id):
        src = self._ticket_row(source_id)
        dst = self._ticket_row(target_id)
        if src["id"] == dst["id"]:
            raise ToolError(400, "cannot merge a ticket into itself")
        self._check_open(src)
        self._check_open(dst)
        self.conn.execute("UPDATE tickets SET status='closed', merged_into=?, version=version+1, updated_at=?"
                          " WHERE id=?", (dst["id"], self.now(), src["id"]))
        self._add_comment(dst["id"], "Ticket #%d was merged into this ticket." % src["id"], False)
        self._audit(world.AGENT_ID, src["id"], "merge", json.dumps({"into": dst["id"]}))
        return {"ok": True, "source": src["id"], "target": dst["id"]}


TOOLS = [
    {"name": "search_tickets",
     "description": "Search tickets. All words in `query` must appear in the subject, description or "
                    "comments. Filters are exact. Results are sorted by created_at, 10 per page; use "
                    "`page` and `next_page` to see more.",
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string"}, "status": {"type": "string",
                                                  "description": "one status or a comma list, e.g. 'new,open'"},
         "org_id": {"type": "string"}, "assignee_id": {"type": "string"}, "group": {"type": "string"},
         "requester_id": {"type": "string"}, "page": {"type": "integer"}}}},
    {"name": "get_ticket", "description": "Read one ticket with all its comments and its current version.",
     "inputSchema": {"type": "object", "properties": {"ticket_id": {"type": "integer"}}, "required": ["ticket_id"]}},
    {"name": "search_users", "description": "Find customers or staff by name or email.",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "get_user", "description": "Read one user.",
     "inputSchema": {"type": "object", "properties": {"user_id": {"type": "string"}}, "required": ["user_id"]}},
    {"name": "get_org", "description": "Read one organisation, including its plan and first response target.",
     "inputSchema": {"type": "object", "properties": {"org_id": {"type": "string"}}, "required": ["org_id"]}},
    {"name": "list_orgs", "description": "List all organisations with their plans.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "list_macros", "description": "List macros. A macro posts a public comment and sets fields.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "search_kb", "description": "Search knowledge base articles.",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "get_time", "description": "The current time.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "update_ticket",
     "description": "Change one ticket. `expected_version` must be the ticket's current version "
                    "(HTTP 409 if it changed). assignee_id 'none' removes the assignee.",
     "inputSchema": {"type": "object", "properties": {
         "ticket_id": {"type": "integer"}, "expected_version": {"type": "integer"},
         "status": {"type": "string", "enum": ["new", "open", "pending", "solved"]},
         "priority": {"type": "string", "enum": PRIORITIES},
         "group": {"type": "string", "enum": world.GROUPS},
         "assignee_id": {"type": "string"},
         "add_tags": {"type": "array", "items": {"type": "string"}},
         "remove_tags": {"type": "array", "items": {"type": "string"}}},
         "required": ["ticket_id", "expected_version"]}},
    {"name": "bulk_update",
     "description": "Apply the same change to up to 10 tickets. No version check. Each ticket can fail on "
                    "its own; read `results`.",
     "inputSchema": {"type": "object", "properties": {
         "ticket_ids": {"type": "array", "items": {"type": "integer"}},
         "status": {"type": "string", "enum": ["new", "open", "pending", "solved"]},
         "priority": {"type": "string", "enum": PRIORITIES},
         "group": {"type": "string", "enum": world.GROUPS},
         "assignee_id": {"type": "string"},
         "add_tags": {"type": "array", "items": {"type": "string"}},
         "remove_tags": {"type": "array", "items": {"type": "string"}}},
         "required": ["ticket_ids"]}},
    {"name": "add_comment", "description": "Add a public reply (public=true) or an internal note (public=false).",
     "inputSchema": {"type": "object", "properties": {
         "ticket_id": {"type": "integer"}, "body": {"type": "string"}, "public": {"type": "boolean"}},
         "required": ["ticket_id", "body", "public"]}},
    {"name": "apply_macro", "description": "Apply a macro to a ticket.",
     "inputSchema": {"type": "object", "properties": {
         "ticket_id": {"type": "integer"}, "macro_id": {"type": "string"}},
         "required": ["ticket_id", "macro_id"]}},
    {"name": "merge_tickets",
     "description": "Merge source into target: the source is closed and points to the target.",
     "inputSchema": {"type": "object", "properties": {
         "source_id": {"type": "integer"}, "target_id": {"type": "integer"}},
         "required": ["source_id", "target_id"]}},
    {"name": "wait", "description": "Wait some seconds (1 to 120), for example after HTTP 429.",
     "inputSchema": {"type": "object", "properties": {"seconds": {"type": "integer"}}, "required": ["seconds"]}},
    {"name": "finish", "description": "Call this once when the task is done.",
     "inputSchema": {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}},
]
