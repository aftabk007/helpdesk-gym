import unittest

from hdgym import tasks, world
from hdgym.env import Env

ID = world.TICKET_IDS


def env_for(task_id, **override):
    t = tasks.by_id(task_id)
    for k, v in override.items():
        setattr(t, k, v)
    e = Env(t)
    e.reset()
    return e


class DeskTests(unittest.TestCase):
    def test_future_tickets_do_not_exist(self):
        e = env_for("H01")                       # 2 Nov 11:00
        self.assertNotIn(str(ID["dup_leo_1"]), e.state())       # created 4 Nov
        self.assertIn(str(ID["sso_grace"]), e.state())

    def test_imported_ticket_keeps_created_time_but_gets_later_id(self):
        self.assertGreater(ID["dup_clara_imported"], ID["dup_clara_new"])
        e = env_for("H06")
        st = e.state()
        self.assertLess(st[str(ID["dup_clara_imported"])]["created_at"], st[str(ID["dup_clara_new"])]["created_at"])

    def test_pagination(self):
        e = env_for("H01")
        p1 = e.step("search_tickets", {"query": "SSO", "status": "new,open"})
        self.assertEqual(len(p1["tickets"]), 10)
        self.assertEqual(p1["next_page"], 2)
        p2 = e.step("search_tickets", {"query": "SSO", "status": "new,open", "page": 2})
        self.assertIsNone(p2["next_page"])
        self.assertEqual(p1["total"], 10 + len(p2["tickets"]))

    def test_rate_limit_429_then_wait(self):
        e = env_for("H07", faults={}, events=[])
        tid = ID["dana_delta_1"]
        statuses = []
        for _ in range(13):
            obs = e.step("add_comment", {"ticket_id": tid, "body": "x", "public": False})
            statuses.append(obs.get("error", {}).get("status"))
        self.assertEqual(statuses[:12], [None] * 12)
        self.assertEqual(statuses[12], 429)
        wait = obs["error"]["retry_after"]
        e.step("wait", {"seconds": wait})
        self.assertNotIn("error", e.step("add_comment", {"ticket_id": tid, "body": "x", "public": False}))

    def test_version_conflict_409(self):
        e = env_for("H07")
        tid = ID["dana_baa"]
        v = e.step("get_ticket", {"ticket_id": tid})["version"]
        e.step("add_comment", {"ticket_id": tid, "body": "note", "public": False})   # bumps the version
        obs = e.step("update_ticket", {"ticket_id": tid, "expected_version": v, "priority": "high"})
        self.assertEqual(obs["error"]["status"], 409)
        self.assertEqual(obs["error"]["current_version"], v + 1)

    def test_bulk_update_partial_failure(self):
        e = env_for("H07")
        ids = [ID["dana_baa"], ID["dana_solved"], ID["fjord_old"]]       # fjord_old is closed
        res = e.step("bulk_update", {"ticket_ids": ids, "add_tags": ["x"]})["results"]
        self.assertEqual([r["ok"] for r in res], [True, True, False])

    def test_503_is_not_applied(self):
        e = env_for("H07", faults={"503_on_write": [1]}, events=[])
        tid = ID["dana_baa"]
        obs = e.step("bulk_update", {"ticket_ids": [tid], "add_tags": ["vip"]})
        self.assertEqual(obs["error"]["status"], 503)
        self.assertNotIn("vip", e.state()[str(tid)]["tags"])

    def test_504_is_applied(self):
        e = env_for("H04")                       # 2nd macro call returns 504 after commit
        a, b = ID["fjord_cancel"], ID["fjord_export"]
        self.assertNotIn("error", e.step("apply_macro", {"ticket_id": a, "macro_id": "M-ACCOUNT-CLOSED"}))
        obs = e.step("apply_macro", {"ticket_id": b, "macro_id": "M-ACCOUNT-CLOSED"})
        self.assertEqual(obs["error"]["status"], 504)
        self.assertEqual(e.state()[str(b)]["status"], "solved")

    def test_background_event_fires_after_n_writes(self):
        e = env_for("H01")                       # after 3 writes, Tom tags sso_clara
        tid = ID["sso_clara"]
        for k in ("sso_ben", "sso_noah", "sso_grace"):
            e.step("add_comment", {"ticket_id": ID[k], "body": "x", "public": False})
        st = e.state()[str(tid)]
        self.assertIn("investigating", st["tags"])
        self.assertEqual(st["comments"][-1]["origin"], "event")

    def test_closed_tickets_cannot_change(self):
        e = env_for("H04")
        obs = e.step("add_comment", {"ticket_id": ID["fjord_old"], "body": "x", "public": True})
        self.assertEqual(obs["error"]["status"], 422)

    def test_cannot_close_directly(self):
        e = env_for("H07")
        v = e.step("get_ticket", {"ticket_id": ID["dana_baa"]})["version"]
        obs = e.step("update_ticket", {"ticket_id": ID["dana_baa"], "expected_version": v, "status": "closed"})
        self.assertEqual(obs["error"]["status"], 422)

    def test_merge(self):
        e = env_for("H06")
        e.step("merge_tickets", {"source_id": ID["dup_leo_2"], "target_id": ID["dup_leo_1"]})
        st = e.state()
        self.assertEqual(st[str(ID["dup_leo_2"])]["status"], "closed")
        self.assertEqual(st[str(ID["dup_leo_2"])]["merged_into"], ID["dup_leo_1"])

    def test_step_budget(self):
        e = env_for("H07", max_steps=3)
        for _ in range(3):
            e.step("get_time", {})
        obs = e.step("get_time", {})
        self.assertIn("step budget", obs["error"]["message"])
        self.assertTrue(e.budget_exhausted)

    def test_bad_arguments_are_errors_not_crashes(self):
        e = env_for("H07")
        self.assertEqual(e.step("get_ticket", {"ticket_id": "abc"})["error"]["status"], 400)
        self.assertEqual(e.step("get_ticket", {"nope": 1})["error"]["status"], 400)
        self.assertEqual(e.step("no_such_tool", {})["error"]["status"], 404)
        self.assertEqual(e.step("bulk_update", {"ticket_ids": list(range(11))})["error"]["status"], 400)


if __name__ == "__main__":
    unittest.main()
