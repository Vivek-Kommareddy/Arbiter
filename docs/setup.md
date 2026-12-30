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

```bash
databricks bundle validate -t azure_dev \
  --var warehouse_id=<id> --var intake_sp=<application id> --var verifier_sp=<application id>
databricks bundle deploy   -t azure_dev  --var ...   # same variables
databricks bundle run arbiter_setup -t azure_dev
```

Source tables, roles and the model endpoint can be given here, once, as
variables. The setup job stores them where the app and every job read them;
anything an admin later changes in the app wins over them.

```bash
databricks bundle deploy -t azure_dev --var ... \
  --var source_traces=<catalog.schema.table> --var source_annotations=<catalog.schema.table> \
  --var source_audit=<catalog.schema.table> \
  --var admins="ana@example.com,data-platform-admins" --var approvers="..." \
  --var reviewers="..." --var governance="..." \
  --var model_default=<serving endpoint name>
```

The app's service principal still needs `SELECT` on each source table: the
setup job prints the exact GRANT statements. (untested.md: U23)

The targets are `azure_dev`, `azure_prod`, `aws_dev`, `aws_prod`. The workspace
host comes from your CLI profile; it is written nowhere in this repository.
The setup job creates the tables, prints the GRANT statements for a catalog
owner to run, and runs the gate. (untested.md: U8, U9)

## 5. Attach the sources

Open the app as an admin. Admin, Sources: for each table give its location
(`catalog.schema.table`), press **Read columns**, check the suggested mapping,
and attach. Arbiter reads column names and a 50-row sample to show coverage. It
only ever selects from these tables. Then grant `arbiter-intake` SELECT on each
one (rerun the setup job to print the statements). (untested.md: U1, U2)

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
