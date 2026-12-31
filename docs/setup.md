# Setup

Nothing below has been run in a real workspace. Each step that depends on an
unverified assumption points to its entry in [untested.md](untested.md).

## 0. The gate (before anything is deployed)

1. The compliance owner opens `config/compliance.azure.yaml` (or `.aws.yaml`),
   reads the **current** HIPAA feature list for the workspace's cloud and
   region, and sets `cleared: true` only for the features on it. The shipped
   file clears nothing.
2. Agree the retention period (`privacy.retention_days` in `config/arbiter.yaml`).
3. Inspect the grants on the trace table and the annotations table and tick
   the two checks. The annotations table's access rules are not documented, so
   this must be looked at, not assumed.

The same checklist can be filled in later in the app (Admin, Gate). Arbiter
will not let a feature be switched on in a workspace that handles health data
until its line is cleared. `genie_one_tracing` has no fallback: if it is not
cleared, the build stops here.

## 1. Identities

Create these service principals. None of them is an admin.

| Identity | May | May not |
|---|---|---|
| `arbiter-intake` | read the source tables; write Arbiter's two schemas | call Genie One |
| `arbiter-verifier` | read certified sources | write anywhere; use connectors |
| `arbiter-app` (the app's own) | read the analytics schema; append to the activity log | read the restricted schema |
| `arbiter-seal` (nothing uses it yet) | read the activity log; add seals | write the log |
| `arbiter-test-full` | read what a normal analyst reads | write anywhere |
| `arbiter-test-no-<asset>` | as above, minus one asset | write anywhere |

The test identities are only needed for stage 3 (reruns). Their OAuth secrets
go in a secret scope and reach the jobs as `ARBITER_SP_<NAME>_CLIENT_ID` and
`ARBITER_SP_<NAME>_CLIENT_SECRET`. Create a secret scope `arbiter` with a key
`hash_salt` holding a long random value; people are hashed with it.

## 2. Configure

Edit `config/arbiter.yaml`: catalog, schema names, identities, and the people
or groups under `roles` (admins, approvers, reviewers, governance). Leave the
source locations empty if you prefer to attach them in the app. Then:

```bash
python -m dashboards.build      # regenerates the dashboard for your catalog
python -m pytest -q             # must pass before deploying
```

## 3. Build the interface

```bash
cd app/frontend && npm ci && npm run build
```

## 4. Deploy

Before the first deploy, create the secret scope and put two keys in it:

```bash
databricks secrets create-scope arbiter
databricks secrets put-secret arbiter hash_salt           # read by the app
databricks secrets put-secret arbiter ARBITER_HASH_SALT   # the same value, read by the jobs
```

Use one long random value for both and never change it (runbook, "Rotating
secrets"). Connector addresses go in the same scope as `ARBITER_TICKET_WEBHOOK`
and `ARBITER_NOTIFY_WEBHOOK`. Only the jobs read them: the app records an
approval and a worker sends the fix at its next run. Only the names listed in
the configuration are read from the scope. Grant the intake service principal READ
on the scope. (untested.md: U32)

A catalog owner then gives the intake principal the right to create the two
schemas (the setup job prints this line too):

```sql
GRANT USE CATALOG, CREATE SCHEMA ON CATALOG <catalog> TO `<intake application id>`;
```

```bash
databricks bundle validate -t azure_dev \
  --var catalog=<catalog> --var warehouse_id=<id> --var notify=<address for failure mail> \
  --var intake_sp=<application id> --var verifier_sp=<application id>
databricks bundle deploy -t azure_dev --var ...   # same variables
databricks bundle run arbiter_setup -t azure_dev  # creates the tables, prints the grants, runs the gate
databricks bundle run arbiter -t azure_dev        # starts the app
```

`catalog` and `notify` have no default on purpose: the app and the jobs must
name the same catalog, and failure mail is the only push channel until notices
are wired.

The app runs as its own service principal, which Databricks creates with the
app. Read its application id from the app's page, then deploy again with
`--var app_sp=<that id>` and run setup again: the grants it prints now name the
right principal. `--var seal_sp=<application id>` does the same for the identity that
seals the activity log; nothing runs as it yet. Run them as a catalog owner. They give the app the analytics
schema and the typed evidence tables, and **not** the raw `turns` table.
(untested.md: U33, U37)

Source tables, roles and the model endpoint can be given here as variables.
The setup job stores them where the app and every job read them. Sources and
models an admin later changes in the app win over them. **Roles follow the
deploy**: to give or take away a role, change the variable, deploy and run
setup. No screen edits roles.

```bash
databricks bundle deploy -t azure_dev --var ... \
  --var source_traces=<catalog.schema.table> --var source_annotations=<catalog.schema.table> \
  --var source_audit=<catalog.schema.table> \
  --var admins="ana@example.com,data-platform-admins" --var approvers="..." \
  --var reviewers="..." --var governance="..." \
  --var model_default=<serving endpoint name>
```

Check it started: `GET <app address>/api/livez` answers `{"ok": true}` once the
app can reach its tables, and 503 with the reason if it cannot.

The targets are `azure_dev`, `azure_prod`, `aws_dev`, `aws_prod`. The workspace
host comes from your CLI profile; it is written nowhere in this repository.
(untested.md: U8, U9)

**Upgrading later:** deploy, run `arbiter_setup` again, carry on. Setup adds new
tables and columns and never rewrites data. A job refuses to run against an
older schema than it needs and says so.

## 5. Attach the sources

Open the app as an admin. Admin, Sources: for each table give its location
(`catalog.schema.table`), press **Read columns**, check the suggested mapping,
and attach. Arbiter reads column names and a 50-row sample to show coverage, as
the app's identity, so the app needs SELECT on a table for this step; revoke it
afterwards if you prefer, since only the intake identity reads sources after
that. The time column must be a top-level column. Arbiter only ever selects
from these tables. Then grant the intake principal SELECT on each one (rerun
the setup job to print the statements). The first intake run reads the last
3 days (`intake.first_run_days`), not the whole table. To take in more history,
raise it before the first run; at 500 responses an hour each day is about
12,000 rows and roughly 2,000 write statements. (untested.md: U1, U2)

## 6. Start

Unpause the intake job. Stages 1 and 2 now run: cases, verdicts and drafts
appear, and nothing is rerun or sent.

## 7. Later, one switch at a time (Admin, Feature switches)

| Switch | Needs first |
|---|---|
| `genie_code_task` | The manual step in [genie-code-task.md](genie-code-task.md) |
| `genie_one_mcp`, then `reruns` | Test identities; the two-identity test (U4); a small spend cap |
| `ontology_mcp`, then `outbound` | The ontology draft tool confirmed (U6); webhook addresses for tickets and notices |
| `auto_mode` | Outbound on, a rehearsed rollback per fix type, and a decision by the admin |

## Models (optional)

Agents can call models hosted in this workspace. Open **Serving**, copy the
name of an endpoint, and set it under `models:` in the configuration (or
`--var model_default=`). Then turn on **hosted_models** in Admin, Feature
switches. Only endpoint names are accepted; a URL is refused. Without a model
everything still runs: the Analyst tests the hypotheses FRIDAY's belief ranks
highest, and no brief is written. (untested.md: U19)

## Staging for proofs (decision)

A fix is proved by asking Genie One again with the fix in place. The draft is
not live yet, so by default Arbiter carries the draft text inside the rerun
request. That needs nothing extra from you. If your Genie One route ignores
that context (U7), create a staging copy of the Genie One setup, publish
drafts there, and set `endpoints.staging_mcp_path`. Proof reruns then go to
the staging copy and never touch what people use. (untested.md: U21)

## AWS

Use the `aws_*` targets and fill in `config/compliance.aws.yaml`. Nothing else
differs in the code: the cloud is a configuration value read by the gate.
