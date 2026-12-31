# Untested points

The build brief says: at each point marked Untested, run the smallest test that
settles it and report before building on it. **This build had no access to a
Databricks workspace or its documentation, so none of the workspace points
below is settled.** What was done instead, for each one: the dependency sits
behind a switch that ships off, a fallback keeps the stage working without it,
and the smallest test that would settle it is written down here.

"Settled on invented data" means the logic is proven against the simulated
platform in `fixtures/sim.py`. It says nothing about the real platform.

## Blocking (the design document's first three)

| # | Point | State | The smallest test that settles it |
|---|---|---|---|
| B1 | Genie One Tracing cleared for health data on Azure | **Open.** The gate reports it as blocked and nothing can clear it but a person. | Compliance owner reads the current Azure HIPAA list for the region and sets the line in Admin, Gate. |
| B2 | Access rules of the annotations table | **Open.** | `SHOW GRANTS ON TABLE <annotations>`; compare with the trace table; tick the check in Admin, Gate. |
| B3 | Genie Code task run identity on Azure | **Open.** | The probe in [genie-code-task.md](genie-code-task.md), step 2. |

## Workspace points

| # | Point | Where in the code | State | The smallest test |
|---|---|---|---|---|
| U1 | Shape of the unified trace table (column names, where the question, answer, SQL and tool calls sit) | `config/arbiter.yaml` `sources.*.mapping`; `intake/extract.py` | **Open, but designed around.** The mapping is a guess; Admin, Sources reads the real columns and lets an admin correct it. Dotted paths into struct and JSON columns work on invented data. | Attach the real table, press Read columns, check that coverage is above zero for question and answer. |
| U2 | How a thumb is stored (table, join key, value spelling) | `sources.annotations`, `annotation_values` | Open | Give one thumbs-down in Genie One, then find its row. |
| U3 | Genie One MCP route for reruns (path, tool name, argument and reply shape) | `core/databricks_platform.py` `ask`; `endpoints.genie_one_*` | Open. Reruns ship off. | One `ask` call from a notebook as `arbiter-test-full`. |
| U4 | Access-scoped reruns: does the same question under an identity that lacks one table fail or change? The causal proof depends on it. | `agents/diagnoser`, `identities.test` | **Settled on invented data only.** Open in a workspace. | Run one known failure under two identities and compare. |
| U5 | Genie Code job task: can a job parameter carry the question, and can the output be read back through the Jobs API? | `verify` | Open. Fallback: certified metric view, else `answer_unverifiable` and a person reviews. | Step 5 of genie-code-task.md. |
| U6 | Unity Ontology MCP: search and save-draft tool names; whether a draft lands in a review queue | `describe`, `send`; `endpoints.ontology_*` | Open. Fallback: the draft stays on the board for a curator to copy. | Save one draft page from a notebook and find it in Ontology Manager. |
| U7 | Proving a fix before it is live. Arbiter passes the candidate text as extra context on the rerun. Whether the route accepts that is unknown. | `ask(candidate_fix=...)` | **Open, and the weakest assumption in stage 3.** If it does not work, proof must run against a staging agent or space instead. | Ask one failing question with the candidate definition supplied and see whether the answer changes. |
| U8 | Genie Agents API: can it edit instructions? | not built: Arbiter only drafts instructions and hands them to the owner's queue | Not needed for this build | n/a |
| U9 | The bundle: app resource bindings (`valueFrom`), `user_api_scopes`, serverless job environments, paths of `spark_python_task` | `databricks.yml`, `app.yaml` | Open | `databricks bundle validate`, then deploy to a dev workspace. |
| U10 | Dashboard file format | `dashboards/build.py` | Open. The SQL is checked; the widget JSON is not. | Open the deployed dashboard. |
| U11 | Reading restricted evidence with the reviewer's own rights (the forwarded user token and a SQL connection made with it) | `app/backend/auth.py`, `DatabricksStore.with_token` | Open | As a reviewer and as a non-reviewer, open the same case. |
| U12 | `DatabricksStore`: SQL dialect, named parameters, JSON columns, `delta.appendOnly` on the activity log | `core/store.py` | Open. The same store API is fully tested on SQLite. | Run the setup job, then the intake job. |
| U13 | Table health from table history; the change feed the Sentinel reads | `asset_health`, `sources.table_changes` | Open | Run the sentinel job after a table change. |
| U14 | Databricks-hosted model endpoint for proposing question variants | `complete`, `describe`; `agents/hunter/prompt.md` | Open. Off by default; without it variants come from templates. | One call to the serving endpoint. |
| U15 | Model judge for answers the code judge cannot read | `core/judge.py` | Built; settled on invented data only. Off until it agrees with the code judge on 90% of at least 10 answers. | Turn on `hosted_models`, run the learning job, read the agreement on the result. |
| U16 | Statistical layer (team-level model of rater disagreement) | `rules/statistical.py` | Settled on invented data only. Nothing calls it yet; it needs rating volume. | Compare its output with reviewed verdicts once there are a few hundred ratings. |
| U17 | Managed agent memory | not used | Patterns are kept in a governed table, which is the documented fallback. | n/a |
| U18 | Rerun cost after 31 January 2027 | `budget.*` | Open. Costs are counted in configurable units with a daily cap. | Read the price list when it is published. |
| U19 | Calling a Databricks model serving endpoint by name; its reply shape | `DatabricksPlatform.complete`, `core/llm.py`, `models:` | Open. The gateway (schema check, screening, logging) is tested with a simulated model. | Set `models.default`, turn on `hosted_models`, investigate one case, read Model-written notes on it. |
| U20 | Deep probes through the Genie Code task (a `probe` parameter, a `PROBE:` reply line) | `DatabricksPlatform.investigate`, [genie-code-task.md](genie-code-task.md) | Open. Without it the Analyst uses its built-in probes only. | Add the probe line to the task's prompt and run one deep dive. |
| U21 | A staging Genie One route for proof reruns | `endpoints.staging_mcp_path` | Open. Empty by default: the draft is carried in the rerun request (U7). | If U7 fails, create a staging copy and set the path. |
| U22 | Reading real Genie SQL: dialect features beyond joins, CTEs, quoting and comments | `core/sqlscan.py`, `agents/forensic` | Settled on invented SQL only. Anything unreadable is reported as unreadable, never guessed. | Open ten real cases and read the Forensic finding against the SQL shown. |
| U23 | Install-time variables reaching the setup job and the settings table | `databricks.yml`, `jobs/run.py install_settings` | Open | Deploy with `--var source_traces=...`, run setup, check Admin, Sources. |
| U24 | The certified route (source, measure, window) from the ontology for a question | `DatabricksPlatform.describe` | Open. Without it Forensic reports `no definition` and the other agents carry on. | Check one question with a certified metric view. |
| U25 | The work queue on Delta: three workers updating the one small `work` table | `core/queue.py`, `core/store.py` `conflict` | Open, and the largest unknown. A write that loses a Delta commit race is sent once more by the store, then raised; the queue treats a raised conflict on a claim as "the other worker won" and a worker that hits one elsewhere fails that attempt, which the queue retries. Tested with a simulated conflict only. What is not known: how often Delta raises one, what message it carries (the match is on names such as `ConcurrentAppendException`), and what each claim costs in seconds. | Run the three worker tasks against 200 queued cases. Count conflicts in the logs, check no case has two live verdicts, read seconds per claim. If conflicts dominate, move `work` to Lakebase. |
| U26 | Statements per investigation on a SQL warehouse (about 170 to 220 on the simulator) and what each costs in time | `core/store.py`, `core/health.py` | Open. The load test adds 25 ms per statement. A Delta `UPDATE` is a commit and can take a second or more, so the simulator's capacity figure does not transfer. | Read "SQL statements sent for one investigation" and the working time on System health after a day. |
| U27 | `MERGE` statements for insert-or-update and insert-if-absent | `DatabricksStore._merge`, `_insert_absent` | Open. The text is pinned by a test; it has never been executed. Typed with `CAST(:p AS <type>)` so a null binds. | Run the setup job, then save one setting twice from the app. |
| U28 | Grouping quality on real wording | `intake/cluster.py` | Settled on invented data only. Vectors are local; there is no hosted embedding path. | Review "joined by similarity" cases for a week; adjust `thresholds.cluster_similarity`, or switch `features.clustering` off. |
| U29 | Rows landing later than the 30 minute overlap; a thumb whose trace lands more than 30 minutes after it | `intake/pipeline.py _read` | Open. Both are missed. | Measure how late rows land in the system tables; set `intake.lookback_minutes` above it. |
| U30 | Load at 500 responses an hour on a real workspace | `jobs/loadtest.py` | Settled on the simulator only. Real Genie rate limits, warehouse queueing and rerun latency are not in it. | Run for a day at real volume with reruns on; read System health. |
| U31 | Settings cache: a worker in another job sees a changed setting, including the stop switch, up to 3 seconds late, plus the platform call already in flight | `core/store.py get` | By design. `ARBITER_SETTINGS_TTL=0` turns the cache off. | None needed. |
| U32 | Jobs reading their secrets (the hashing salt, connector addresses, test identities) from a secret scope | `jobs/run.py load_secrets` | Open. Written against the SDK, never run. Without it intake stops at its first row, by design, rather than hash people with an empty salt. | Put `ARBITER_HASH_SALT` in the scope, run intake once, check a `person_hash` is stable across two runs. |
| U33 | The app's deployment values (`ARBITER_CATALOG` and three more) through `config.env` in the bundle | `databricks.yml` `apps.arbiter.config` | Open. If the CLI does not accept it, set them in `app.yaml`. The app refuses to start without a catalog, and `/api/livez` fails if its catalog has no Arbiter tables. | Deploy; open `/api/livez`. |
| U34 | Parameter limit of the SQL connector (assumed about 255 markers per statement) | `DatabricksStore.max_params = 240` | Open. Every statement is sized under it. If the real limit is higher, raise the number to send fewer statements. | First intake run. |
| U35 | Schema upgrade on Delta (`DESCRIBE TABLE`, `ALTER TABLE ADD COLUMN`) | `Store.ensure_schema` | Settled on SQLite. Open on Delta, including column names such as `time`, `key`, `value` under ANSI mode. | Run setup twice; the second run must report no columns added. |
| U36 | Reconnect after a warehouse restart or session expiry | `DatabricksStore._run` | Open. The match is on words in the error text. | Restart the warehouse while the app is open. |
| U40 | How long one verification can take against the lease | `core/databricks_platform.py verify`, `core/queue.py heartbeat` | Open. The lease is 30 minutes and is proven before every platform call, at most every 2.5 minutes. One verification is a job start, a wait of up to 10 minutes and a read, each with bounded retries: about 26 minutes at the very worst, under the lease by a small margin. | Read real verifier run times; if they approach 10 minutes, raise `queue.lease_seconds`. |
| U38 | The second redaction pass by a hosted model (`features.redaction_model`) | `core/privacy.py second_pass` | Open. Tested with a stand-in model only: its recall on real names, its cost at 500 responses an hour (about 50 calls an hour, 20 texts each) and its latency are unknown. It fails closed: text it cannot check is withheld. | Switch it on in a non-production workspace, run intake, then `python -m jobs.run redaction_audit`. |
| U39 | `run_if: ALL_DONE` on the worker, health, watch and retention tasks | `databricks.yml` | Open. | Fail the intake task on purpose; the workers must still run. |
| U37 | Grants as printed, against the real principals | `board/grants.py` | Open. The app's principal id is known only after the first deploy (`app_sp`). | Run the printed statements; open each screen as each role. |
| U41 | Compare and set, and versioned settings: the count of changed rows in the reply to an `UPDATE` or `MERGE`, and a lost reply settled by reading the token back | `core/store.py claim`, `update_setting` | Open. Settled on SQLite, including six stores on one file. | Approve one fix from two sessions at once; one must win. |
| U42 | Turning `delta.appendOnly` on for a table that already exists (`approvals`) | `DatabricksStore._protect` | Open. | Run setup on an upgraded schema, then try an `UPDATE` on `approvals`; it must be refused. |

## Not workspace-dependent, and settled by tests

- Typed findings reject free text and unknown claims.
- A verdict is only ever issued by a rule or a person.
- Three runs per variant, majority result; identity differences are recorded.
- The five-person floor, people hashed, redaction before the analytics tier, retention.
- The activity log cannot be updated or deleted through the store.
- Reruns, outbound and auto mode are off as shipped; unsendable fix types need a separate unlock.
- A case is never held by two workers; a failed case is retried with a growing wait and then set aside with an alert.
- A late row behind the intake checkpoint is still taken, and nothing is taken twice.
- Different time windows, numbers or measures are never grouped into one case.
- A rule or threshold proposal that fails the evaluation cannot be approved.
- Three jobs filling the queue at once create one row per case; no case is worked by two workers at once, across two stores on one database.
- A case whose worker keeps dying is set aside after four attempts; a worker whose lease is gone stops before its next step.
- An approved fix is sent once however many workers see it; a failed send is retried three times, then alerts.
- A proof that fails half-way is proved again on the retry.
- An intake run that dies at any of three points loses nothing when it runs again.
- Spend from two jobs adds up; alerts raised at the same moment are all kept.
- An outage (throttling, timeout) is retried and never counts against an agent.
- A person with no role is refused on every staff route.
- A fix sent late (stop switch, failed send, a person's retry) moves its case on; a decision that lands while a worker finishes is not lost.
- A worker that lost its case stops at its next platform call and writes nothing more, whether it was investigating, proving or asking a model.
- A delivered send whose record failed is finished from the log, not sent twice. A rolled-back fix returns its case to a reviewer and is drafted again.
- Questions that differ in a number, or in a named person or record, are different cases. (Two questions with the same words in a different order share a key: "claims paid to members", "members paid claims".)
- The second redaction pass withholds any text it could not check, and a withheld text reaches no other column.
- One relabelled or newly labelled hard case is a note; many, or a real regression on unchanged cases, fail the night. A proposal that trades right cases for wrong verdicts that skip review is refused.
