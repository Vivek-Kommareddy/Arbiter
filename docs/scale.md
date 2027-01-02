# Running at volume

Arbiter is sized for 500 responses an hour (about 12,000 a day). This page says what was built for
that, what was measured, and what the measurement does not cover.

## What was built

| Piece | Where | What it does |
|---|---|---|
| Work queue | `core/queue.py`, tables `work`, `work_runs` | One row per case; holding the row is holding the case, so no two workers, in one job or in three, work the same case. Workers claim by lease. The lease is checked before every step and before every call to Genie, the verifier or a model, so a worker that lost its case stops at its next call; one call is capped well under the lease. Cases go before checks of benchmark questions. The most important case goes first, and an hour of waiting counts as much as twice the priority, so none waits for ever. A failed attempt waits 30 s, 1 min, 2 min, then the case is set aside for a person with an alert. The same cap applies when a worker dies. A case waiting for a person is not polled. |
| Parallel workers | `databricks.yml` (`worker_1` to `worker_3`), `queue.workers` | Three worker tasks, every 10 minutes, in a job of their own, so a long queue never holds up intake. A worker takes no new case after 8 minutes. Add tasks to add capacity. |
| People's decisions | `core/pipeline.py carry_on`, `approvals.nudge` | A review, an approval or a fix that was sent late puts the case back in the queue. In a workspace the app never does agent work and never sends: it records the decision and a worker acts on it at its next run (within 10 minutes). When a worker finishes a case it looks once more for a change that landed meanwhile. |
| Sending once | `core/approvals.py handoff` | A worker claims an approved fix before sending it. Three workers seeing the same fix send it once. A delivered send is written to the append-only log first, so if the next write fails the fix is finished from that record and not sent again. A failed send is tried three times, then alerts. A send interrupted before delivery was recorded is never repeated without a person. |
| Outages | `core/breaker.py`, `core/queue.py postpone`, `core/platform.py Unavailable` | Throttling and timeouts are retried with a growing wait. After five failures in a row, or three that reach over a quarter of an hour, nothing calls that service until a pause is over; then one case tries. The failures are counted in the store, across worker runs. A case that met an outage waits with its attempts untouched. One alert per outage. An outage is never recorded as an answer and never counts against an agent. |
| Steps cut short | `core/intents.py`, `core/reconcile.py` | A step that writes several rows is written down first, so the next worker finishes it. An hourly task checks ten rules about the tables, repairs what follows from the record and reports the rest. |
| Copies | `core/backup.py`, `migrations/` | A nightly copy of every table, a way back that sends nothing by itself, and numbered schema changes. |
| Finding a failure | `core/obs.py` | One line in the job log per failure, with a reference that is also on the case: kind of error, files and lines, never its text. Time and statements per step in `spans`. |
| Fewer statements | `board/messages.buffered`, `core/store.py` | An investigation's messages and belief trail are written in one statement each. The records of reruns and their cost wait until the worker writes anything else, and go out together. Settings are cached for 3 seconds. Intake writes in bulk. |
| Statement limits | `core/store.py` | Inserts and long lists are split so no statement outgrows the connector's parameter limit. On Delta, insert-or-update is one atomic `MERGE`. |
| Late rows and restarts | `intake/pipeline.py` | Each run re-reads 30 minutes behind its checkpoint. A run that dies half-way is completed by the next run: cases are opened before signals are stored, and the checkpoint moves last. The first run starts 3 days back (`intake.first_run_days`), not at the beginning of the table. |
| Grouping | `intake/cluster.py`, table `clusters` | A reworded complaint joins the open case for the same problem. Time windows, numbers and distinctive words must match exactly. |
| Budget and alerts | tables `spend`, `alerts` | Spend is a ledger summed on read; alerts are one row each. Workers writing at the same moment never overwrite each other. |
| Health | `core/health.py`, System health screen, `slo:` | Throughput, the oldest case that should be moving and is not, time to verdict, statements and cost per investigation, checked hourly. Measured on the cases, so workers that are not running show as a breach, as do intake that has stopped and a case left at the proof step with nothing waiting for anyone. |
| Evaluation gate | `core/evals.py`, Quality screen | Confirmed cases are frozen with their evidence. A proposed change is scored against the current rules on the same cases and refused if accuracy falls by more than two points or more wrong verdicts would skip review. The nightly run is compared case by case with the last thirty accepted runs: it fails when cases they got right are now wrong, not when a newly labelled hard case lowers the score. |
| Schema upgrades | `Store.ensure_schema`, `jobs/run.py` | Setup adds new tables and columns and records a schema version. Jobs refuse to run on an older schema. |
| Load test | `jobs/loadtest.py` | Generates invented traffic at a stated rate and measures whether Arbiter keeps up. |

## The load test

```
python -m jobs.loadtest --rate 500 --hours 3 --workers 4 --statement-ms 25 --call-ms 300
```

It runs only on the simulator, on invented data, in a throwaway database. The two delays stand in
for a SQL warehouse (25 ms per statement) and for Genie and model calls (300 ms per call). The last
recorded result is in `docs/loadtest-result.json` and is shown on the System health screen.

Recorded run (simulator, 4 workers, delays as above):

| Hour | Responses | Complaints | Problems opened | Joined an open problem | Intake | Queue | Failed tries |
|---|---|---|---|---|---|---|---|
| 1 (includes 30 days of backlog) | 1,419 | 116 | 79 | 116 | 24 s | 539 s | 0 |
| 2 | 510 | 96 | 11 | 90 | 10 s | 97 s | 0 |
| 3 | 519 | 105 | 15 | 96 | 12 s | 69 s | 0 |

- Arbiter was busy for about 7% of each hour on the simulator. (Run on 31 December on the code after the fifth pass.)
- One full investigation took about 16 seconds with the delays (95th percentile
  46 seconds) and about 181 statements (95th percentile 258). Four workers clear
  about 600 work items an hour.
- 317 complaints became 105 problems; 302 complaints joined a problem that was
  already open.
- 92 of 95 verdicts matched the invented answer key. Nothing was set aside and
  no attempt failed.

The capacity limit is investigations, not responses: reading and scoring a
response costs about one statement, an investigation about 180. If a day brings
far more distinct problems than this mix, add worker tasks.

A week of more complaints than planned, played against the queue alone with simulated time
(`ARBITER_DEEP=1 python -m pytest -s tests/reliability/test_flood.py`): at twice the planned rate no case
waited; at five times the longest wait was 1.8 hours. At twenty times 24,839 cases were waiting at the
end and the queue needed 461 more hours to empty: none was lost, and the priority of a case
no longer mattered, because after days an hour of waiting outweighs it. That load needs more worker tasks.

## What this does not show

- **Nothing here has run on a real workspace.** The 25 ms per statement is a
  guess that suits reads. On Delta every `UPDATE` is a commit that can take a
  second or more, and one investigation makes dozens of them. The capacity
  figure above is the simulator's and does not transfer. See U25, U26 and U30 in
  `docs/untested.md`.
- The simulator's answer key is clean, so the evaluation scorecard reads close
  to 100%. On real traffic it will not, and that is the point of having it.

## If the warehouse is too slow

The queue and the live board (cases, work, fixes, findings, messages) are many
small reads and writes: that is a workload for a row store, and Delta is not
one. If System health shows an investigation taking minutes, or the worker logs
show frequent write conflicts, move those tables to Lakebase (Postgres) and keep
Delta for history and analytics. The store interface (`core/store.py`) is the
only place that changes; the claim becomes `SELECT ... FOR UPDATE SKIP LOCKED`.
This is the most likely change a real deployment will need.
