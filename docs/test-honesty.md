# Do the tests notice?

Measured on 1 and 2 January 2027, on invented data and the simulator. Nothing here has run on a real workspace.

`python -m jobs.mutate --random 200 --seed 271828 --each 60` breaks the product in one place at a time and runs the tests
that reach that place. A place is drawn by chance from 19,792 in all product Python: a comparison turned round, an
`and` made an `or`, a condition that never holds, a number that is one more, a step left out. Each break meets the tests
that run its line, the quickest and the most pointed first, for at most 60 seconds of processor time, and then the kept
record (`tests/record`). What several tests set up together is counted once in those 60 seconds.

A break counts as noticed only when a test fails with it, fails again, and passes without it. A test that waits for a known fault
(`xfail(strict=True)`) goes red when a break hides that fault. Until 2 January 2027 this counted as noticed. It counts for nothing
now, and the figures below are put right: it was one break, `core/sqlshape.py:1011` in seed 14408. The kept record counts only when it
is green without any break.

## The rate

| Sample | Code | Noticed | Share (95% interval) |
| --- | --- | --- | --- |
| Wave one, 60 places | before this work | 32 of 60 | 53% |
| Seed 2027 | first round of tests | 71 of 130 | 55% |
| Seed 4093 | second round | 98 of 130 | 75%, judged by a looser rule: it may be a little too high |
| Seed 7301 | third round | 100 of 130 | 77% |
| Seed 9011 | fourth round | 98 of 130 | 75% (67% to 82%) |
| **Seed 14407** | `tests/behaviour` added | **208 of 240** | **87% (82% to 91%)** |
| Seed 620931, drawn by an independent reviewer | the same tests, a little later | 141 of 160 | 88% (82% to 93%) |
| **Seed 880217** | with what the reviewer asked for, and the tool put right | **209 of 240** | **87% (82% to 91%)** |
| **Seed 271828** | numbers written in one place only, and tests for lines that no test ran | **180 of 200** | **90% (85% to 94%)** |

**The bar is 95%. It is not met.** Every seed was new when it was used. The tests written for the survivors of a sample
came after it was counted, and do not change its figure. The three before the last
together: 558 of 640, 87% (84% to 90%). In the modules where a silent break hurts most it was 316 of 349, 91% (87% to 93%), when seed 14408 below is
counted as well. In the last sample those modules had 59 of 61, 97% (89% to 99.6%). 200 places are too few to say that 90% is better than 87%: the two
ranges overlap.

| The new samples | Noticed | Share | Without the breaks that change nothing |
| --- | --- | --- | --- |
| All product Python, seed 14407 | 208 of 240 | 87% (82% to 91%) | 208 of 227 = 92% (87% to 95%) |
| Where a silent break hurts most: a second sample drawn from there alone, seed 14408 | 116 of 130 | 89% (83% to 94%) | 116 of 127 = 91% (85% to 96%) |
| The same modules, both samples together | 192 of 213 | 90% (85% to 94%) | 192 of 207 = 93% (88% to 96%) |

Where a silent break hurts most is `CRITICAL` in `jobs/mutate.py`: `rules/engine.py`, `agents/friday/holds.py`, `board/`, and in
`core/` approvals, privacy, truth, pipeline, queue, recalls, seal, erasure, fixes, certified, sqldiff, sqlshape and answer. They hold 6,920
of the 19,424 places there were then. Which breaks change nothing was judged by the person who wrote the tests. Each has its reason below, so that somebody
else can disagree.

The seeds were new, but not every place was: whoever wrote the tests had already broken whole files place by place. At least 44 of the 240
places and 51 of the 130 had been tried that way. Of the places never tried 169 of 196 (86%) and 69 of 79 (87%) were noticed. The overlap makes
little difference to the whole product, and flatters the critical modules by about two points.

| Of the 240 places of seed 14407 | Noticed |
| --- | --- |
| Conditions and steps left out | 102 of 109 = 94% |
| Comparisons (often `<` against `<=`) | 53 of 62 = 85% |
| Numbers | 53 of 69 = 77% |
| `agents` | 31 of 35 = 89% |
| `core` | 139 of 164 = 85% |
| `app`, `board`, `rules`, `intake`, `jobs` | 38 of 41 = 93% |
| 147 of the 208 | by `tests/behaviour` |
| 16 of the 208 | by the kept record alone: it says that something changed, not that it is wrong |

## What moved it

`tests/behaviour` holds about 4,500 small tests in 56 files and takes about a minute on one processor. Each file takes one promise of
the product and tries it over whole tables of cases: both sides of every limit, ties, empty and missing input, an order that must not
matter, a step cut short in the middle, two workers at once, a service that fails. Many compare the product with a second, slower way
to the same answer: statements are run on a small database, reading through the privacy gate is compared with reading a store that
never held the hidden rows, counts are made again by hand. None repeats the code it tests. Most look
at what a message must name and not at how it says it, but some do compare whole sentences (`test_troubles.py`, `test_sentences.py`, `test_desk.py`,
`test_certified_side.py`): whoever rewords one of those has to change the test as well. Alone,
before the last eight files were written, they noticed 72% of 600 places (seed 81551).

## Why it stops short of 95%

- **13 of the 32 survivors change nothing anybody could see.** With about one place in eighteen like that, 95% of all places is the most
  that any tests could reach. The fair goal is 95% of the rest. The interval of the critical modules now reaches it, the measured rate does not.
- **Numbers are the weakest kind.** A page of 5,000 rows, a pause, the fifth digit of a rounded figure: a good part of them is a
  matter of taste, and a test that pinned them would be in the way of whoever has a reason to change one.
- **60 seconds is a limit.** One of the 46 survivors is noticed by a test that was there and did not get its turn: more than
  1,500 tests run that line.
- **19 were real gaps in the sample of 240, and 11 in the sample of 130.** 20 of those 30 are closed or had a test already. The others are marked open below.

What would help most now: run `--random` every night with a new seed (the workflow does) and read its survivors weekly.

## Faults of the product that came to light

These tests are marked as expected failures that must be unmarked when the fault is gone (`xfail(strict=True)`). Four more are gone since: the oldest figure
of a contested definition, a change without a time that counted as one of this moment, a lesson that gave a small group away, and the reasons of a lifted hold that were kept for ever.

| Where | What is wrong |
| --- | --- |
| `core/answer.py` | "$5M (about €4.6M)" is taken for one amount; a metric that is called a loss is not known as one |
| `core/sqlshape.py` | `upper(region) = 'WEST' GROUP BY region` can give two groups and is read as one; so can a group by a column of an optional table |
| `core/sqlshape.py` | `lower(region) = 'west' AND upper(region) = 'WEST'` is taken for a condition no row meets |
| `core/sqlshape.py` | a UNION ALL of a whole table and a part of it ends the reading; a name from WITH that only a condition uses is not followed to its table |

## The planted faults

`tests/mutants.yaml` holds 93 faults that reviews and this work planted by hand. On 2 January 2027 the tests noticed 90 of them, three by the kept record alone.
Two of the other three have a written reason why nothing can notice them. The third (a change a hundred days ago counts as just before the
answer) was a real gap: `tests/behaviour/test_the_day_it_was_asked.py` has closed it since. This number says less than the one above: whoever wrote
the tests had seen these faults.

## How to use it while writing tests

- `python -m jobs.mutate --every --within core/seal.py --by tests/behaviour/test_seals.py` breaks every place of one file and runs the
  named tests alone. It believes a failing test at once and leaves the record out: an answer in minutes, not a measurement.
- `--out a.json` keeps the result, and `--left a.json` tries again only what survived in it.
- `--random N --seed S --within PATH` draws from a part of the product.

## Every survivor of seed 14407

| Place | The break | What about it |
| --- | --- | --- |
| `core/util.py:128` | two figures below 0.1 count as the same when they are not: rates above all | gap, closed |
| `core/util.py:50` | a time without a zone, or from another zone, is written wrongly | gap, closed |
| `core/truth.py:33` | two figures are told apart by two digits where one is enough | gap, closed |
| `core/learning.py:132` | what was found after a ruling counts as if the person had seen it | gap, closed |
| `core/config.py:61` | the id of the job that checks figures is not read from the installation | gap, closed |
| `core/store.py:892` | with a warehouse id the connection is refused, without one it is tried | gap, closed |
| `core/store.py:950` | a table is protected again, or not at all, because another property is read | gap, closed |
| `core/store.py:1018` | the notes below the columns of a table are taken for columns | gap, closed |
| `app/backend/auth.py:47` | the message beside a refused sign-in is the wrong one | gap, closed |
| `core/health.py:155` | checks that may wait are shown to have waited six minutes | gap, closed |
| `intake/pipeline.py:50` | a row of the very moment of the mark is read again | tie, closed |
| `core/incidents.py:694` | intake skipped in the very moment of its last run | tie, closed |
| `core/fixes.py:315` | another fix sent in the very moment of this one | tie, closed |
| `core/answer.py:477` | a total in the first word of a list's first line is not seen | **gap, open**: in every answer tried the line above the list says the same |
| `core/answer.py:334` | a figure that begins where the one before it ends | **tie, open** |
| `core/learning.py:417` | a review threshold with three decimals | **limit, open**: all shipped ones have two |
| `agents/forensic/agent.py:114` | rows per key are asked for although the definition names the key | **gap, open**: one question more, the same answer wherever the definition is right |
| `agents/auditor/agent.py:35` | a planted case starts with an impact of one | **gap, open** |
| `agents/lineage/agent.py:180` | an hour has 3,601 seconds | **gap, open**: three hundredths of a percent |
| `agents/verifier/reading.py:138` | the names of months may be one letter longer | changes nothing: the longest name in the list beside it has five letters |
| `core/dossier.py:543` | a probability is rounded to five digits | changes nothing: it is stored with four |
| `core/effect.py:103` | without runs, one success is counted | changes nothing: without runs the next line returns |
| `core/incidents.py:675` | two entries are read where one is used | changes nothing |
| `core/recalls.py:53` | the question is not handed to the notice | changed nothing: the notice took a question and did not use it. The question is no longer handed over |
| `core/replay.py:73` | two changes to one finding are tried together | changes nothing: the second replaces the first, and each was tried alone |
| `core/seal.py:71` | the log is read in pages of 5,001 | changes nothing |
| `core/sqlshape.py:1124` | a last round over a single condition | changes nothing: there is no pair to compare |
| `core/stats.py:32` | a sum stops one round later when the rest is exactly 0.000000000001 | changes nothing |
| `core/stats.py:257` | every way of sharing out is counted twice | changes nothing: only their ratio is used |
| `core/store.py:678` | no pause between two tries | changes nothing but the time it takes |
| `core/store.py:763` | the count of a thread's statements starts at one | changes nothing: only differences are used |
| `intake/cluster.py:146` | a mean is divided by one too many | changes nothing: the next line brings it back to length one |

## Every survivor of seed 14408

| Place | The break | What about it |
| --- | --- | --- |
| `core/approvals.py:443` | of two workers that see an approved fix, the one that lost the race sends it as well | gap, closed: the most serious of all |
| `core/pipeline.py:47` | a worker reports an old version of a case as the one it has seen | gap, closed |
| `core/erasure.py:172` | an erasure writes word counts where there were none | gap, closed |
| `core/answer.py:232` | "2026: net revenue was $5M" gives two figures | gap, closed |
| `core/sqlshape.py:322` | a shared column is tied to one of two tables joined inside | gap, closed |
| `core/sqlshape.py:1082` | `coalesce(region, 'none') IN (...)` is not followed | had a test, which was left out by the limit of 60 seconds |
| `core/sqlshape.py:1011` | the ELSE of `CASE WHEN region IS NULL` is no longer read | gap, closed: it was counted as noticed by mistake |
| `core/fixes.py:21` | 61 runs for a question in doubt, not 60 | **limit, open** |
| `core/sqldiff.py:262` | a count over something that is no column is compared as if it were | **gap, open** |
| `core/sqlshape.py:499` | a missing part of a statement is not refused there | **gap, open**: no statement is known that gets there |
| `core/sqlshape.py:1266` | a condition on a column without a table name is sorted by the letters of the name | **gap, open** |
| `core/erasure.py:134` | the keys of a person's questions are looked up once more | changes nothing: they are in the list already |
| `core/privacy.py:809` | groups are counted row by row although nothing is hidden | changes nothing: slower, and `tests/behaviour` holds both ways to be equal |
| `core/sqlshape.py:901` | the limit between million and billion is 1.77 million | changes nothing: only powers of ten come there |

## What an independent reviewer found

Seed 620931 left 19 survivors of 160. With a tool of his own he tried 130 breaks that `jobs.mutate` does not know (a filter dropped, the other arm of
an `if`, a function that returns nothing): 122 were noticed, 94%. He also took out the role checks of the app one by one.

| Place | The break | What about it |
| --- | --- | --- |
| `app/backend/main.py:588` | anybody may place or lift a legal hold: the answer was still 403, and the hold was placed | gap, closed: `test_refused.py` asks every route that writes as every role that may not, and compares the store before and after |
| `app/backend/main.py:819` | the lessons that hold the verdict of a small group are shown | gap, closed. The fault of the product behind it is in the table above |
| `app/backend/main.py:398`, `822` | the people of a case without a pattern are not counted; counts are withheld from everybody | gap, closed |
| `jobs/run.py:246` | a deployment that names no roles takes everybody's role away | gap, closed |
| `core/queue.py:135`, `core/health.py:124`, `agents/auditor/agent.py:82`, `agents/reconciler/agent.py:252`, `app/backend/agents_view.py:54`, `app/backend/exchange.py:45` | small answers and orders of lists | gap, closed |
| `core/sqlshape.py:799`, `1222`, `agents/reconciler/agent.py:46`, `agents/diagnoser/agent.py:214`, `core/benchmark.py:44`, `core/review.py:72` | | **not looked into: open** |
| `app/backend/views.py:185`, `core/store.py:100`, `jobs/run.py:72`, `app/backend/main.py:91` | a page of 501, one marker more in a statement, a fifth digit, one case more in the demo | **open**, a matter of taste |
| `core/effect.py:86`, `117`, `core/queue.py:357`, `core/stats.py:200`, `203`, `core/sqlshape.py:901`, `app/backend/enterprise.py:365`, `434`, `core/erasure.py:80`, `core/periods.py:438` | | changes nothing, as far as the code can be read |

## What seed 880217 left

By kind: conditions and steps left out 107 of 112 (96%), comparisons 53 of 59 (90%), numbers 49 of 69 (71%). `tests/behaviour` noticed 150 of the 209, the
kept record alone 15. In the modules where a silent break hurts most 76 of 84 (90%) were noticed. Nobody has judged for all of the 31 survivors whether
they change anything, so there is no second rate for this sample.

| Place | What about it |
| --- | --- |
| `core/gate.py:24` | who handles no health data needs a clearance all the same: gap, closed |
| `core/evals.py:71` | a labelled case is asked again with the ruling it led to itself: gap, closed |
| `core/reconcile.py:205` | changes next to nothing: what only a person can settle fails one line later, with another error in the log |
| `core/learning.py:417` | **open**, as in seed 14407 |
| `app/backend/auth.py:31`, `app/backend/guard.py:32`, `core/obs.py:121`, `128`, `core/periods.py:402`, `411`, `core/privacy.py:318`, `core/replay.py:24`, `core/databricks_platform.py:164`, `core/stats.py:132`, `core/sqldiff.py:160`, `core/answer.py:267`, `429`, `intake/pipeline.py:183`, `agents/diagnoser/agent.py:93`, `agents/repairer/agent.py:79`, `agents/friday/worth.py:44`, `agents/sceptic/agent.py:138`, `agents/steward/agent.py:353` | **open**, a number each. Some are a matter of taste (a pause, a page, a length); nobody has looked at every one |
| `core/stats.py:230`, `core/fixes.py:168`, `core/effect.py:109`, `core/sqlshape.py:997`, `1287`, `agents/repairer/agent.py:89` | **open**, a limit or a tie each |
| `agents/diagnoser/agent.py:285`, `core/sqlshape.py:1434` | **open**, a condition each |

## What seed 271828 left

Drawn on 2 January 2027 in a copy of the tree with the kept record and the map built again, on two processes. Noticed: conditions and steps left out 97
of 103 (94%), comparisons 45 of 47 (96%), numbers 38 of 50 (76%). 8 of the 180 were noticed by the kept record alone. Before it, two things were done about numbers.
About sixty default numbers that stood in the code beside the same number in `config/arbiter.yaml` are gone: a setting that is missing now gets the shipped
number, from one place (`Config.setting`). And the code was run once with every line counted: 98 lines in 100 were run by a test, and most
of the rest have one now (`test_seldom_reached.py`).

| Place | What about it |
| --- | --- |
| `core/incidents.py:504` | a finding that was turned away would count as a suspended agent: gap, closed |
| `core/learning.py:85` | a verdict with a reader and no ruling would count as ruled on: gap, closed |
| `core/obs.py:64` | the step a failure names itself: gap, closed |
| `core/store.py:166` | yes and no come back as 1 and 0: gap, closed |
| `app/backend/main.py:61` | the demo is built only over an empty store: gap, closed |
| `migrations/m0001_reopened_at.py:6`, `core/sqlshape.py:1144`, `agents/repairer/agent.py:89`, `core/databricks_platform.py:766` | changes nothing but the time it takes, as far as the code can be read |
| `app/backend/main.py:74`, `94` | only the invented demo |
| `jobs/run.py:63`, `core/store.py:888`, `core/privacy.py:355`, `core/ledger.py:122`, `app/backend/exchange.py:116`, `core/learning.py:418`, `core/databricks_platform.py:437` | **open**, a number each: a sample, a pause, a length, a rounding, a cost of nothing |
| `agents/lineage/agent.py:249` | **open**, a load on the very day a period ends |
| `agents/sentinel/agent.py:200` | **open**, the weight of a case that no person asked for |
