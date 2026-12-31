# Hand-back

The build brief asks for five things at the end of each stage. The owner chose
to build the gate and all five stages in one run, so this covers all of them.

## 1. The code

One repository, one configuration file (`config/arbiter.yaml`), one bundle
(`databricks.yml`). See the README for the folder map.

## 2. Tests on invented data

`python -m pytest -q` : **222 passed** (84 at the first hand-back). No production data was used; the
invented company is in `fixtures/`.

## 3. Exit tests

| Stage | Exit test from the design document | Result on invented data |
|---|---|---|
| Gate | Every dependency is cleared or has a fallback | **Not passed, and it should not be.** The gate logic is built and tested. It reports Genie One and Genie One Tracing as blocked because no compliance owner has cleared them. Only a person can pass this gate. |
| 1. Foundation | Every thumbs-down of the last week appears as a case with its trace | Passed |
| 2. Verdicts and consequences | Twenty past cases receive verdicts a reviewer agrees with | Passed. 40 labelled cases, all five verdicts, all matched. The "reviewer" is the label in the invented data, not a person. |
| 3. Reach and proof | One fix shows a measured improvement and no regression | Passed against the simulated platform |
| 4. Ledger and recalls | One recall is traced end to end in a rehearsal | Passed |
| 5. Living layer | A planted bad case is caught without help | Passed |

**None of these has been run in a Databricks workspace.** Passing on invented
data shows the logic is right. It does not show that the platform behaves the
way the simulation assumes.

## 4. Untested points settled

None of the workspace-dependent points could be settled without a workspace.
Each is listed in [untested.md](untested.md) with its fallback and the smallest
test that settles it. The three that the design document says block the build
(B1 to B3) are still open and still block a real deployment.

## 5. Open questions

Answered since the first hand-back:

- **Trace table and roles**: given at install as bundle variables, and still
  editable in Admin (setup.md, section 4).
- **Proving a fix before it is live**: decided. The draft travels in the rerun
  request; a staging route can be configured if that is not honoured.
- **Judge model**: built (`core/judge.py`), and unused until it has agreed
  with the code judge on at least 90% of at least 10 answers.

Still open:

1. **Where handoffs go.** Some of what Arbiter produces has to reach a person
   outside the app: a data incident for a table owner, an access request, a
   recall notice. Arbiter can post each of these to an address you give it
   (for example your ticket system and a Teams or Slack channel). Which
   system should receive which? Until this is answered they stay in the app,
   in the Owner inbox and the Recall register.
2. **Model endpoints.** Which serving endpoints should the agents use? One
   name is enough (`models.default`).
3. **Cost units.** A rerun is counted as 0.05 units, a verification as 0.10, a
   model call as 0.02. Placeholders until real prices are known.

## 6. The second pass: FRIDAY, the agent board and learning

Added after the first hand-back, in answer to the review that the agents were
too thin. Explained in [agents.md](agents.md).

- **FRIDAY**, a supervisor that plans each investigation by expected
  information gain, keeps a belief over twelve causes, challenges its own
  leading explanation, and enforces a charter on every agent, with strikes
  and suspension.
- **Agent board**: every message between agents, typed, readable and
  replayable, per investigation and as a live stream.
- **Forensic** (reads the SQL's shape, no rerun needed) and **Analyst** (a
  hosted model proposes, fixed probes test).
- **Learning**: priors, likelihoods, calibration, playbooks and lessons from
  confirmed cases; threshold and rule changes as proposals an admin decides.
- **Model gateway**: Databricks endpoints by name only, schema-checked,
  screened, logged.

Verified: 117 tests passed on invented data at that point, among them a rogue agent being
stopped and suspended, an injected model reply being discarded, FRIDAY's
belief matching the rules' verdict on every labelled case, and SQL forensics
naming the cause with reruns off. The three new screens were opened in a
browser in both themes with no console errors.

Not verified: anything against a real workspace. No real model has been
called; the model in tests is a deterministic stand-in. New open points are
U19 to U24 in [untested.md](untested.md). The likelihood table starts from
design-time estimates, not from your data, and only becomes yours as people
confirm cases.

## 7. The third pass: volume and the interface

Asked for: an interface that does not look generic, and a system fit for hundreds of responses an
hour. Built, on the simulator only:

- A work queue with leases, retries, a set-aside list and parallel workers (`core/queue.py`).
- Grouping of reworded complaints, with hard guards on time windows, numbers and measures (`intake/cluster.py`).
- An overlap behind the intake checkpoint so late rows are not lost. The load test found that bug.
- Batched writes and a settings cache: about 560 statements per investigation down to about 260.
- Service targets, hourly checks and a System health screen (`core/health.py`).
- A labelled set, a scorecard and a gate on proposals, with a Quality screen (`core/evals.py`).
- A load generator (`jobs/loadtest.py`); the recorded result is in `docs/loadtest-result.json`.
- Server-side paging and search for the case list.
- The interface redone so each surface style has one job: flat plates for tables and charts, clay
  for headline numbers and agents, raised and sunk controls, glass only for the top bar, dialogs,
  tooltips and toasts. One accent colour. The animated background is gone.

Not verified: everything in `docs/untested.md` U25 to U30. Nothing has run on a real workspace.

## 8. The fourth pass: three review rounds and the sign-off

The owner asked for the build to be judged as a CTO would judge it for a large
enterprise, and reworked until it could be approved. Three rounds were run.
Each round used fresh reviewers who had not seen the earlier ones, were told
not to trust the author, and tried to break the code with their own scripts.

| Round | Reviewers | Verdict | What was fixed afterwards |
|---|---|---|---|
| 1 | security and privacy; parallel work and data integrity; Databricks readiness | not approvable | one queue row per case, sending exactly once, intake that survives a crash, statement limits and `MERGE` for Delta, schema upgrades, role checks on every staff route, the five-person floor, the evaluation gate, the runbook |
| 2 | correctness and operations; security and privacy | blockers remain | cases stalling after a late send, a step outlasting its lease, redaction rebuilt, a second redaction pass by a hosted model, roles owned by the deploy, request targets fixed at deploy, honest rollback, health blind spots |
| 3 | one reviewer, both areas, own redaction corpus | **no blocker for a supervised pilot on a non-production workspace with synthetic or de-identified data**; twelve should-fix items | all twelve: questions that differ by a number or a named person no longer group, a lost lease stops every writer, rolled-back cases are drafted again, the gate compares case by case, the second pass fails closed in every branch, grouping tags need the salt |
| 4 | one reviewer, the round-3 changes only | sound for the pilot; eight findings | all eight: a glossary term protects only itself, withheld keys, overlapping pieces in the second pass, repeat rollbacks, the nightly rule, cases interrupted by the stop switch |

222 tests pass; 88 of them were written in this pass, each for a defect a
reviewer found. A fourth reviewer then read only the round-3 changes: "sound for that pilot",
with eight findings, three of them to fix before real text is redacted (a
listed business term shielding the name beside it, a withheld text still
leaving its words in a grouping key, a name cut in two by the second pass).
All eight are fixed and tested. Those last fixes have not been reviewed again.

### The sign-off

**Approved:** a supervised pilot on a non-production workspace, on synthetic or
de-identified data, with reruns, outbound actions and auto mode off at the
start, to work through `docs/untested.md`.

**Not approved, and not approvable from here:** production use on real health
data. Nothing in this repository has run on a Databricks workspace. The
decision needs evidence only a workspace can give:

1. The queue on Delta at real volume (U25, U26, U30). The simulator says three
   workers keep up with room to spare; Delta commits may say otherwise, and
   the likely remedy (moving the live tables to Lakebase) is a known change.
2. Redaction measured on real questions by the privacy owner (`docs/security.md`).
   Patterns alone leave about one named-person question in ten untouched on an
   independent corpus. The second pass by a hosted model is written and has
   never met a real model.
3. Every connection to the platform: the trace table's shape, reruns through
   Genie One, the Genie Code task, grants, secrets, the app's identity (U1 to U40).
4. Where notices go. Today a failed job sends mail and everything else waits
   for someone to open the app (`docs/runbook.md`).
5. The compliance gate, which only the compliance owner can clear.

## 9. The fifth pass: depth

The owner looked at the screens and the diagram and said the product still
read as a class project: thin evidence, a static demo, a flat interface and
missing enterprise features. They asked for all four to be addressed.

| Asked for | What was built | Where |
|---|---|---|
| Evidence on each case | The case page opens on an evidence dossier: the answer against the recomputed figure, the SQL compared part by part with the certified route, every experiment the Diagnoser ran and what it showed (including what it ruled out), each related question asked again with its result, source health, who relied on the answer, what else it could have been, and what the evidence does not show. Agent reports on the board state figures. | `core/dossier.py`, `agents/diagnoser`, `agents/forensic`, `agents/verifier`, `app/frontend/src/pages/Evidence.tsx` |
| A demo that lives | Sixty days of an invented company, played through the product's own code with a simulated clock: staff approve, reject, review and roll back; an outage, a drill, an agent suspension and a model update happen on their days. | `fixtures/history.py` |
| Operations and enterprise features | Incidents with a timeline, a likely cause and one-click remedies that call the existing guarded functions; an audit trail with filters and export; search across cases, fixes and incidents with a command palette. | `core/incidents.py`, `app/backend/enterprise.py`, `docs/runbook.md` |
| Agents that really differ | Agents cross-examine each other. When one finding sits badly with another (the figure is right but its source was stale; a cause is named but no related question fails), the agent objects and its colleague answers from the board: upheld, conceded or open. Open points are listed as gaps. None of this can change a verdict. | `agents/friday/crossexam.py` |
| Learning you can inspect | The nightly evaluation as a trend, and a log of every event that changed what the system knows or how it decides, with who did it and why. | `app/backend/agents_view.py`, Learning page |
| Heavy glass and liquid | The whole interface restyled: a moving colour field, layered glass with specular edges, liquid gauges and bars, a morphing navigation indicator. | `app/frontend/src/styles.css`, `ui.tsx`, `charts.tsx` |

Sixty days of played history found defects in the product that the short
labelled set never showed. All are fixed and tested (`tests/test_depth.py`):

- **A fix that stopped working was closed silently.** The case reopened, the
  old fix still counted as live, so nothing new was drafted and the case closed
  again (one case went round 48 times). It now gets a new draft that says what
  was tried before, and auto mode refuses to repeat a fix that did not hold.
  This is a sixth auto-mode condition.
- **A reopened case kept its old findings,** so agents started from stale
  evidence. A new investigation now starts from an empty board.
- **One wrong answer could be recalled by several cases,** so a person could be
  told twice. It is now recalled once, and a sweep no longer pays again for
  checks it has made.
- **Greetings split one problem into several cases** ("Hi, ...", "... Thanks").
- A case whose draft was rejected stayed parked.
- A complaint joining a case in review raised a false "stuck work" alert.
- A case reopened by a nightly check lost its question on screen.
- A growing team stayed "a small team" for as long as the clock was simulated.

What is still simulated is unchanged: every platform call, every model, and
the staff in the demo. The evidence shown is what the simulator returns; on a
workspace the same screens fill from the real trace table, Genie One reruns
and the Verifier job, none of which has run (`docs/untested.md`).

## Where the build differs from the document

- **All stages in one run**, at the owner's request, instead of one stage per run.
- **Source tables are attached in the app** (Admin, Sources) with a column
  mapping, at the owner's request, instead of being fixed in configuration.
- Three extra folders: `core/` (shared logic), `jobs/` (job entry point), `tests/`.
- Two extra tables: `settings` (runtime switches, source locations, approval
  modes) and `turns_redacted` (the analytics-tier copy of a turn).
- **Known-pattern shortcut.** When a fix for the same question pattern has
  already shipped, a new report gets the earlier verdict and a reply only, and
  is not investigated again.
- **Rule order.** "The organization disagrees" is tried before "the belief is
  wrong", so a split between teams is never told it is one team's mistake.
- The Genie Agents API is not used to edit instructions. Arbiter drafts the
  instruction and hands it to the owner's queue.
