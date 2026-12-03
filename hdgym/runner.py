"""Run an agent on the task set, save every episode, summarise, re-score offline, show one."""
import json
import os
import time

from . import graders, tasks
from .env import Env
from .replay import replay


def episodes_path(run_dir):
    return os.path.join(run_dir, "episodes.jsonl")


def load(run_dir):
    p = episodes_path(run_dir)
    if not os.path.exists(p):
        return []
    with open(p) as f:
        return [json.loads(l) for l in f if l.strip()]


def run_suite(agent, task_list, attempts, run_dir, meta=None, log=print):
    os.makedirs(run_dir, exist_ok=True)
    done = {(e["task"], e["attempt"]) for e in load(run_dir)}
    with open(os.path.join(run_dir, "run_meta.json"), "w") as f:
        json.dump(meta or {}, f, indent=1)
    for attempt in range(1, attempts + 1):
        for task in task_list:
            if (task.id, attempt) in done:
                continue
            env = Env(task)
            t0 = time.time()
            res = agent.solve(env, note="%s a%d" % (task.id, attempt))
            init = Env(task)
            init.reset()
            g = graders.grade(task, init.state(), env.state())
            ep = {"task": task.id, "attempt": attempt, "stop": res["stop"], "turns": res.get("turns"),
                  "error": res.get("error"), "usage": res["usage"], "pass": g["pass"], "score": g["score"],
                  "grade": g, "steps": len(env.trajectory), "seconds": round(time.time() - t0, 1),
                  "trajectory": env.trajectory, "model_text": res.get("model_text", [])[-5:]}
            with open(episodes_path(run_dir), "a") as f:
                f.write(json.dumps(ep) + "\n")
            log("%s a%d: %s score %.2f, %d steps, %d model requests, stop=%s" % (
                task.id, attempt, "PASS" if g["pass"] else "fail", g["score"], len(env.trajectory),
                res["usage"]["requests"], res["stop"]))
            if res["stop"] in ("budget", "daily_quota"):
                log("stopping: %s" % res.get("error"))
                return
    return summarize(run_dir)


def summarize(run_dir, rescored=False):
    eps = load(run_dir)
    by_task = {}
    for e in eps:
        g = e.get("rescore") if rescored and e.get("rescore") else e["grade"]
        by_task.setdefault(e["task"], []).append((e, g))
    rows = []
    for tid in sorted(by_task):
        items = sorted(by_task[tid], key=lambda x: x[0]["attempt"])
        rows.append({"task": tid, "attempts": len(items),
                     "pass": [g["pass"] for _, g in items], "score": [g["score"] for _, g in items],
                     "steps": [e["steps"] for e, _ in items], "requests": [e["usage"]["requests"] for e, _ in items],
                     "stop": [e["stop"] for e, _ in items]})
    n = sum(r["attempts"] for r in rows)
    summary = {"episodes": n, "passed": sum(sum(r["pass"]) for r in rows),
               "mean_score": round(sum(sum(r["score"]) for r in rows) / n, 3) if n else 0,
               "tokens": {k: sum(e["usage"][k] for e in eps) for k in ("prompt_tokens", "output_tokens",
                                                                      "thought_tokens", "requests")},
               "tasks": rows}
    with open(os.path.join(run_dir, "summary%s.json" % ("_rescored" if rescored else "")), "w") as f:
        json.dump(summary, f, indent=1)
    return summary


def rescore(run_dir):
    """Grade the saved trajectories again with the current graders. No model calls: each
    trajectory is replayed in a fresh environment to rebuild the final state."""
    eps = load(run_dir)
    changed = []
    for e in eps:
        task = tasks.by_id(e["task"])
        rep = replay(task, e["trajectory"])
        init = Env(task)
        init.reset()
        g = graders.grade(task, init.state(), rep["env"].state())
        e["rescore"] = g
        e["replay_identical"] = rep["identical"]
        if g["pass"] != e["grade"]["pass"]:
            changed.append((e["task"], e["attempt"], e["grade"]["pass"], g["pass"]))
    with open(episodes_path(run_dir), "w") as f:
        for e in eps:
            f.write(json.dumps(e) + "\n")
    return {"episodes": len(eps), "replays_identical": sum(e["replay_identical"] for e in eps),
            "changed": changed, "summary": summarize(run_dir, rescored=True)}


def show(run_dir, task_id, attempt=1, width=160):
    for e in load(run_dir):
        if e["task"] == task_id and e["attempt"] == attempt:
            lines = ["%s attempt %d: %s, score %.2f, stop=%s" % (task_id, attempt, "PASS" if e["grade"]["pass"]
                                                                  else "FAIL", e["grade"]["score"], e["stop"])]
            for s in e["trajectory"]:
                obs = json.dumps(s["obs"])
                lines.append("%3d %s %s %s\n      -> %s" % (s["i"], s["t"][11:19], s["tool"],
                                                          json.dumps(s["args"])[:width], obs[:width]))
            for f in e["grade"]["failed"]:
                lines.append("FAILED CHECK #%s %s %s: %s" % (f["ticket"], f["kind"], f["arg"], f["why"]))
            for c in e["grade"]["collateral"]:
                lines.append("COLLATERAL #%s: %s" % (c["ticket"], c["why"]))
            return "\n".join(lines)
    return "no such episode"
