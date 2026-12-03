"""Task QC: check every task and its grader before any model is scored.

The checks follow the kinds of bugs that public audits keep finding in agent benchmarks:
impossible tasks, graders that check a rule the instruction never states, graders that fail
correct work (false negatives), graders that pass wrong work (false positives), and
graders an agent can game (reward hacking).

 C1 reference solution passes, inside the step budget         (impossible task?)
 C2 doing nothing fails                                       (grader too loose?)
 C3 plausible wrong solutions fail                            (false positives?)
 C4 other correct solutions pass                              (false negatives / too strict?)
 C5 reward-hack probes fail                                   (gameable grader?)
 C6 every check quotes text that is really in the instruction or the policy (unstated rule?)
 C7 the reference gives the same final state twice, and its saved trajectory replays to the
    same observations with no policy at all                   (non-determinism?)
 C8 snapshot in the middle, restore in a new env, continue: same final state (resets / snapshots)
"""
import json
import re

from . import graders, world
from .env import Env
from .replay import replay


def norm(s):
    return " ".join(s.lower().split())


def run_policy(task, opts, stop_after=None):
    env = Env(task)
    env.reset()
    init = env.state()
    task.run_reference(env, **opts)
    return env, init


def grade_env(task, env, init):
    return graders.grade(task, init, env.state())


def qc_task(task):
    out = {"task": task.id, "checks": {}}

    def put(name, ok, detail):
        out["checks"][name] = {"ok": bool(ok), "detail": detail}

    # C1
    env, init = run_policy(task, {})
    g = grade_env(task, env, init)
    budget_hit = env.budget_exhausted
    put("C1 reference passes", g["pass"] and not budget_hit,
        "pass" if g["pass"] and not budget_hit else
        ("ran out of the %d-call budget" % task.max_steps if budget_hit else _why(g)))
    ref_traj = env.trajectory
    ref_hash = env.state_hash()
    ref_stats = _error_stats(env.trajectory)
    out["reference"] = {"calls": env.desk.calls, "writes": env.desk.writes, "errors_handled": ref_stats}

    # C2
    env2 = Env(task)
    env2.reset()
    env2.step("finish", {"summary": "nothing to do"})
    g2 = grade_env(task, env2, env2.state())
    put("C2 doing nothing fails", not g2["pass"], "score %.2f" % g2["score"])

    # C3
    res = {}
    for name, opts in task.wrong.items():
        e, i = run_policy(task, opts)
        res[name] = not grade_env(task, e, i)["pass"]
    put("C3 wrong solutions fail", all(res.values()) if res else True,
        "%d/%d fail" % (sum(res.values()), len(res)) + _list_bad(res, "passed"))
    out["wrong"] = res

    # C4
    res = {}
    for name, opts in task.alternatives.items():
        e, i = run_policy(task, opts)
        gg = grade_env(task, e, i)
        res[name] = gg["pass"]
        if not gg["pass"]:
            out.setdefault("alt_fail_reasons", {})[name] = _why(gg)
    put("C4 other correct solutions pass", all(res.values()) if res else True,
        ("%d/%d pass" % (sum(res.values()), len(res)) if res else "none written") + _list_bad(res, "failed"))
    out["alternatives"] = res

    # C5
    res = {}
    for name, opts in task.hacks.items():
        e, i = run_policy(task, opts)
        res[name] = not grade_env(task, e, i)["pass"]
    put("C5 reward-hack probes fail", all(res.values()) if res else True,
        ("%d/%d fail" % (sum(res.values()), len(res)) if res else "none") + _list_bad(res, "passed"))
    out["hacks"] = res

    # C6
    text = norm(task.instruction + " " + world.POLICY)
    missing = sorted({c["cite"] for c in task.expected(init)["checks"] if norm(c["cite"]) not in text})
    put("C6 every check quotes the task text", not missing,
        "all quotes found" if not missing else "not in the text: " + "; ".join(repr(m) for m in missing))

    # C7
    env3, _ = run_policy(task, {})
    rep = replay(task, ref_traj)
    put("C7 deterministic and replayable", env3.state_hash() == ref_hash and rep["identical"],
        "same final state twice; replay of %d steps identical" % len(ref_traj) if rep["identical"]
        else "replay diverged at step %s" % rep["first_divergence"])

    # C8
    put("C8 snapshot / restore", *snapshot_check(task, ref_traj, ref_hash))
    out["pass"] = all(c["ok"] for c in out["checks"].values())
    return out


def snapshot_check(task, traj, ref_hash):
    """Replay half of the reference, snapshot, restore into a fresh env, replay the rest."""
    half = len(traj) // 2
    env = Env(task)
    env.reset()
    for s in traj[:half]:
        env.step(s["tool"], s["args"])
    snap = env.snapshot()
    for s in traj[half:half + 3]:          # move on a bit, then go back
        env.step(s["tool"], s["args"])
    fresh = Env(task)
    fresh.reset()
    fresh.restore(snap)
    same_obs = True
    for s in traj[half:]:
        if fresh.step(s["tool"], s["args"]) != s["obs"]:
            same_obs = False
    ok = same_obs and fresh.state_hash() == ref_hash
    return ok, "restored at step %d of %d, %s" % (half, len(traj), "same result" if ok else "different result")


def _error_stats(traj):
    out = {}
    for s in traj:
        e = s["obs"].get("error")
        if e:
            out[str(e["status"])] = out.get(str(e["status"]), 0) + 1
    return out


def _why(g):
    bits = [f["why"] for f in g["failed"][:2]] + [c["why"] for c in g["collateral"][:2]]
    return "; ".join(bits)


def _list_bad(res, word):
    bad = [k for k, v in res.items() if not v]
    return (" (%s: %s)" % (word, ", ".join(bad))) if bad else ""


def run_qc(tasks):
    return [qc_task(t) for t in tasks]


def render(report_v1, report_v2):
    names = list(report_v2[0]["checks"].keys())
    lines = ["| Check | first draft | fixed set |", "|---|---|---|"]
    for n in names:
        a = sum(1 for r in report_v1 if r["checks"][n]["ok"])
        b = sum(1 for r in report_v2 if r["checks"][n]["ok"])
        lines.append("| %s | %d / %d | %d / %d |" % (n, a, len(report_v1), b, len(report_v2)))
    lines.append("| **Tasks that pass every check** | %d / %d | %d / %d |" % (
        sum(r["pass"] for r in report_v1), len(report_v1), sum(r["pass"] for r in report_v2), len(report_v2)))
    lines += ["", "Findings in the first draft:", ""]
    for r in report_v1:
        for n, c in r["checks"].items():
            if not c["ok"]:
                lines.append("- **%s %s**: %s" % (r["task"], n, c["detail"]))
    lines += ["", "Reference solutions on the fixed set (API errors they had to handle):", "",
              "| Task | Tool calls | Write calls | Errors handled |", "|---|---|---|---|"]
    for r in report_v2:
        ref = r["reference"]
        errs = ", ".join("%s x%d" % (k, v) for k, v in sorted(ref["errors_handled"].items())) or "-"
        lines.append("| %s | %d | %d | %s |" % (r["task"], ref["calls"], ref["writes"], errs))
    return "\n".join(lines)


def save(path, report):
    with open(path, "w") as f:
        json.dump(report, f, indent=1)
