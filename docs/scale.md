# Running at volume

Arbiter is sized for 500 responses an hour (about 12,000 a day). This page says what was built for
that, what was measured, and what the measurement does not cover.

## What was built

| Piece | Where | What it does |
|---|---|---|
| Work queue | `core/queue.py`, tables `work`, `work_runs` | One row per case; holding the row is holding the case, so no two workers, in one job or in three, work the same case. Workers claim by lease and renew it between steps; a worker whose lease is gone stops before writing anything more. A failed attempt waits 30 s, 1 min, 2 min, then the case is set aside for a person with an alert. The same cap applies when a worker dies. A case waiting for a person is not polled. |
| Parallel workers | `databricks.yml` (`worker_1` to `worker_3`), `queue.workers` | Three worker tasks run after each intake. Add tasks to add capacity. |
| People's decisions | `core/pipeline.py carry_on` | A review or an approval puts the case back in the queue. The app never does agent work itself, so it cannot collide with a worker. |
| Sending once | `core/approvals.py handoff` | A worker claims an approved fix before sending it. Three workers seeing the same fix send it once. A failed send is tried three times, then alerts. A send interrupted half-way is never repeated without a person. |
| Outages | `core/platform.py Unavailable`, `core/databricks_platform.py _send` | Throttling and timeouts are retried with a growing wait, then the case goes back to the queue. An outage is never recorded as an answer and never counts against an agent. |
| Fewer statements | `board/messages.buffered`, `core/store.py` | An investigation's messages and belief trail are written in one statement each. Settings are cached for 3 seconds. Intake writes in bulk. |
| Statement limits | `core/store.py` | Inserts and long lists are split so no statement outgrows the connector's parameter limit. On Delta, insert-or-update is one atomic `MERGE`. |
| Late rows and restarts | `intake/pipeline.py` | Each run re-reads 30 minutes behind its checkpoint. A run that dies half-way is completed by the next run: cases are opened before signals are stored, and the checkpoint moves last. The first run starts 45 days back, not at the beginning of the table. |
| Grouping | `intake/cluster.py`, table `clusters` | A reworded complaint joins the open case for the same problem. Time windows, numbers and distinctive words must match exactly. |
| Budget and alerts | tables `spend`, `alerts` | Spend is a ledger summed on read; alerts are one row each. Workers writing at the same moment never overwrite each other. |
| Health | `core/health.py`, System health screen, `slo:` | Throughput, the oldest case that should be moving and is not, time to verdict, statements and cost per investigation, checked hourly. Measured on the cases, so workers that are not running show as a breach. |
| Evaluation gate | `core/evals.py`, Quality screen | Confirmed cases are frozen with their evidence. A proposed change is scored against the current rules on the same cases and refused if accuracy falls by more than two points or more wrong verdicts would skip review. The nightly run is compared with the best of the last thirty accepted runs. |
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
| 1 (includes 30 days of backlog) | 1,419 | 116 | 103 | 92 | 25 s | 713 s | 0 |
| 2 | 510 | 96 | 35 | 66 | 13 s | 281 s | 0 |
| 3 | 519 | 105 | 40 | 71 | 15 s | 218 s | 0 |

- Arbiter was busy for about 12% of each hour. At this mix of complaints it could take about 6,200
  responses an hour before falling behind, roughly twelve times the target.
- One full investigation took about 40 seconds with the delays (95th percentile 47 seconds). Four
  workers clear about 550 work items an hour.
- 317 complaints became 178 problems; 229 complaints joined a problem that was already open.
- 160 of 165 verdicts matched the invented answer key. Nothing was set aside and no attempt failed.
- With no added delay, the same three hours take about 13 seconds in total.

The capacity limit is investigations, not responses: reading and scoring a response costs about one
statement, an investigation about 260. If a day brings far more distinct problems than this mix,
add worker tasks.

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
