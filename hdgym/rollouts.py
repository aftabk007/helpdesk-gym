"""Run many episodes in parallel and save every trajectory.

The policies here are scripted, not models: the reference solution with random "slips"
(skip a ticket, wrong priority, forget a notice, give up after a 409, retry a 504 without
reading, ignore a 429...). That gives a spread of passing and failing trajectories at no API
cost, which is what the infrastructure needs to be tested with: throughput, isolation,
determinism, storage and grading at volume.

Each episode gets its own in-memory database, so episodes cannot see each other. Work can be
split across processes (--workers) and across containers (--shard i/k, see farm.sh).
"""
import gzip
import json
import multiprocessing as mp
import os
import time

from . import graders, tasks
from .env import Env


def episode_plan(n, shard=(0, 1), noise=0.15, base_seed=1000):
    """Deterministic list of (task_id, seed). Shard i of k takes every k-th episode."""
    ids = [t.id for t in tasks.build()]
    plan = [(ids[i % len(ids)], base_seed + i) for i in range(n)]
    i, k = shard
    return [(tid, seed, noise) for j, (tid, seed) in enumerate(plan) if j % k == i]


_TASKS = None


def _task(tid):
    global _TASKS
    if _TASKS is None:
        _TASKS = {t.id: t for t in tasks.build()}
    return _TASKS[tid]


def run_one(item):
    tid, seed, noise = item
    task = _task(tid)
    t0 = time.perf_counter()
    env = Env(task)
    env.reset()
    init = env.state()
    task.run_reference(env, seed=seed, noise=noise)
    g = graders.grade(task, init, env.state())
    errors = {}
    for s in env.trajectory:
        e = s["obs"].get("error")
        if e:
            errors[str(e["status"])] = errors.get(str(e["status"]), 0) + 1
    return {"task": tid, "seed": seed, "noise": noise, "pass": g["pass"], "score": g["score"],
            "steps": len(env.trajectory), "writes": env.desk.writes, "errors": errors,
            "failed": [f["why"] for f in g["failed"]][:5] + [c["why"] for c in g["collateral"]][:3],
            "state_hash": env.state_hash(), "seconds": round(time.perf_counter() - t0, 4),
            "trajectory": env.trajectory}


def farm(n, workers, out_dir, shard=(0, 1), noise=0.15, keep_trajectories=True, log=print):
    os.makedirs(out_dir, exist_ok=True)
    plan = episode_plan(n, shard, noise)
    name = "shard-%d-of-%d" % (shard[0] + 1, shard[1])
    traj_path = os.path.join(out_dir, name + ".trajectories.jsonl.gz")
    rec_path = os.path.join(out_dir, name + ".episodes.jsonl")
    t0 = time.perf_counter()
    steps = 0
    done = 0
    ctx = mp.get_context("fork") if hasattr(os, "fork") else mp.get_context()
    with ctx.Pool(workers) as pool, open(rec_path, "w") as rec, \
            (gzip.open(traj_path, "wt") if keep_trajectories else open(os.devnull, "w")) as tr:
        for r in pool.imap_unordered(run_one, plan, chunksize=8):
            traj = r.pop("trajectory")
            steps += r["steps"]
            done += 1
            rec.write(json.dumps(r) + "\n")
            if keep_trajectories:
                tr.write(json.dumps({"task": r["task"], "seed": r["seed"], "steps": traj}) + "\n")
            if done % 500 == 0:
                log("  %d / %d episodes" % (done, len(plan)))
    secs = time.perf_counter() - t0
    meta = {"shard": name, "episodes": done, "steps": steps, "workers": workers, "noise": noise,
            "seconds": round(secs, 2), "episodes_per_second": round(done / secs, 1),
            "steps_per_second": round(steps / secs, 1),
            "trajectory_file_bytes": os.path.getsize(traj_path) if keep_trajectories else 0}
    with open(os.path.join(out_dir, name + ".meta.json"), "w") as f:
        json.dump(meta, f, indent=1)
    return meta


def merge(out_dir):
    """Combine shard files into one summary."""
    recs, metas = [], []
    for fn in sorted(os.listdir(out_dir)):
        if fn.endswith(".episodes.jsonl"):
            with open(os.path.join(out_dir, fn)) as f:
                recs += [json.loads(l) for l in f]
        if fn.endswith(".meta.json"):
            with open(os.path.join(out_dir, fn)) as f:
                metas.append(json.load(f))
    per = {}
    for r in recs:
        p = per.setdefault(r["task"], {"episodes": 0, "passed": 0, "score_sum": 0.0, "steps": 0, "errors": {}})
        p["episodes"] += 1
        p["passed"] += r["pass"]
        p["score_sum"] += r["score"]
        p["steps"] += r["steps"]
        for k, v in r["errors"].items():
            p["errors"][k] = p["errors"].get(k, 0) + v
    summary = {"episodes": len(recs), "shards": len(metas),
               "wall_seconds_max": max([m["seconds"] for m in metas] or [0]),
               "per_task": {k: {"episodes": v["episodes"], "pass_rate": round(v["passed"] / v["episodes"], 3),
                                "mean_score": round(v["score_sum"] / v["episodes"], 3),
                                "mean_steps": round(v["steps"] / v["episodes"], 1), "errors": v["errors"]}
                            for k, v in sorted(per.items())},
               "shard_meta": metas}
    with open(os.path.join(out_dir, "summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    return summary


def bench_reset(task_id="H01", n=200):
    """How long reset, snapshot and restore take for one environment (milliseconds)."""
    task = tasks.by_id(task_id)
    env = Env(task)
    t0 = time.perf_counter()
    for _ in range(n):
        env.reset()
    reset_ms = (time.perf_counter() - t0) / n * 1000
    snap = env.snapshot()
    t0 = time.perf_counter()
    for _ in range(n):
        env.snapshot()
    snap_ms = (time.perf_counter() - t0) / n * 1000
    t0 = time.perf_counter()
    for _ in range(n):
        env.restore(snap)
    restore_ms = (time.perf_counter() - t0) / n * 1000
    return {"task": task_id, "tickets": len(env.state()), "reset_ms": round(reset_ms, 2),
            "snapshot_ms": round(snap_ms, 2), "restore_ms": round(restore_ms, 2)}


def compare_runs(dir_a, dir_b):
    """Same (task, seed) must give the same final state in both runs (e.g. local vs Docker)."""
    def load(d):
        out = {}
        for fn in os.listdir(d):
            if fn.endswith(".episodes.jsonl"):
                with open(os.path.join(d, fn)) as f:
                    for l in f:
                        r = json.loads(l)
                        out[(r["task"], r["seed"])] = r["state_hash"]
        return out
    a, b = load(dir_a), load(dir_b)
    common = set(a) & set(b)
    diff = [k for k in common if a[k] != b[k]]
    return {"in_both": len(common), "only_a": len(set(a) - set(b)), "only_b": len(set(b) - set(a)),
            "different_final_state": len(diff)}
