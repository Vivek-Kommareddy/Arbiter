# Hand-back

The build brief asks for five things at the end of each stage. The owner chose
to build the gate and all five stages in one run, so this covers all of them.

## 1. The code

One repository, one configuration file (`config/arbiter.yaml`), one bundle
(`databricks.yml`). See the README for the folder map.

## 2. Tests on invented data

`python -m pytest -q` : **198 passed** (84 at the first hand-back). No production data was used; the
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
