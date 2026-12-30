# Running at volume

Arbiter is sized for 500 responses an hour (about 12,000 a day). This page says what was built for
that, what was measured, and what the measurement does not cover.

## What changed

| Piece | Where | What it does |
|---|---|---|
| Work queue | `core/queue.py`, table `work` | One work item per case that can move. Workers claim items by lease, so any number can run side by side. A failed item waits 30 s, 1 min, 2 min, then is set aside for a person and raises an alert. A worker that dies loses its lease and the case returns to the queue. A case waiting for a person is not polled. |
| Parallel workers | `databricks.yml` (`worker_1` to `worker_3`), `queue.workers` | Three worker tasks run after each intake. Add tasks to add capacity. |
| Fewer statements | `board/messages.buffered`, `core/store.py` | An investigation's messages and belief trail are written in one statement each. Settings are cached for 3 seconds. Intake writes signals and scores in bulk. One investigation went from about 560 statements to about 260. |
| Late rows | `intake/pipeline.py`, `intake.lookback_minutes` | Each intake run re-reads 30 minutes behind its checkpoint. Rows that land late are taken; nothing is taken twice. The first load test found this: rows stamped behind the checkpoint were being lost. |
| Grouping | `intake/cluster.py`, table `clusters` | A reworded complaint joins the open case for the same problem. Time windows, numbers and distinctive words must match exactly, so "last month" never joins "last quarter" and "net revenue" never joins "gross revenue". |
| Paging | `/api/cases` | The case list is filtered, searched and paged in the store. |
| Health | `core/health.py`, System health screen, `slo:` in the configuration | Throughput, backlog, time to verdict, statements and cost per investigation, checked hourly against service targets. |
| Evaluation gate | `core/evals.py`, Quality screen, tables `eval_set`, `eval_runs` | Confirmed cases are frozen with their evidence. Every rule or threshold proposal is replayed over that set and is refused if accuracy falls by more than two points or if more wrong verdicts would skip review. A nightly run scores the current rules. |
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

- Nothing here has run on a real workspace. Real warehouse latency, Genie rate limits and Delta
  write conflicts are not in the measurement. See U25 to U30 in `docs/untested.md`.
- The simulator's answer key is clean, so the evaluation scorecard reads close to 100%. On real
  traffic it will not, and that is the point of having it.
- If a real warehouse proves too slow for about 260 small statements per investigation, the next
  step is to keep the live board (cases, work, findings, messages) in Lakebase and write history to
  Delta. The store interface is the only place that changes.
