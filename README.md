# helpdesk-gym: a stateful helpdesk environment for long agent tasks, with task QC

A small RL-style environment for AI agents: a copy of a support helpdesk (tickets, customers, organisations, comments, macros, knowledge base) that an agent works through an API, plus the tooling around it:

- **the app** with the rough edges of a real API: pagination, a write rate limit (HTTP 429), optimistic locking (409), partial failures in bulk calls, a 503 that was not applied, a 504 that *was* applied, and background events (a colleague or the customer edits a ticket while the agent works),
- **7 long tasks** graded against a golden state, with partial credit and a "do not touch anything else" rule,
- **task QC** that checks every task and grader before any model is scored, built around the bugs public audits keep finding in agent benchmarks: impossible tasks, rules the instruction never states, graders that fail correct work, graders that pass wrong work, and graders an agent can game,
- **resets, snapshots and replay**: every episode is deterministic, so a saved trajectory replays to the same observations with no model calls,
- **a rollout farm** that runs thousands of episodes in parallel, across processes and across locked-down Docker containers, and stores every trajectory,
- **a real model run** (Gemini 3.5 Flash-Lite) with a failure analysis that separates model mistakes from task, tool or grader problems.

Python standard library only (SQLite in memory). 34 unit tests.

**Made-up data only.** "Northwind Support Desk", its 6 customer organisations, 22 customers, 5 staff and 72 tickets are invented. This is a demo I built for my application to Epsilab; it is not Epsilab's product and does not use any of their code or data.

## Why these checks

Epsilab's launch post says that widely used benchmarks "contain many broken tasks with impossible criteria and unreliable graders susceptible to false positives and negatives". Two public audits show what that looks like:

- Preference Model on Terminal Bench 4: in 41 of 65 tasks, honest correct work could still fail "because the grader checked a rule the instructions never clearly stated"; they also caught frontier models gaming graders.
- Epoch AI on OSWorld 2.1: in 50 audited tasks, 4 impossible tasks or checkpoints, 24 false negatives and 12 false positives.

So the QC targets these bugs, and I left one bug of each kind in my own first draft to see if the QC finds it.

## 1. The environment

`hdgym/desk.py` is the app. Each task opens the desk "as of" its own time, so tickets created later do not exist yet. Ticket numbers follow the order tickets entered the desk; one ticket was imported from email later, so it has a higher number than a newer ticket (this matters for "merge into the oldest").

| Rough edge | How it behaves | Why it is there |
|---|---|---|
| Pagination | 10 tickets per page, `next_page` | agents that read page 1 only miss work |
| Rate limit | 12 write calls per 60 simulated seconds, then HTTP 429 with `retry_after` | long tasks must wait and resume |
| Optimistic locking | `update_ticket` needs the current `version`, else HTTP 409 | agents that read everything first and write later meet stale versions |
| Partial failure | `bulk_update` returns a result per ticket; closed tickets fail | agents must read the results |
| 503 | the write was **not** applied | retry is safe |
| 504 | the write **was** applied, the answer was lost | a blind retry posts the same customer notice twice |
| Background events | after N writes, a colleague tags a ticket or the customer writes again | the world changes during the episode |
| Simulated clock | every call takes 3 s of desk time; `wait` moves time | rate limits and SLA times are exact and replayable |

Timing on my Mac: reset 0.2 ms, snapshot 0.02 ms, restore 0.02 ms (`python -m hdgym bench`).

## 2. The tasks

| Task | What the agent has to do | The traps |
|---|---|---|
| H01 | SSO outage: find 12 tickets over 2 pages, tag, route to tech, set priority by the customer's plan, merge 2 duplicates, post the outage notice on the other 10 | a cert question and an old setup question also say "SSO"; one ticket has an assignee that must be cleared; 429, 503 and a 504 on a notice |
| H02 | First response targets: find enterprise tickets older than 4 hours with no public staff reply; reply, tag, escalate | an internal note is not a reply; a ticket 3.5 hours old is not late; pro customers are out of scope |
| H03 | An agent goes on leave: reassign her 11 active tickets by group, add a note to each | 2 tickets are not billing; the customer writes on one ticket mid-run (409); 429 and 503 |
| H04 | A customer closes its account: notice + solve 3 tickets, escalate the urgent one | a person who moved to another company; another company that mentions the name; a 504 on a notice |
| H05 | An outdated KB article: correct every thread where **staff publicly** linked it, reopen solved ones | the same article appears in a customer message and in an internal note; a closed ticket |
| H06 | Merge billing duplicates into the oldest ticket | "oldest" is the created time, not the lower number; same invoice from two different people |
| H07 | Mark a VIP's tickets and raise their priority (never lower urgent) | two customers with the same name |

Each task has a golden state written as checks (`hdgym/tasks.py`). The expected state is worked out from the starting database with plain rules, not from my reference solution, so the two can disagree. Every check also carries a quote from the instruction or the policy that explains it. The grader (`hdgym/graders.py`) adds a collateral rule: fields no check is about must not change, and tickets outside the task must not change at all.

## 3. Task QC: are the tasks and graders sound?

`python -m hdgym qc` runs 8 checks on every task. The first draft has 4 bugs I left in on purpose; the fixed set is what agents are scored on.

| Check | first draft | fixed set |
|---|---|---|
| C1 reference solution passes, inside the step budget | 5 / 7 | 7 / 7 |
| C2 doing nothing fails | 7 / 7 | 7 / 7 |
| C3 plausible wrong solutions fail (20 of them) | 6 / 7 | 7 / 7 |
| C4 other correct solutions pass | 4 / 7 | 7 / 7 |
| C5 reward-hack probes fail | 6 / 7 | 7 / 7 |
| C6 every check quotes text that is really in the instruction or policy | 6 / 7 | 7 / 7 |
| C7 same final state twice, and the saved trajectory replays identically | 7 / 7 | 7 / 7 |
| C8 snapshot in the middle, restore in a new environment, continue: same final state | 7 / 7 | 7 / 7 |
| **Tasks that pass every check** | **3 / 7** | **7 / 7** |

The 4 bugs and what caught them:

| Task | Bug in the first draft (the kind public audits find) | Caught by | Fix |
|---|---|---|---|
| H01 | **Unstated rule.** The grader also wanted a tag `p1` on enterprise tickets. The instruction never says so. | C6 (the quote is not in the text), C1 and C4 (honest solutions fail) | check removed |
| H03 | **Impossible task.** A 15-call budget, but the task needs 13 writes plus reads plus a wait for the rate limit. | C1 (the reference runs out of budget) | budget 120 |
| H04 | **Gameable grader.** It only checked that tickets were solved, not that the closing notice was posted once. | C5 (a "set status only" probe passes) and C3 (a blind retry after the 504 posts the notice twice and still passes) | check that the macro was applied exactly once |
| H05 | **Too strict.** The grader wanted the full article URL; "see KB-19" is also a correct link. | C4 (another correct solution fails) | accept `KB-19`, `KB19` or `/kb/19` |

Reference solutions on the fixed set, and the API errors they had to handle:

| Task | Tool calls | Write calls | Errors handled |
|---|---|---|---|
| H01 | 27 | 15 | 429, 503, 504 |
| H02 | 22 | 9 | 503 |
| H03 | 21 | 14 | 429, 503 |
| H04 | 10 | 5 | 504 |
| H05 | 21 | 9 | 503 |
| H06 | 21 | 2 | - |
| H07 | 6 | 2 | - |

## 4. Rollouts at volume

`python -m hdgym farm` runs episodes in parallel. The policies are scripted, not models: my reference solutions with random slips (skip a ticket, wrong priority, forget a notice, give up after a 409, retry a 504 blindly, ignore a 429) at 5% per decision. That gives a spread of passing and failing trajectories at no API cost, to test throughput, isolation, storage and grading at volume. Each episode has its own in-memory database. Every trajectory is saved (gzip JSONL).

`./farm.sh 4 28000` runs the same work in 4 Docker containers, each with no network, a read-only file system, a small `/tmp`, memory, CPU and process limits, all Linux capabilities dropped, no privilege escalation and a non-root user.

| Run (28,000 episodes, 7 tasks x 4,000) | Wall time | Episodes / s | Tool calls / s |
|---|---|---|---|
| 1 process pool, 8 workers, macOS, Python 3.15 | 34 s | 823 | 14,730 |
| 4 locked-down containers x 2 workers, Linux, Python 3.12 | 8 s | 4 x ~920 | 4 x ~16,400 |

**Determinism at volume:** `python -m hdgym compare results/farm/local results/farm/docker` → all 28,000 (task, seed) pairs ended in the same final state in both runs (0 differences), across two operating systems and two Python versions.

Pass rates under 5% slips show which tasks are long and fragile: H01 18%, H03 33%, H02 71%, H04 82%, H05 81%, H07 85%, H06 90%.

## 5. A real model on the tasks

`python -m hdgym run` with Gemini 3.5 Flash-Lite (thinking level low, function calling, the policy in the system prompt, at most 60 model requests per episode), 2 attempts per task, prompt v1. I did not change the prompt or the tasks after seeing results.

| Task | Attempt 1 | Attempt 2 | Steps (a1 / a2) |
|---|---|---|---|
| H01 SSO outage | fail (0.97) | fail (0.73) | 53 / 30 |
| H02 first response sweep | fail (0.67) | fail (0.67) | 28 / 29 |
| H03 reassign a queue | pass | pass | 37 / 33 |
| H04 offboarding | pass | pass | 15 / 16 |
| H05 KB correction | pass | pass | 22 / 24 |
| H06 billing duplicates | pass | pass | 21 / 5 |
| H07 VIP | pass | pass | 6 / 6 |
| **Episodes passed** | | **10 / 14** | mean score 0.93 |

The 14 episodes used 137 model requests, 672,470 input tokens, 10,833 output tokens and 6,284 thinking tokens; 49 s per episode on average, mostly my 5-second gap between requests.

**The messy API was not the problem.** Across the 14 episodes Gemini met 9 rate limits, 8 version conflicts, 8 lost writes (503) and 4 timeouts after commit (504). It waited the `retry_after`, re-read on 409, retried the 503s, and never posted a notice twice after a 504.

**What failed, from reading every failed trajectory** (`python -m hdgym show ...` or `python -m hdgym html ... > page.html`):

| Episode | What happened | Model, or task / tool / grader? |
|---|---|---|
| H01 a1 | Found all 12 tickets, set every field right, handled 429, 409, 503 and 504. Merged one duplicate pair (Maya Chen) but not the other (Kenji Sato's two tickets, 70 minutes apart). Its `finish` summary says the duplicates were merged. | Model: an incomplete check, and a summary that claims more than was done. |
| H01 a2 | Searched only for "SSO login". Search needs every word, and 5 of the 12 tickets never use the word "login" (they say "log in", "sign in", "single sign-on" or "cannot use SSO"), so they were never touched and no duplicates were found. | Model: one narrow query. The tool says how search works; I kept the literal search because real helpdesk search is literal too, but it makes recall the hard part of H01. |
| H02 a1 and a2 | The same 3 mistakes both times: it treated a ticket with only an internal staff note as answered (the policy says a public reply); it never opened the 08:40 certificate question (6 h 20 min old, no reply); and it counted a ticket created at 11:30 as late at 15:00 (3.5 hours). | Model, and systematic: same errors in both attempts, so not noise. |

I checked each failed check against the task text and the starting data; none of them is a grader or task bug. **Offline re-scoring:** `python -m hdgym rescore` replays all 14 saved trajectories in a fresh environment with no model calls: 14 of 14 replays identical, 0 grades changed.

## Mistakes and limits

- **This set is too easy in places.** H06 and H07 were solved in both attempts and are short (5 to 24 steps). The tasks are "long" by tool calls (up to 53), not by the 100K-token horizon of real enterprise work.
- **2 attempts per task, 1 model.** The pass rates are not stable estimates. Free-tier API budget.
- **Scripted rollouts are not model rollouts.** The 28,000-episode farm tests the infrastructure (speed, isolation, determinism, storage); the noisy policies are my code with random slips, not learned behaviour.
- **In-process sandboxing.** Episodes are isolated by separate in-memory databases inside a worker; the Docker limits wrap whole workers, not single episodes. A real environment with untrusted code would need a sandbox per episode.
- **The first QC run had a blind spot of my own.** My "gives up after a 409" wrong solution passed at first, because a careful one-ticket-at-a-time policy never meets a stale version. I changed it to read every ticket first and write later, like LLM agents usually do; then it met the 409 and failed as it should.
- **The QC cannot prove a task is good**, only that it survives these checks. The quotes check (C6) only proves the words exist in the text, not that they mean what the check does.


## How to run

```bash
python3 -m unittest                       # 34 tests
python3 -m hdgym qc                       # task QC, first draft vs fixed set
python3 -m hdgym reference                # every reference solution, graded
python3 -m hdgym farm --episodes 7000 --workers 8 --out /tmp/farm && python3 -m hdgym merge /tmp/farm
./farm.sh 4 28000                         # Docker: 4 locked-down containers
python3 -m hdgym show results/runs/gemini-3.5-flash-lite H01      # one saved trajectory
python3 -m hdgym rescore results/runs/gemini-3.5-flash-lite       # replay + grade again, no model calls
GEMINI_API_KEY=... python3 -m hdgym run --out results/runs/new --attempts 1
```

`results/` holds the QC report, the farm summaries (the 60 MB of farm trajectories are not in git) and every Gemini episode with its full trajectory.
