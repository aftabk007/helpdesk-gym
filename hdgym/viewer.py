"""A static HTML page for one saved episode: every step, the API errors, the failed checks and
a per-ticket diff between the start and the end state. Open it in any browser."""
import html
import json

from . import graders, tasks, world
from .env import Env
from .replay import replay

CSS = """
:root{--bg:#fff;--fg:#1d1d1f;--mute:#6b6b70;--line:#e3e3e6;--ok:#1a7f37;--bad:#c62828;--warn:#9a6700;--chip:#f3f3f5}
@media (prefers-color-scheme:dark){:root{--bg:#141416;--fg:#ececf0;--mute:#9a9aa2;--line:#2c2c31;--ok:#57c47a;--bad:#ff7b72;--warn:#e3b341;--chip:#1f1f23}}
body{background:var(--bg);color:var(--fg);font:14px/1.45 -apple-system,Segoe UI,Roboto,sans-serif;margin:0;padding:24px 16px;max-width:1100px;margin:auto}
h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:28px 0 8px;border-bottom:1px solid var(--line);padding-bottom:4px}
.mute{color:var(--mute)}.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--warn)}
table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid var(--line);padding:5px 6px;vertical-align:top;text-align:left}
code,pre{font:12px/1.4 ui-monospace,Menlo,monospace}pre{white-space:pre-wrap;word-break:break-word;margin:0}
.chip{background:var(--chip);border-radius:4px;padding:1px 6px;font-size:12px}
details summary{cursor:pointer}
"""


def _short(obj, n=220):
    s = json.dumps(obj)
    return s if len(s) <= n else s[:n] + " ..."


def page(run_dir, task_id, attempt=1):
    from .runner import load
    ep = next(e for e in load(run_dir) if e["task"] == task_id and e["attempt"] == attempt)
    task = tasks.by_id(task_id)
    init_env = Env(task)
    init_env.reset()
    init = init_env.state()
    rep = replay(task, ep["trajectory"])
    final = rep["env"].state()
    g = graders.grade(task, init, final)
    keys = {str(v): k for k, v in world.TICKET_IDS.items()}
    out = ["<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>",
           "<title>%s attempt %d</title><style>%s</style>" % (task_id, attempt, CSS),
           "<h1>%s, attempt %d: <span class=%s>%s</span> (score %.2f)</h1>" % (
               task_id, attempt, "ok" if g["pass"] else "bad", "PASS" if g["pass"] else "FAIL", g["score"]),
           "<div class=mute>%s. %d steps, %d model requests, stop: %s. Replay with no model calls: %s.</div>" % (
               html.escape(task.title), len(ep["trajectory"]), ep["usage"]["requests"], ep["stop"],
               "identical" if rep["identical"] else "diverged at step %s" % rep["first_divergence"]),
           "<h2>Task</h2><p>%s</p>" % html.escape(task.instruction)]
    out.append("<h2>Failed checks (%d of %d) and collateral changes (%d)</h2>" % (
        len(g["failed"]), g["checks_total"], len(g["collateral"])))
    if not g["failed"] and not g["collateral"]:
        out.append("<p class=ok>None.</p>")
    out.append("<table>")
    for f in g["failed"]:
        out.append("<tr><td class=bad>check</td><td>#%s <span class=chip>%s</span></td><td>%s %s</td><td>%s</td></tr>" % (
            f["ticket"], keys.get(f["ticket"], ""), f["kind"], html.escape(str(f["arg"])), html.escape(f["why"])))
    for c in g["collateral"]:
        out.append("<tr><td class=warn>collateral</td><td>#%s <span class=chip>%s</span></td><td></td><td>%s</td></tr>" % (
            c["ticket"], keys.get(c["ticket"], ""), html.escape(c["why"])))
    out.append("</table><h2>Steps</h2><table><tr><th>#</th><th>desk time</th><th>tool</th><th>arguments</th><th>result</th></tr>")
    for s in ep["trajectory"]:
        err = s["obs"].get("error")
        cls = "bad" if err else ""
        res = ("HTTP %s: %s" % (err["status"], err["message"])) if err else _short(s["obs"])
        out.append("<tr><td>%d</td><td>%s</td><td><code>%s</code></td><td><pre>%s</pre></td><td class='%s'><pre>%s</pre></td></tr>" % (
            s["i"], s["t"][11:19], s["tool"], html.escape(_short(s["args"], 300)), cls, html.escape(res)))
    out.append("</table><h2>What changed, per ticket</h2><table><tr><th>ticket</th><th>field</th><th>start</th><th>end</th></tr>")
    for tid in sorted(final, key=int):
        a, b = init.get(tid), final[tid]
        if a is None:
            continue
        for f in ("status", "priority", "group", "assignee_id", "merged_into", "tags"):
            if a[f] != b[f]:
                out.append("<tr><td>#%s <span class=chip>%s</span></td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                    tid, keys.get(tid, ""), f, html.escape(json.dumps(a[f])), html.escape(json.dumps(b[f]))))
        for c in b["comments"][len(a["comments"]):]:
            who = "agent" if c["origin"] == "agent" else "background event"
            out.append("<tr><td>#%s <span class=chip>%s</span></td><td>new %s comment (%s)</td><td></td><td>%s</td></tr>" % (
                tid, keys.get(tid, ""), "public" if c["public"] else "internal", who, html.escape(c["body"][:160])))
    out.append("</table>")
    return "\n".join(out)
