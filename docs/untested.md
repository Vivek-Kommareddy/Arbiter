# What nobody has tested in a workspace

This build had no access to a Databricks workspace. So every point below is **open**: the code is written and passes its tests on
invented data, and whether the platform behaves that way is not known. Each point has the smallest test that settles it.

**How to use this page.** Go from top to bottom: each part needs the ones above it. Do it in a non-production workspace with
synthetic or de-identified data. Write the result beside the point. Until a point is settled, leave its switch off: the column "Until then"
says what Arbiter does without it. The numbers (U1, U2, ...) are the ones used in the code and do not change.

## 1. Before anything is deployed

These three block a deployment. Only people can settle them.

| | Point | How to settle it |
|---|---|---|
| B1 | Is Genie One Tracing cleared for health data on Azure, in your region? | The compliance owner reads the current list and sets the line in Admin, Gate |
| B2 | Who may read the annotations table? | `SHOW GRANTS ON TABLE <annotations>`, compare with the trace table, tick the check in Admin, Gate |
| B3 | Which identity does a Genie Code task run as? | The probe in [genie-code-task.md](genie-code-task.md), step 2 |

## 2. Installing

| | Point | How to settle it | Until then |
|---|---|---|---|
| U9 | The bundle: app bindings, API scopes, job environments, file paths (`databricks.yml`) | `databricks bundle validate`, then deploy to a dev workspace | Nothing runs |
| U23 | Values given at install reach the setup job and the settings | Deploy with `--var source_traces=...`, run setup, look at Admin, Sources | Attach the sources in the app |
| U33 | The app gets its catalog and three more values through the bundle | Open `/api/livez` after the deploy | Set them in `app.yaml`; without a catalog the app refuses to start |
| U32 | Jobs read their secrets from a secret scope (`jobs/run.py load_secrets`) | Put `ARBITER_HASH_SALT` in the scope, run intake twice, see that a `person_hash` stays the same | Intake stops at its first row rather than hash people without a salt |
| U27, U34, U35 | Delta accepts what the store sends: `MERGE`, up to 240 parameters in a statement, column names such as `time` and `key`, new columns on old tables (`core/store.py`) | Run setup twice: the second run must report that nothing was added. Save a setting twice in the app | Nothing runs |
| U37 | The grants as printed, with your real principals (`board/grants.py`) | Run the printed statements, then U55 | |
| U52 | Append-only protection on tables that already exist | Run setup, then try an `UPDATE` on `approvals`: it must be refused. Find out who may switch the protection off | A change is still found by the seals, not prevented |
| U47 | The seal key is out of reach of the app and the workers | As the app's identity, try to read it | Keep the seal jobs paused |
| U53 | The result of every check of the log is kept (`audit_checks`), written by the seal identity's job, signed, and read by the app | Run `arbiter_verify_audit` once, see Operations, "Is the log unchanged?" As the app, add a row to the table: the next check must name it (`check_changed`). Changing or removing a row must be refused. Explain a difference as an admin and run the check again: it must be green. As the intake identity, add an `audit.settled` row to `activity_log`: the next check must name it (`explanation_not_from_the_app`) | The page cannot say whether a broken log was explained |
| U39 | Workers, health and watch still run when intake failed (`run_if: ALL_DONE`) | Make the intake task fail on purpose | |
| U10 | The dashboard file opens | Open the deployed dashboard | The app shows the same figures |
| U48 | Backup and restore with Delta copies (`core/backup.py`) | `docs/runbook.md`, "Put a backup back", into an empty schema | Take your own copies |

## 3. Reading what Genie One leaves behind

| | Point | How to settle it | Until then |
|---|---|---|---|
| U1 | The shape of the trace table: where question, answer, SQL and tool calls are | Admin, Sources: attach it, press Read columns, see that question and answer are covered | The mapping is a guess |
| U2 | How a thumb is stored | Give one thumb down in Genie One and find its row | |
| U29 | How late rows arrive. More than 30 minutes late is missed | Measure it, set `intake.lookback_minutes` above it | |
| U13 | The state of a table, from its history, and the feed of changes | Change a table, run the Sentinel job | Tables read as "not known", and a person looks |
| U28 | Whether real wordings of one problem are grouped, and different ones kept apart | Read the cases "joined by similarity" for a week; adjust `thresholds.cluster_similarity` | Switch `features.clustering` off |
| U38 | Redaction on real questions, and the second pass by a hosted model: what it finds, costs and how long it takes (about 50 calls an hour at 500 responses) | `python -m jobs.run redaction_audit`, read by the privacy owner | Patterns alone miss about one question in ten that names a person, on an independent invented set |

## 4. The app

| | Point | How to settle it | Until then |
|---|---|---|---|
| U49 | Who the caller is, from the token the platform forwards; whether the proxy stops forged headers and requests from other sites | Call the app with a made-up address header: it must refuse | |
| U55 | The app's own rights on every page. A test refuses the tables the app may not read; no real grant was tried | Open every page as each role | |
| U11 | Restricted evidence is read with the reviewer's own rights | Open one case as a reviewer and as somebody else | The evidence stays hidden |
| U56 | How fast the desk and the overview are on a warehouse. Timed on a local database only | Time both with 20,000 cases | |
| U64 | A job started in a workspace knows where its own code lies. A notebook process may not set `__file__`; that was copied here by taking it away, not seen in a workspace | Run `arbiter_setup` once; a failure names the folder | Nothing runs until it is right |
| U65 | The pool of connections (up to 8) and figures sent as doubles. The connector itself was used, against a stand-in for the warehouse | Open the overview with five people at once; compare one certified figure with the same query in the SQL editor | |
| U57 | The screens with a workspace's real answers. A part that cannot be read is named and the rest is shown | Open every page once; look for "could not be read" | |
| U58 | Do people understand the replies and the states of their feedback? They were checked for truth, not for clarity | Ask ten people who gave feedback what they think happens next | |
| U36 | Arbiter connects again after the warehouse restarted or the session ended (the match is on words in the error) | Restart the warehouse while the app is open | |

## 5. Evidence

Without these, more cases go to a person. None of them can make a wrong verdict pass unseen on the simulator.

| | Point | How to settle it | Until then |
|---|---|---|---|
| U5 | The checker: a Genie Code task gets the question as a parameter and its output can be read back | [genie-code-task.md](genie-code-task.md), step 5 | A certified metric view, or a person |
| U45 | The checker names its period, unit, segment and definition, and keeps to a date it is given | Ten questions with known answers, two of them about a past date | **Matters most here:** a checker that stays silent about them cannot be caught answering another question |
| U46 | A check started twice runs once (`idempotency_token`) | Start one check twice with the same token | It may cost twice |
| U24, U44 | The certified route of a metric, from the ontology and from a metric view: its definition, conditions and joins. Does repeating the view's own condition change nothing? How many views have a condition that is not a plain equality? (Statements on the table below those are never cleared) | Compare the route with one question you know; only then set `features.certified_route` | Off. The SQL cannot be compared, which costs much of the evidence |
| U22, U50 | The SQL that Genie really writes (`core/sqlshape.py`). What cannot be read in full clears nothing | Read the Forensic finding beside the SQL in the first few hundred cases; count "could not be read" | |
| U41 | Lineage tables: may the identity read them, and how fresh are they? | Ask for the tables above one you know | Only the cited tables are looked at |
| U42 | Row filters, masks and dynamic views can be read | One table with a row filter | "Not known", and a reply leaves the figure out |
| U43 | A table as it stood earlier: may it be read, and what does it cost? | One `SELECT ... TIMESTAMP AS OF` as the verifier identity | Late or changed tables go to a person |
| U59 | Labels that real tables keep for periods (`2026Q3`, `P07`), and real answers that name several periods | Read the cases with "the period could not be told" | A person looks |
| U60 | A row filter together with a fault in the answer. The generator of faults cannot make that pair, so it is measured nowhere | Look at the first such cases by hand | |

## 6. Reruns and the proof of a fix

Reruns ship off. Everything that says "the fix works" rests on this part.

| | Point | How to settle it | Until then |
|---|---|---|---|
| U3 | The route for asking Genie One again: path, name of the tool, shape of the reply | One `ask` from a notebook as `arbiter-test-full` | No reruns |
| U7 | **The weakest assumption.** A draft sent along with the question changes the answer | Ask a failing question with the right definition supplied | If not, set up a staging copy (U21) |
| U21 | A staging copy of Genie One | Set `endpoints.staging_mcp_path` and ask once | Empty: the draft travels with the question |
| U4 | The same question fails or changes for an identity that lacks one table | Run one known failure under two identities | No cause shown by taking access away |
| U61 | How often Genie One answers the same question differently. It sets how many runs a proof needs; cost and power were simulated | Ask ten questions twenty times each | |
| U18 | What a rerun costs (the price list was announced for after 31 January 2027) | Put the prices in `budget.*` | Placeholder units and a daily cap |

## 7. Hosted models

All off as shipped. Arbiter works without them.

| | Point | How to settle it |
|---|---|---|
| U19 | A serving endpoint called by name, and the shape of its reply | Set `models.default`, switch on `hosted_models`, work one case, read the notes a model wrote |
| U14 | A model that proposes other wordings of a question | One call. Without it the wordings come from templates |
| U20 | Deep probes through the Genie Code task | Add the probe line to the task's prompt, run one deep dive |
| U15 | The model judge, for answers without a clear number | Run the learning job, read its agreement. It is not used before 90% on at least 10 answers |

## 8. Sending

| | Point | How to settle it | Until then |
|---|---|---|---|
| U6 | The ontology: names of the tools for search and for saving a draft, and whether a draft lands in a review queue | Save one draft page and find it in Ontology Manager | The draft stays in Arbiter for somebody to copy |
| U62 | **Whether any target can be undone by a connector.** None can today | Delete one draft page through the API | Every fix taken back waits for somebody to press "I undid it by hand" |

## 9. Volume

| | Point | How to settle it | Until then |
|---|---|---|---|
| U25, U51 | **The largest unknown.** Workers updating the one small `work` table: how often Delta refuses a write, with what message, and what a claim costs in seconds. Two people deciding at once: one must win | Three workers on 200 cases; approve one fix from two sessions. Count the conflicts, and see that no case has two live verdicts | If conflicts dominate, move the live tables to Lakebase ([scale.md](scale.md)) |
| U26 | What 180 to 260 statements for a case cost in time | System health after a day | |
| U30 | 500 responses an hour: real rate limits, queues at the warehouse, time of a rerun | One day at real volume with reruns on | |
| U40 | One check stays within the lease of 30 minutes. About 26 at the very worst | Read the real times | Raise `queue.lease_seconds` |
| U63 | What a warehouse sends when a statement fails without a code. It is taken for an outage and tried again | Look at the first failures in the job log | |
| U31 | By design: the stop switch reaches a job that is running up to 3 seconds late, plus the call in flight | Nothing to test; `ARBITER_SETTINGS_TTL=0` takes the 3 seconds away | |

## Not needed for this build

U8 (Arbiter does not edit a Genie agent's instructions, it hands over a draft), U12 (now U27, U34 and U35), U16 (the statistical layer it named
was replaced by the test in `core/stats.py`, [statistics.md](statistics.md)), U17 (managed agent memory is not used).

## Limits that are not about the workspace

- **The second reader** judges the sentences on the case, desk and my-feedback pages and everything that is sent. It does not judge fixed
  text of the interface, bare figures, or the learning, operations and governance pages.
- **The exchange between the agents** is stored when an investigation ends. While one runs, the board shows which agents have worked, not what they said.
- **No metric arithmetic is declared.** Checks such as "net is gross less returns" do nothing until an admin writes them down.
- **Real reviewers, how often they agree, and the real mix of faults:** nothing stands in for these.
- **The tests miss one break in ten** that is put into the code by chance (20 of 200) ([test-honesty.md](test-honesty.md)).
