"""Command line.

  python -m hdgym qc                         task QC on the first draft and the fixed set
  python -m hdgym reference                  run and grade every reference solution
  python -m hdgym farm --episodes 7000 --workers 8 --out results/farm/local [--shard 1/4]
  python -m hdgym merge results/farm/local   combine shard files into summary.json
  python -m hdgym compare DIR_A DIR_B        same task + seed must give the same final state
  python -m hdgym bench                      reset / snapshot / restore timing
  python -m hdgym run --env-file .env --out results/runs/NAME [--attempts 1] [--tasks H01,H02]
  python -m hdgym rescore results/runs/NAME  replay saved trajectories and grade again (no model calls)
  python -m hdgym show results/runs/NAME H01 [attempt]
  python -m hdgym html results/runs/NAME H01 [attempt] > episode.html   (trajectory viewer)
"""
import argparse
import json
import os
import sys

from . import qc, rollouts, runner, tasks
from .env import Env
from . import graders


def main(argv=None):
    ap = argparse.ArgumentParser(prog="hdgym")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("qc")
    p.add_argument("--out", default="results/qc")
    sub.add_parser("reference")
    p = sub.add_parser("farm")
    p.add_argument("--episodes", type=int, default=7000)
    p.add_argument("--workers", type=int, default=os.cpu_count() or 2)
    p.add_argument("--noise", type=float, default=0.05)
    p.add_argument("--shard", default="1/1")
    p.add_argument("--out", required=True)
    p.add_argument("--no-trajectories", action="store_true")
    p = sub.add_parser("merge")
    p.add_argument("dir")
    p = sub.add_parser("compare")
    p.add_argument("a")
    p.add_argument("b")
    sub.add_parser("bench")
    p = sub.add_parser("run")
    p.add_argument("--env-file")
    p.add_argument("--out", required=True)
    p.add_argument("--attempts", type=int, default=1)
    p.add_argument("--tasks", default="")
    p.add_argument("--model", default="gemini-3.5-flash-lite")
    p.add_argument("--cap", type=int, default=350)
    p.add_argument("--max-requests", type=int, default=None)
    p.add_argument("--max-turns", type=int, default=60)
    p = sub.add_parser("rescore")
    p.add_argument("dir")
    p = sub.add_parser("show")
    p.add_argument("dir")
    p.add_argument("task")
    p.add_argument("attempt", nargs="?", type=int, default=1)
    p = sub.add_parser("html")
    p.add_argument("dir")
    p.add_argument("task")
    p.add_argument("attempt", nargs="?", type=int, default=1)
    a = ap.parse_args(argv)

    if a.cmd == "qc":
        os.makedirs(a.out, exist_ok=True)
        v1 = qc.run_qc(tasks.build(draft=True))
        v2 = qc.run_qc(tasks.build())
        qc.save(os.path.join(a.out, "draft.json"), v1)
        qc.save(os.path.join(a.out, "fixed.json"), v2)
        md = qc.render(v1, v2)
        with open(os.path.join(a.out, "report.md"), "w") as f:
            f.write(md + "\n")
        print(md)
        return 0 if all(r["pass"] for r in v2) else 1
    if a.cmd == "reference":
        ok = True
        for t in tasks.build():
            env = Env(t)
            env.reset()
            init = env.state()
            t.run_reference(env)
            g = graders.grade(t, init, env.state())
            ok &= g["pass"]
            print("%s %s  %d/%d checks, %d tool calls" % (t.id, "PASS" if g["pass"] else "FAIL",
                                                          g["checks_passed"], g["checks_total"], env.desk.calls))
        return 0 if ok else 1
    if a.cmd == "farm":
        i, k = [int(x) for x in a.shard.split("/")]
        meta = rollouts.farm(a.episodes, a.workers, a.out, shard=(i - 1, k), noise=a.noise,
                             keep_trajectories=not a.no_trajectories)
        print(json.dumps(meta, indent=1))
        return 0
    if a.cmd == "merge":
        print(json.dumps(rollouts.merge(a.dir), indent=1))
        return 0
    if a.cmd == "compare":
        print(json.dumps(rollouts.compare_runs(a.a, a.b), indent=1))
        return 0
    if a.cmd == "bench":
        print(json.dumps(rollouts.bench_reset(), indent=1))
        return 0
    if a.cmd == "run":
        from .agent import GeminiAgent, PROMPT_VERSION
        from .gemini import Budget, GeminiClient, load_api_key
        key = load_api_key(a.env_file)
        budget = Budget(os.path.join("results", "gemini_requests.json"), cap=a.cap, session_limit=a.max_requests)
        client = GeminiClient(key, budget, model=a.model, min_interval=5.0)
        agent = GeminiAgent(client, max_turns=a.max_turns)
        wanted = [x for x in a.tasks.split(",") if x]
        tl = [t for t in tasks.build() if not wanted or t.id in wanted]
        meta = {"model": a.model, "thinking": client.thinking, "prompt": PROMPT_VERSION,
                "max_turns": a.max_turns, "attempts": a.attempts, "tasks": [t.id for t in tl]}
        s = runner.run_suite(agent, tl, a.attempts, a.out, meta=meta)
        print(json.dumps(s or runner.summarize(a.out), indent=1))
        return 0
    if a.cmd == "rescore":
        r = runner.rescore(a.dir)
        print(json.dumps({k: v for k, v in r.items() if k != "summary"}, indent=1))
        return 0
    if a.cmd == "show":
        print(runner.show(a.dir, a.task, a.attempt))
        return 0
    if a.cmd == "html":
        from .viewer import page
        print(page(a.dir, a.task, a.attempt))
        return 0


if __name__ == "__main__":
    sys.exit(main())
