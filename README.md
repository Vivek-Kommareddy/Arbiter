# Arbiter

A feedback system for Databricks Genie One. Every thumbs-down and every silent
failure becomes a case. Agents gather typed evidence, fixed rules reach one of
five verdicts, a fix is drafted and proven by rerun, and a person (or, where an
admin allows it, auto mode) decides whether it ships.

Built from the design document "Arbiter: a living feedback system for Genie
One". It targets Azure Databricks first and AWS Databricks second.

> **Status.** Everything here runs and passes its tests on **invented data** in
> a simulated workspace. **Nothing has been run in a real Databricks workspace.**
> The parts that talk to the platform are written but unverified, and each one
> is listed in [docs/untested.md](docs/untested.md). Read that file before deploying.

## Try it locally (invented data, no workspace)

```bash
pip install -r requirements-dev.txt
(cd app/frontend && npm install && npm run build)
ARBITER_MODE=sim python -m uvicorn app.backend.main:app --port 8000
```

Open http://localhost:8000. The first start takes one to two minutes: it plays 60
days of an invented company using Arbiter (`fixtures/history.py`), through the
same intake, worker and approval code a workspace would run. You get about 160
problems spread over two months, fixes that were approved, sent, watched and
rolled back, a stop-switch drill, a day of failed sends, and problems that came
back after an invented Genie One update. In this demo an invented admin turned
outbound on in the third week; auto mode stays off. `ARBITER_DEMO_DAYS=0` gives
the small labelled set instead, with every switch as shipped.

Use "View as" in the top bar to see the app as an admin, approver, reviewer,
governance member or feedback giver. Press Ctrl+K to search.

```bash
python -m pytest -q        # the whole suite, invented data only; about 5 minutes
```

## Where things are

| Folder | What it holds |
|---|---|
| `config/` | `arbiter.yaml`, the one configuration file, the agent charters, and a compliance checklist per cloud |
| `intake/` | Reads the attached trace, annotation and audit tables; redacts; scores; opens cases |
| `board/` | The table definitions, typed findings, case states and grants |
| `agents/` | FRIDAY the supervisor and seventeen agents, four of them not built yet, each with `agent.py`, `prompt.md` and `test_agent.py` ([docs/agents.md](docs/agents.md)) |
| `rules/` | The verdict rules (`rules.yaml`), the engine, precedents, the statistical layer |
| `core/` | Store, privacy, approvals, proof, recalls, ledger, living layer, the platform client; FRIDAY's reasoning (`reasoning.py`), the model gateway (`llm.py`), learning (`learning.py`), the SQL reader (`sqlscan.py`) |
| `app/` | FastAPI back end and the React front end (a Databricks App) |
| `jobs/` | One entry point for every scheduled job |
| `dashboards/` | The AI/BI dashboard, generated from the configuration |
| `fixtures/` | The invented company used by tests and the local demo. Never deployed. |
| `docs/` | Setup, runbook, the one manual step, untested points, the hand-back |
| `tests/` | Exit tests for the gate and the five stages, guardrails, API |

`core/`, `jobs/` and `tests/` are additions to the folder list in the build brief.

## Running at volume

Sized for 500 responses an hour. Cases are worked through a leased work queue by parallel workers,
similar complaints are grouped into one case, service targets are checked hourly, and no rule or
threshold change ships without passing an evaluation over a labelled set. What was built, the load
test and its limits are in [docs/scale.md](docs/scale.md).

```
python -m jobs.loadtest --rate 500 --hours 3 --workers 4 --statement-ms 25 --call-ms 300
```

## The two ways a fix is approved

- **Manual (the default for every fix type).** A named approver reads the draft
  and its proof and approves or rejects with a written reason.
- **Auto (off until an admin turns it on).** An admin sets a fix type to auto in
  Admin, Approval modes, and turns on the master switch. A fix then passes
  without a person only when six conditions hold: the admin's policy allows it,
  the proof passed, the verdict's confidence meets the admin's threshold, an undo
  exists and was rehearsed, no earlier fix for the case failed to hold, and the
  approval is logged like a person's. One
  regression or one overturned verdict returns that fix type to manual.

Reruns, outbound actions and auto mode all ship switched off.

## Deploying

See [docs/setup.md](docs/setup.md). In short: fill in the compliance checklist,
`databricks bundle deploy -t azure_dev`, run the setup job, attach the source
tables in Admin, Sources, then unpause the schedules.
