# Hand-back

For the owner: what you have, how far it can be trusted, and what is needed from you. Written on 1 January 2027.

**Every figure on this page comes from the simulator and invented data. Nothing has run on a real Databricks workspace.**
A good figure here shows that the logic holds. It does not show that the platform behaves the way the simulator assumes.

## In one minute

- **Built:** the gate and all five stages of the design document, at your request in one run instead of one stage at a time.
- **Ready for:** a supervised pilot on a non-production workspace, with synthetic or de-identified data, and with reruns,
  sending, auto mode and hosted models off at the start. Its purpose is to work through [untested.md](untested.md).
- **Not ready for:** production use on real health data. That decision needs evidence only a workspace can give (below).
- **Waiting for you:** four answers, at the end of this page.

## How good the verdicts are

| Question | Measured | Basis |
|---|---|---|
| Does a wrong verdict close without a person? | 0 in 18,000 distinct cases, 600 in each of 30 kinds of fault; 0 in another 3,100 on the merged code. With reruns on: 0 in 3,100 | Rules as shipped |
| Is a wrong "certified" figure told to somebody? | 0 in the same 18,000 | The same |
| How many cases need a person? | 62% of the 3,100. One plain fault with all its evidence there: 4% | Most kinds of fault are hard on purpose, so this is not the share to expect in use |
| How often is the cause right before a person looks? | 70.2% of the 18,000. One plain fault: 100% of 100 on the merged code, 99.7% of 600 before | The same |

What to keep in mind:

- **Zero is not never.** Zero in 600 still allows a true rate of about 0.5% for one kind of fault. Two kinds of case that
  a reviewer invented still get past, because nothing Arbiter can read shows them: a table a few hours late that the workspace reports as fresh, and a
  question that fits two metrics, one of them with no page, while the checker is out as well.
- **The same people wrote the faults and the agents.** How faults nobody has shown us will do is not known.
- **Two faults at once are only half solved.** The system asks a person rather than miss one, but it names both causes in
  about seven of ten cases with two, and in four of ten with three.
- **A person is asked on purpose** for every "the person was mistaken", for every cause no admin has approved yet, and whenever two
  checks of a figure differ.

What each agent adds is measured in [agents.md](agents.md). The Verifier, the Diagnoser and the Lineage agent carry most
of it. Without the Lineage agent wrong verdicts do get through. Some agents change no verdict: they say how far a failure reaches and who relied on it.

**A better set of rules waits for an admin.** It is version 2027.01-4. The version before it was no worse than the present rules in any kind of fault and
better where there is no checker or a metric has two certified definitions: 74.9% right instead of 70.2%, with no more
cases for a person (the 18,000). One rule has changed since: a unit that is missing counts as an error only where the rest of the query is as certified.
In 1,800 new cases the present version let no wrong verdict through without a person. It was not run on the 18,000. It lets Arbiter name a cause without a checked figure, only when two certified queries show it. Nothing changes until an
admin approves it.

## How the rest holds up

| Area | Result | Where |
|---|---|---|
| **Proof of a fix** | A useless fix passes 1.5% of the time. A benchmark question that is mostly right today and lost half of its right answers is found about 19 times in 20. When answers vary so much that the runs do not settle it, the approver reads how many questions stayed open. One that lost less can pass | 10,000 simulated worlds for each claim, [statistics.md](statistics.md) |
| **Decisions and sending** | One decision per fix, a rejected fix is never sent, and a changed text is never sent on an old approval | Every order of two approvers and a worker |
| **The log** | 5,000 of 5,000 changes made behind Arbiter's back were found and located. When the daily check has found one, the page says "broken" until an admin writes down how it came about. That covers what was on their screen: another difference, or the same line changed again, opens it again | [security.md](security.md) |
| **Failures** | A write that fails at any position, and outages from five minutes to twelve hours, end like the run without them | The demo cases, both modes |
| **What people read** | A second reader, written apart from the product, judges every sentence sent or shown on the case, desk and my-feedback pages from the database alone. Over five played histories of 60 days, and cases of every kind of invented fault, it finds none untrue. On the way it found one that mattered: a person was told that a right answer was wrong. That is repaired. Of untruths planted to test the reader, it must notice at least 95% of every kind | `tests/product/eyes.py` |
| **Screens** | 540 views (27 addresses, five roles, dark and light, 1480 and 390 pixels wide) without an accessibility violation or sideways scrolling; lowest contrast of text 4.6. Approve, send back, reject and review work by keyboard alone. When a part of an answer cannot be read, the page names that part and keeps the rest | `app/frontend/checks` |
| **Cost** | At most 228 statements and 5.4 cost units for a case, reruns on. The limits are 260 and 8 | Before the last changes to the agents |
| **Tests** | The bar for the tests themselves, 95%, is **not met**: of 200 breaks put into the code by chance, 180 were noticed (90%) | [test-honesty.md](test-honesty.md) |

**When a fix is taken back** and Arbiter could not undo it at its target, or nobody knows, the fix reads "Taken back here, may
still be live" and an alert stays open. An approver looks at the target, undoes the change there and presses **I undid it by
hand**. No connector for a real workspace can undo anything yet, so there this happens every time.

**When the certified figure itself is in doubt,** because two checks of it differ or a table it is worked out from was found wrong, no text
and no list of recalls states it and the benchmark does not learn it, even after a person approved the case.

## The exit tests of the design document

| Stage | Exit test | Result on invented data |
|---|---|---|
| Gate | Every dependency is cleared or has a fallback | **Not passed, and it should not be.** The gate reports Genie One and Genie One Tracing as blocked because no compliance owner has cleared them. Only a person can |
| 1. Foundation | Every thumbs-down of the last week appears as a case with its trace | Passed |
| 2. Verdicts and consequences | Twenty past cases receive verdicts a reviewer agrees with | Passed on 40 labelled cases. The "reviewer" is the label in the invented data, not a person |
| 3. Reach and proof | One fix shows a measured improvement and no regression | Passed against the simulated platform |
| 4. Ledger and recalls | One recall is traced end to end in a rehearsal | Passed |
| 5. Living layer | A planted bad case is caught without help | Passed |

## What only a workspace can settle

1. **The three points that block a deployment** (B1 to B3 in [untested.md](untested.md)): tracing cleared for health data, the access
   rules of the annotations table, and the identity the checker runs as.
2. **Every connection to the platform:** the shape of the trace table, reruns through Genie One, the Genie Code task, grants, secrets.
3. **Whether a draft carried in a rerun changes the answer at all** (U7). Every "the fix works" rests on it.
4. **The queue on Delta at real volume** (U25, U26, U30). If commits are slow, the live tables move to Lakebase, a known change.
5. **Redaction on real questions,** judged by the privacy owner. Patterns alone leave about one question in ten that names a
   person untouched, on an independent set. The second pass by a hosted model has never met a real model.

## What is needed from you

1. **Where should notices go?** A data incident, an access request and a recall notice have to reach somebody outside the app.
   Arbiter can post each to an address you give it, such as a ticket system or a channel. Until then they stay in the app.
2. **Which serving endpoint may the agents use?** One name is enough (`models.default`). Without one everything works but the
   Analyst's proposals, FRIDAY's written brief and the second redaction pass.
3. **What do things cost?** A rerun counts as 0.05 units, a check as 0.10, a model call as 0.02. These are placeholders.
4. **Who clears the compliance gate, and who judges the redaction?** Nobody in this project can.

## Where the build differs from the document

- **Source tables are attached in the app** (Admin, Sources) with a column mapping, at your request.
- **Folders and tables were added:** `core/`, `jobs/`, `migrations/` and `tests/`; tables for settings, the redacted copy of a
  turn, the queue, the seals of the log and others. `board/schema.py` lists them all.
- **Known pattern.** When a fix for the same question has already been sent, and a new report is about an answer from before it that
  states the very same wrong figure, and the Verifier finds that figure wrong for the day it was asked, it gets the earlier verdict and a reply. Any other
  answer is investigated.
- **Order of the rules.** "The definition is contested" is tried before "the person was mistaken", so a split between teams is
  never told to one team as its mistake.
- **Arbiter edits nothing by itself.** It drafts an instruction and hands it to the owner's queue.

## How it got here

The first build was judged too thin. Since then it was reworked in several passes, each ending with reviewers who had not
written the code and tried to break it with scripts of their own. Every finding they confirmed was fixed or is named on this
page, in [untested.md](untested.md) or in [test-honesty.md](test-honesty.md).

| Pass | What it brought |
|---|---|
| 1 and 2 | The gate and five stages; then FRIDAY, the agent board and learning |
| 3 and 4 | The work queue, grouping, service targets and the evaluation gate; then three review rounds for security, parallel work and operations, which ended in the approval for a pilot above |
| 5 | The evidence page, 60 days of played history, incidents, the audit trail and search |
| Enterprise waves 1 to 4 | The bar in [enterprise-plan.md](enterprise-plan.md): a generator of faults, four new investigators, a full reader of SQL, statistics that state their error, the sealed log, restore, checked sentences, and these documents |

The approval for a pilot was given after the fourth pass. The later waves were attacked by reviewers too, but nobody has signed off the whole again.
