# Hand-back

The build brief asks for five things at the end of each stage. The owner chose
to build the gate and all five stages in one run, so this covers all of them.

## 1. The code

One repository, one configuration file (`config/arbiter.yaml`), one bundle
(`databricks.yml`). See the README for the folder map.

## 2. Tests on invented data

`python -m pytest -q` : **84 passed**. No production data was used; the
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

1. **Trace table shape.** The column mapping is a guess. Please attach the real
   table in Admin, Sources and tell me what "Read columns" shows, or send the
   table's schema.
2. **Proving a fix before it is live (U7).** Arbiter supplies the candidate
   text as extra context on the rerun. If Genie One's route does not accept
   that, proof needs a staging agent or space. Which exists in your workspace?
3. **Judge model.** The satisfaction estimate uses thumbs and behaviour signals
   only. The design's judge model is not built, because aligning it needs
   labelled turns that do not exist yet. Build it once there are ten or more?
4. **Where handoffs go.** Tickets and notices leave through two webhook
   addresses read from the environment. Which systems should receive data
   incidents, access requests and recall notices?
5. **Who holds each role.** `roles` in the configuration is empty. Until it is
   filled in, only workspace admins can approve, review or administer.
6. **Cost units.** A rerun is counted as 0.05 units and a verification as 0.10,
   with a cap of 25 a day. These are placeholders until real prices are known.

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
