"""Episode wrapper: reset, step, snapshot / restore, state export and a state hash."""
import hashlib
import json
import sqlite3


from . import desk as deskmod


class Env:
    def __init__(self, task):
        self.task = task
        self.desk = None
        self.trajectory = []
        self.done = False
        self.budget_exhausted = False

    # ---------------------------------------------------------------- lifecycle
    def close(self):
        if self.desk is not None:
            self.desk.conn.close()
            self.desk = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def reset(self):
        self.close()
        conn = deskmod.build_db(self.task.now)
        self.desk = deskmod.Desk(conn, self.task.now, faults=self.task.faults, events=self.task.events)
        self.trajectory = []
        self.done = False
        self.budget_exhausted = False
        return {"instruction": self.task.instruction, "now": self.task.now}

    def step(self, tool, args):
        if self.done:
            return {"error": {"status": 400, "message": "episode is finished"}}
        if self.desk.calls >= self.task.max_steps:
            self.done = True
            self.budget_exhausted = True
            return {"error": {"status": 400, "message": "step budget used up (%d calls)" % self.task.max_steps}}
        obs = self.desk.call(tool, args)
        self.trajectory.append({"i": len(self.trajectory), "tool": tool, "args": args, "obs": obs,
                                "t": self.desk.now()})
        if tool == "finish" and "error" not in obs:
            self.done = True
        return obs

    # ---------------------------------------------------------------- snapshots
    def snapshot(self):
        """Everything needed to continue this episode later: database copy + desk counters."""
        mem = sqlite3.connect(":memory:")
        self.desk.conn.backup(mem)
        d = self.desk
        return {"conn": mem, "clock": d.clock, "calls": d.calls, "writes": d.writes,
                "write_times": list(d.write_times), "macro_calls": d.macro_calls,
                "fired": [dict(e) for e in d.fired], "trajectory": json.loads(json.dumps(self.trajectory)),
                "done": self.done}

    def restore(self, snap):
        conn = sqlite3.connect(":memory:")
        snap["conn"].backup(conn)
        self.close()
        d = deskmod.Desk(conn, deskmod.fmt_time(snap["clock"]), faults=self.task.faults, events=self.task.events)
        d.calls = snap["calls"]
        d.writes = snap["writes"]
        d.write_times = list(snap["write_times"])
        d.macro_calls = snap["macro_calls"]
        d.fired = [e for e in d.events if e in snap["fired"]]
        self.desk = d
        self.trajectory = json.loads(json.dumps(snap["trajectory"]))
        self.done = snap["done"]

    # ---------------------------------------------------------------- state
    def state(self):
        return export_state(self.desk.conn)

    def state_hash(self):
        return state_hash(self.state())


def export_state(conn):
    """Tickets and comments as plain data, keyed by ticket id (str)."""
    conn.row_factory = sqlite3.Row
    out = {}
    for r in conn.execute("SELECT * FROM tickets ORDER BY id"):
        out[str(r["id"])] = {
            "key": r["key"], "status": r["status"], "priority": r["priority"], "group": r["grp"],
            "assignee_id": r["assignee_id"], "tags": json.loads(r["tags"]), "merged_into": r["merged_into"],
            "version": r["version"], "requester_id": r["requester_id"], "org_id": r["org_id"],
            "created_at": r["created_at"],
            "comments": [{"author_id": c["author_id"], "public": bool(c["public"]), "body": c["body"],
                          "macro_id": c["macro_id"], "origin": c["origin"], "created_at": c["created_at"]}
                         for c in conn.execute("SELECT * FROM comments WHERE ticket_id=? ORDER BY id", (r["id"],))],
        }
    return out


def state_hash(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()[:16]
