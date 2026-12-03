"""Replay a saved trajectory in a fresh environment, with no policy and no model calls.

Every recorded tool call is sent again. The environment is deterministic (simulated clock,
scheduled faults and events), so the observations must come back the same. If they do not,
the environment or the task changed since the trajectory was recorded, and the first
different step is reported.
"""
from .env import Env


def replay(task, trajectory):
    env = Env(task)
    env.reset()
    first = None
    for s in trajectory:
        obs = env.step(s["tool"], s["args"])
        if first is None and obs != s["obs"]:
            first = s["i"]
    return {"identical": first is None, "first_divergence": first, "steps": len(trajectory),
            "state_hash": env.state_hash(), "env": env}
