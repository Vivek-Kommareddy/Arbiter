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
| U16 | Statistical layer (team-level model of rater disagreement) | `rules/statistical.py` | Settled on invented data only. Off by default; needs rating volume. | Compare its output with reviewed verdicts once there are a few hundred ratings. |
| U17 | Managed agent memory | not used | Patterns are kept in a governed table, which is the documented fallback. | n/a |
| U18 | Rerun cost after 31 January 2027 | `budget.*` | Open. Costs are counted in configurable units with a daily cap. | Read the price list when it is published. |
| U19 | Calling a Databricks model serving endpoint by name; its reply shape | `DatabricksPlatform.complete`, `core/llm.py`, `models:` | Open. The gateway (schema check, screening, logging) is tested with a simulated model. | Set `models.default`, turn on `hosted_models`, investigate one case, read Model-written notes on it. |
| U20 | Deep probes through the Genie Code task (a `probe` parameter, a `PROBE:` reply line) | `DatabricksPlatform.investigate`, [genie-code-task.md](genie-code-task.md) | Open. Without it the Analyst uses its built-in probes only. | Add the probe line to the task's prompt and run one deep dive. |
| U21 | A staging Genie One route for proof reruns | `endpoints.staging_mcp_path` | Open. Empty by default: the draft is carried in the rerun request (U7). | If U7 fails, create a staging copy and set the path. |
| U22 | Reading real Genie SQL: dialect features beyond joins, CTEs, quoting and comments | `core/sqlscan.py`, `agents/forensic` | Settled on invented SQL only. Anything unreadable is reported as unreadable, never guessed. | Open ten real cases and read the Forensic finding against the SQL shown. |
| U23 | Install-time variables reaching the setup job and the settings table | `databricks.yml`, `jobs/run.py install_settings` | Open | Deploy with `--var source_traces=...`, run setup, check Admin, Sources. |
| U24 | The certified route (source, measure, window) from the ontology for a question | `DatabricksPlatform.describe` | Open. Without it Forensic reports `no definition` and the other agents carry on. | Check one question with a certified metric view. |

## Not workspace-dependent, and settled by tests

- Typed findings reject free text and unknown claims.
- A verdict is only ever issued by a rule or a person.
- Three runs per variant, majority result; identity differences are recorded.
- The five-person floor, people hashed, redaction before the analytics tier, retention.
- The activity log cannot be updated or deleted through the store.
- Reruns, outbound and auto mode are off as shipped; unsendable fix types need a separate unlock.
