# Do the tests notice?

Measured on 1 January 2027, on invented data and the simulator. Nothing here has run on a real workspace.

`python -m jobs.mutate --random 130 --seed 9011 --each 60` breaks the product in one place at a time and runs the tests
that reach that place. A place is drawn by chance from about 18,500 in all product Python: a comparison turned round, an
`and` made an `or`, a condition that never holds, a number that is one more, a step left out. Each break meets the tests
that run its line, the quickest and the most pointed first, for at most 60 seconds of processor time, then
`tests/wiring/test_single_steps.py`, then the kept record (`tests/record`).

A break counts as noticed only when a test fails with it, fails again, and passes without it. That rule was not always
there. One test that failed now and then, and one line of the record that depended on the order inside a set, had been
counted as noticing 22 breaks they never looked at. Those samples were judged again, and the corrected figures are below.

## The rate

| Sample | Code | Noticed | Share |
| --- | --- | --- | --- |
| Wave one, 60 places | before this work | 32 of 60 | 53% |
| Seed 2027 | first round of tests | 71 of 130 | 55% |
| Seed 4093 | second round | 98 of 130 | 75%, measured before the rule above: it may be a little too high |
| Seed 7301 | third round, random boards and inputs found by search | 100 of 130 | 77% (read as 89% at first) |
| Seed 9011 | fourth round | **98 of 130** | **75%** (95% interval 67% to 82%) |

**The bar is 95%. It is not met.** Every seed was new when it was used, and the tests written for its survivors came after
it was counted.

| Of the last two samples, 260 places | Noticed |
| --- | --- |
| Conditions and steps left out | 111 of 133 = 83% |
| Comparisons (often `<` against `<=`) and numbers | 87 of 127 = 69% |
| The readers of statements, answers and periods | 37 of 43 = 86% |
| The rest of `core` | 97 of 126 = 77% |
| `agents` | 35 of 52 = 67% |
| 38 of the 198 | by the kept record alone: it says that something changed, not that it is wrong |

## Why it stops at about 77%

- **Written by hand, one test closes about one place.** Going from 77% to 95% means some 3,300 more places. Four rounds
  of 15 to 30 new tests each moved the rate by little. What moved it was breadth: the record (55% to 75%), and for the
  readers a search for inputs (the record alone saw 68% of their breaks before it and 76% after).
- **Of the 32 survivors of the last sample, 11 change nothing anybody could see.** They are a shorter way to the same
  result, a guard before a step that refuses the same thing, or the last digit of a rounded cost. Counted without them the
  rate is 98 of 119 = 82%.
- **Another 9 are limits** (a list cut at 200, a body of 64 kB, a tie between two figures). Tests exist for the limits that
  protect a person or money. Nobody has gone through all of them.
- **12 were real gaps.** Ten are closed now, one was dead code and is gone, one is open and marked below.

What would help most, in this order: run `--random` every night with a new seed (the workflow does) and read its
survivors weekly; search inputs for the agents as was done for the readers; take redundant guards out of `core/sqlshape.py`
and `core/periods.py`.

## The planted faults

`tests/mutants.yaml` holds 93 faults that reviews and this work planted by hand. 85 were put in again on the code of this
day: 79 were noticed at once. Four of the other six have a test now. Two change nothing that can be seen, and the file says why.
The other eight came with the last review. It planted 22 faults in the newest code: 17 were noticed by ordinary tests, two by the
record alone, three by nothing. Those five have a test of their own now, and each of the eight was seen to fail one.

## Every survivor of seed 9011

| Place | The break | What about it |
| --- | --- | --- |
| `core/privacy.py:630` | entries everybody may see are treated like the others | gap, closed |
| `core/privacy.py:653` | patterns lose their sub-cause | gap, closed |
| `core/approvals.py:164` | a draft whose text changed on the desk could pass by policy | gap, closed |
| `core/pipeline.py:99` | a case that came back does not name the fix that failed | gap, closed |
| `core/databricks_platform.py:1030` | the change feed is read without the admin's column names | gap, closed |
| `agents/base.py:114` | the period of the question is not preferred | gap, closed |
| `agents/friday/agent.py:330` | the Verifier is left out when the budget is used up | gap, closed |
| `agents/repairer/figures.py:243` | a join is rebuilt on the wrong column | gap, closed |
| `core/store.py:499` | gathering inside gathering forgets the rows that wait | gap, closed |
| `core/sqlscan.py:74` | an aggregate is not listed | dead code, removed |
| `core/fixes.py:298` | "people only complained" is said when it was so only before or only after the fix | gap, closed |
| `core/sqldiff.py:321` | a period tied to other conditions by an OR is called narrower, not mixed | **gap, open** (stream e) |
| `core/reconcile.py:121` | the time a case was reopened is not looked at | the log entry that is looked up next says the same |
| `app/backend/enterprise.py:254` | the cases behind log entries are not read in advance | slower, same answer |
| `core/periods.py:398` | a column counts as coarse | the days are then tried one by one: slower, same answer |
| `core/periods.py:363` | a date that is none is not refused there | `_day`, called next, refuses it |
| `app/backend/views.py:36` | a page of exactly 250 cases is read the other way | both ways give the same rows |
| `core/recalls.py:100` | the question is not handed to the reading of an answer on a stale table | without the name of the metric the question decides nothing in that reading (24 variants tried) |
| `agents/friday/agent.py:89` | an unknown agent may cost 0.1 | an unknown agent has no claims and is never sent |
| `core/databricks_platform.py:926` | lineage reaches four steps by default | every caller says how many |
| `core/util.py:23` | the pace of the demo's played history | demo only |
| `agents/repairer/figures.py:278`, `agents/verifier/agent.py:79` | a cost is rounded to five digits, not four | the fifth digit of a cent |
| `core/incidents.py:841` | 201 fixes are listed for an incident | limit |
| `app/backend/guard.py:33` | a request may be 64 bytes longer | limit |
| `agents/base.py:80` | a follow-up of exactly eight words | limit |
| `core/approvals.py:519` | the number of a retry | limit: it is still tried three times |
| `core/evals.py:117` | the calibration bar for a confidence of exactly 1.0 | limit: the highest confidence of 3,000 boards drawn by chance is 0.99 |
| `agents/auditor/agent.py:114` | the escape alarm when the lower bound equals the target exactly | tie |
| `core/fixes.py:293` | the comparison group has exactly the least number of reactions | tie |
| `core/databricks_platform.py:787` | a failed statement without a code counts as refused, not as an outage | limit: what a real warehouse sends here is not known |
| `agents/forensic/agent.py:136` | how the agent or the aggregate of a statement is spelt in the headline | limit: both spellings are names from the closed list |
