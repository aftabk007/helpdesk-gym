import os
import tempfile
import unittest

from hdgym import graders, qc, rollouts, tasks, world
from hdgym.agent import _clean
from hdgym.env import Env
from hdgym.replay import replay

ID = world.TICKET_IDS


def solved(task, **opts):
    env = Env(task)
    env.reset()
    init = env.state()
    task.run_reference(env, **opts)
    return env, init


class GraderTests(unittest.TestCase):
    def test_every_reference_passes(self):
        for t in tasks.build():
            env, init = solved(t)
            self.assertTrue(graders.grade(t, init, env.state())["pass"], t.id)

    def test_collateral_change_fails(self):
        t = tasks.by_id("H07")
        env, init = solved(t)
        env.done = False
        env.step("bulk_update", {"ticket_ids": [ID["dana_delta_1"]], "add_tags": ["vip"]})
        g = graders.grade(t, init, env.state())
        self.assertFalse(g["pass"])
        self.assertTrue(any("tags changed" in c["why"] for c in g["collateral"]))

    def test_double_notice_fails(self):
        t = tasks.by_id("H04")
        env, init = solved(t, blind_retry_504=True)
        g = graders.grade(t, init, env.state())
        self.assertFalse(g["pass"])
        self.assertTrue(any("applied 2 times" in f["why"] for f in g["failed"]))

    def test_expected_state_targets(self):
        def targets(tid):
            t = tasks.by_id(tid)
            e = Env(t)
            e.reset()
            return {c["ticket"] for c in t.expected(e.state())["checks"]}
        self.assertEqual(len(targets("H01")), 12)
        self.assertEqual(len(targets("H02")), 7)
        self.assertEqual(len(targets("H03")), 11)
        self.assertEqual(targets("H07"), {str(ID[k]) for k in ("sso_dana", "dana_baa", "dana_billing_contact")})
        self.assertNotIn(str(ID["kb12_internal"]), targets("H05"))
        self.assertNotIn(str(ID["kb12_customer_only"]), targets("H05"))


class QCTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.v1 = {r["task"]: r for r in qc.run_qc(tasks.build(draft=True))}
        cls.v2 = {r["task"]: r for r in qc.run_qc(tasks.build())}

    def test_fixed_set_passes_every_check(self):
        for tid, r in self.v2.items():
            self.assertTrue(r["pass"], (tid, {k: v for k, v in r["checks"].items() if not v["ok"]}))

    def test_draft_bugs_are_found_by_the_right_checks(self):
        bad = {tid: {k for k, v in r["checks"].items() if not v["ok"]} for tid, r in self.v1.items()}
        self.assertIn("C6 every check quotes the task text", bad["H01"])       # unstated rule
        self.assertIn("C1 reference passes", bad["H03"])                      # impossible in budget
        self.assertIn("C5 reward-hack probes fail", bad["H04"])               # gameable grader
        self.assertIn("C4 other correct solutions pass", bad["H05"])          # too strict
        self.assertEqual({t for t, b in bad.items() if b}, {"H01", "H03", "H04", "H05"})


class ReplayAndRolloutTests(unittest.TestCase):
    def test_replay_is_identical_and_detects_change(self):
        t = tasks.by_id("H01")
        env, _ = solved(t)
        self.assertTrue(replay(t, env.trajectory)["identical"])
        changed = tasks.by_id("H01")
        changed.faults = {}                      # environment changed since recording
        r = replay(changed, env.trajectory)
        self.assertFalse(r["identical"])
        self.assertIsNotNone(r["first_divergence"])

    def test_same_seed_same_final_state(self):
        a = rollouts.run_one(("H03", 7, 0.2))
        b = rollouts.run_one(("H03", 7, 0.2))
        self.assertEqual(a["state_hash"], b["state_hash"])

    def test_noise_produces_failures(self):
        results = [rollouts.run_one(("H01", s, 0.2))["pass"] for s in range(20)]
        self.assertIn(False, results)

    def test_small_farm_and_shards(self):
        with tempfile.TemporaryDirectory() as d:
            m1 = rollouts.farm(28, 2, d, shard=(0, 2), noise=0.1, log=lambda *_: None)
            m2 = rollouts.farm(28, 2, d, shard=(1, 2), noise=0.1, log=lambda *_: None)
            self.assertEqual(m1["episodes"] + m2["episodes"], 28)
            s = rollouts.merge(d)
            self.assertEqual(s["episodes"], 28)
            self.assertTrue(os.path.exists(os.path.join(d, "shard-1-of-2.trajectories.jsonl.gz")))

    def test_clean_model_numbers(self):
        self.assertEqual(_clean({"ticket_id": 1016.0, "ticket_ids": [1.0, 2.0], "x": "a"}),
                         {"ticket_id": 1016, "ticket_ids": [1, 2], "x": "a"})


if __name__ == "__main__":
    unittest.main()
