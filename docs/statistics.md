# How sure is Arbiter, and how often is it wrong?

Every number here comes from simulation or from exact counting on **invented data**. Nothing has run on a real workspace.
What a simulation shows is that the method keeps its promises when the world behaves as described below. It does not show
that your workspace behaves that way: how often people react to an answer is the number that matters most, and it is unknown
until Arbiter has read a few weeks of real traces.

## Where each number comes from

`tests/decision/` draws worlds at random, each with a known truth, and plays them through the product's own code
(`core/stats.py`, `core/effect.py`, `core/fixes.py`, `core/ledger.py`, `agents/auditor`, `core/learning.py`, `core/evals.py`).

- Each world has its own seed, so "10,000 worlds" are 10,000 different inputs.
- The normal test suite plays a few hundred of each kind. `ARBITER_DEEP=1 python -m pytest -s tests/decision` plays the
  numbers below and prints them again. It takes about two hours of processor time.
- The brackets give the 95% range for the measured rate.
- "Exact" means every possible result was counted, with no random draw.

## Did the fix help? (the watch)

Two weeks before and after a fix ships, Arbiter compares how often its questions failed with how often other questions of
the same subject area failed. Only answers somebody reacted to count, and a person counts once per side of the comparison: for the
fixed questions together, and for each question they are compared with. Their last reaction is the one that counts. A shared move
is taken off both as points and in proportion, and the wider range is used. If the result is unclear the watch runs once more for as long again.

A fix is useful when it takes off ten points, or half of the failures where there are fewer than twenty in a hundred. When another
fix to the same questions shipped, or was rolled back, inside the time compared, only the days between the two count.

The worlds: two questions that the fix touches, asked 1, 3 or 8 times a day each; 10% to 60% of answers get a reaction; the
questions fail 30% to 90% of the time before; at the same moment everything else in the workspace may get better or worse, in
points, in proportion or in odds. The case opens with a complaint, as real ones do.

| What was true | What the watch said | Limit | Measured |
| --- | --- | --- | --- |
| The fix did nothing | helped | 5% | 163 of 10,000 = 1.6% (1.4% to 1.9%) |
| The fix did nothing | harmed | 5% | 153 of 10,000 = 1.5% (1.3% to 1.8%) |
| The fix did harm (half of the good answers now fail) | helped | 1% | 11 of 10,000 = 0.11% (0.05% to 0.2%) |
| The fix did nothing, and another one to the same questions, up to 9 days away, did all the work | helped | 5% | 57 of 2,000 = 2.9% (2.2% to 3.7%) |
| The fix did nothing, 12 people a question, each reacts once on average | helped | 5% | 31 of 2,000 = 1.6% (1.1% to 2.2%) |
| The fix did nothing, 12 people a question, each says the same four times | helped | 5% | 13 of 2,000 = 0.7% (0.4% to 1.1%) |
| The question failed in 2% to 9% of answers and never again after the fix | sent back | 5% | 0 of 1,500 (0% to 0.25%) |
| Nobody reacted after the fix | anything but "unclear" | 0% | 0 of 2,000 |

Power, for a fix that takes failures from 70% to about 10%:

| Answers a day to the fixed questions | Share with a reaction | Found |
| --- | --- | --- |
| 2 | 30% | 73.0% of 1,000 |
| 6 | 30% | 92.3% of 1,000 |
| 16 | 50% | 96.7% of 1,000 |

A fix that ends failures which were rare to begin with (2% to 9%) is called helpful in 19% (290 of 1,500), with 140 or 280 reactions a fortnight.

A fix that did nothing is sent back as "no use" in 7% (713 of 10,000) of worlds, and a harmful one is sent back in 43% (4,310 of 10,000). **The rest end
as unclear.** An unclear fix closes without being called useful: its case is not reopened, and it counts neither for nor
against the fix type.

## Does the fix work before it ships? (the proof)

Every failing question is asked again with and without the fix, three times each way. An unclear result buys another set
of runs, at most three sets. The test is exact, compares each question only with itself, and shares its 5% over the three looks.

| What was true | What the proof said | Limit | Measured |
| --- | --- | --- | --- |
| The fix did nothing, 1 to 8 questions of any difficulty | passed | 5% | 148 of 10,000 = 1.5% (1.3% to 1.7%) |
| The same, one question right half of the time | passed | 5% | 84 of 10,000 = 0.8% (0.7% to 1.0%) |
| The same, four such questions | passed | 5% | 177 of 10,000 = 1.8% (1.5% to 2.1%) |
| The same, eight such questions | passed | 5% | 228 of 10,000 = 2.3% (2.0% to 2.6%) |
| The fix works and breaks one of twelve benchmark questions | passed | 5% | 0 of 10,000 (0% to 0.04%) |
| The fix works and harms nothing, and every benchmark answer varies a lot | not passed | none set | 1,023 of 10,000 = 10.2% (9.6% to 10.8%) |

| Failing questions | Right without, with the fix | Runs on average, benchmark included | Passed |
| --- | --- | --- | --- |
| 1 | 0%, 100% | 72 | 99.98% of 10,000 |
| 1 | 10%, 90% | 69 | 91.2% of 10,000 |
| 4 | 10%, 90% | 84 | 99.96% of 10,000 |
| 8 | 20%, 70% | 113 | 99.9% of 10,000 |
| 4 | 30%, 60% | 94 | 60.6% of 10,000 |

**Does it break what is right today?** Twelve benchmark questions at most are looked at, those that use the same sources as the
case first. Each is asked six times with the fix. One that is right every time is done. One that fails is in doubt, and is asked
again three times without the fix and three times with it, until the pairs say that it got worse or that it did not, for at most
ten rounds. All questions in doubt are also judged together, so that a small loss everywhere is seen. The check stops at the first
harm it is sure of.

A question whose answers vary anyway soon looks alike with and without the fix, even when it lost half of its right answers. So the
runs that are left go to those questions, the least settled first, until their runs are 20 times likelier without harm than with
half of the right answers lost (a likelihood ratio, each side at the rate that suits it best), or 60 runs each way are made, or all
72 sets are used (216 runs, the most a proof of harm may cost, as before). A question right less than a third of the time without
the fix has little to lose and gets no more runs. Questions that are still open then do not stop the fix by themselves. They are
counted, and **the person who approves reads how many they are and that one of them can have lost half of its right answers.**

| What the fix does to twelve benchmark questions that were always right | Passed all the same, of 10,000 | With three runs each way, of 3,000 |
| --- | --- | --- |
| One is now right a third of the time | 15 = 0.2% (0.1% to 0.3%) | 26.9% |
| One is now right half of the time | 188 = 1.9% (1.6% to 2.2%) | 55.2% |
| Two are now right half of the time | 4 = 0.04% (0.01% to 0.1%) | 31.0% |
| All twelve are now right 80% of the time | 38 = 0.4% (0.3% to 0.5%) | 30.6% |
| One is now right 70% of the time (no limit set) | 2,646 = 26% (26% to 27%) | not measured |
| All twelve are now right 90% of the time (no limit set) | 5,967 = 60% (59% to 61%) | not measured |

| One of twelve loses half of its right answers, and answers varied before | Passed, of 10,000 | Passed, and the approver was not told of open questions |
| --- | --- | --- |
| It was right 90% of the time, the others always | 2.3% | 2.3% |
| It was right 80% of the time, the others always | 3.1% | 2.8% |
| It was right 70% of the time, the others always | 3.9% | 3.0% |
| All were right 90% of the time | 3.3% | 2.0% |
| All were right 80% of the time | 8.2% | 0.4% |
| All were right between 90% and 100% of the time | 2.1% | 2.1% |
| All were right between 70% and 100% of the time | 5.4% | 1.1% |

Before the runs that were left were used this way, 14% to 45% of such fixes passed (1,500 to 2,000 worlds of each kind), and the text said that they are found.

**What it still misses is a question that lost less than half of its right answers.** The proof says so to the person
who approves it, and says it when no benchmark question uses a source the case is about.

| A good fix that harms nothing, when the benchmark answers | Passed, of 10,000 | Benchmark runs, average and most |
| --- | --- | --- |
| never vary | 100% | 72, 72 |
| vary for three of twelve questions (right 70% to 100% of the time) | 97.7% | 109, 216 |
| vary a little everywhere (right 90% to 100% of the time) | 99.6% | 120, 216 |
| vary a lot everywhere (right 70% to 100% of the time) | 89.7% | 194, 216 |

One question right 0 of 3 times before and 3 of 3 after is not proof: chance does that once in twenty. It now takes a second set.

## Do teams disagree? (the split test)

`stats.split_test` shuffles the team names over the same ratings. A team counts from three ratings on.

| What was true | Measured |
| --- | --- |
| Two to six teams that rate alike, called a split (limit 5%) | 225 of 10,000 = 2.3% (2.0% to 2.6%) |
| Two teams, the worst of 75 designs (exact) | 3.9% |
| Two teams of 3, 90% against 10% approve, found | 0 of 2,000: six ratings can never show a split |
| Two teams of 5, found | 73.9% of 2,000 |
| Two teams of 10, found | 96.1% of 2,000 |

## Did a table or a whole area get worse? (the ledger)

An area is compared with itself a fortnight earlier. A table is compared with the rest of its area over the same time. Nobody knows by
which rule an area-wide trouble works, so a table is named only when four of them fail to explain it: the same change of the
odds, the same multiple of the failures, the same share of the good answers lost, the same number of points. A person counts once
for a question in each fortnight.

The worlds: two areas of six tables, none, one or two of them broken by 30 to 50 points in equal shares, areas that move as a
whole in most worlds, 10 to 120 answers a table, 15% to 60% with a reaction.

| What was measured | Limit | Measured |
| --- | --- | --- |
| Reported table falls that are not real | 10% | 32 of 1,158 = 2.8% (1.9% to 3.9%), in 10,000 worlds |
| Reported area falls that are not real | 10% | 8 of 3,503 = 0.2% (0.1% to 0.5%) |
| No table broken, and one is named | 5% | 13 of 3,334 = 0.4% (0.2% to 0.7%) |
| A whole area falls, and a table is blamed | 5% | 7 of 3,000 = 0.2% (0.1% to 0.5%) |
| The same, tables that failed in 5% to 40% before: all fail twice as often | 5% | 17 of 3,000 = 0.6% (0.3% to 0.9%) |
| The same, three times the odds | 5% | 10 of 3,000 = 0.3% (0.2% to 0.6%) |
| The same, 30% of the good answers lost | 5% | 37 of 3,000 = 1.2% (0.9% to 1.7%) |
| The same, 25 points more | 5% | 8 of 3,000 = 0.3% (0.1% to 0.5%) |

**The first line depends on how often tables really break.** In a workspace of twelve tables where nothing ever breaks, every
alert is false: computed daily, that is about 2 a year (195 in 100 simulated years). To keep false alerts under 10% of all
alerts there, about 18 real falls a year have to be found.

Power, for one table that fails 40 points more often:

| Reactions to its answers in a fortnight | Found within three weeks, computed daily |
| --- | --- |
| 10 | 7.5% of 1,000 |
| 21 | 30.5% of 1,000 |
| 70 | 90.6% of 1,000 |

A table that breaks in the same fortnight in which its whole area gets worse is much harder to tell apart, and is often reported as the area alone.

A quiet table can break without the ledger noticing. The Sentinel, which reads table changes, does not depend on reactions.

## How many verdicts slip through wrong? (the second looks)

Each night the Auditor draws from the cases closed since the last draw, at least 3 and a tenth of them, half from the
verdicts that only just skipped review. The chance each case had is stored, and the estimate weighs each look by it.

| What was measured | Limit | Measured |
| --- | --- | --- |
| The true rate lies under the upper bound (95% meant) | 93% | 1,999 of 2,000 = 99.95% |
| The true rate lies above the lower bound (95% meant) | 93% | 1,984 of 2,000 = 99.2% |
| Lowering the review threshold is proposed although 2.1% are wrong (target 2%) | 5% | 223 of 10,000 = 2.2% (2.0% to 2.5%) |

Both bounds are wider than they need to be. It takes 149 random looks without a mistake to show that at most 2% are wrong.

## May a change to the rules go in? (the gate)

A change is refused when one labelled case would newly get a wrong verdict that skips review. Otherwise it passes when
the labels show, with 95% confidence, that such mistakes stay under 5% of cases. That takes **59 labelled cases**. With
fewer the answer is "needs N more labels". A change whose true rate is just above the limit passed 117 of 10,000 times = 1.2%
(1.0% to 1.4%).

## Does Arbiter remember what people said?

Not a rate but a rule, checked after every step of random sequences of rulings, dismissals, second looks and fixes that helped or
harmed: what is counted as the truth is the latest ruling by a person, and nothing else. It held in 6,000 sequences of twelve steps, and
in 2,000 more in which the evidence expired in between (3,538 quarters passed). A cause is never forgotten because
its evidence is. When memory is built again from scratch, experiment counts survive only for cases that are in the labelled set.

One ruling cannot be read back: a verdict confirmed after its fix was rejected is stored like a dismissal. The case then teaches nothing, and the log says so.

## The ranges themselves

| Range | Limit | Measured |
| --- | --- | --- |
| One rate | 93% | never below 95.05% (exact, 9 sizes and 199 rates) |
| Difference of two rates | 93% | 9,743 of 10,000 = 97.4%; never below 96.2% (exact, 16 designs and 95 pairs of rates) |
| Effect of a fix, when nothing else moved | 93% | 9,783 of 10,000 = 97.8% |

The range for a difference is not exact on each side: in the worst case counted it lies wholly above, or wholly below, the truth 3.1% of the time, where 2.5% is meant.

## What these numbers do not cover

- **People who only ever complain.** If nobody approves an answer that works, every reaction is a complaint. The failure rate is then
  100% before and after, and the watch ends as unclear and the ledger stays silent.
- **Reactions that change with the fix.** If telling people about a fix makes the pleased ones react more, the fix looks better than it is.
- **Answers that hang together.** A person counts once, but colleagues who talk to each other still count as independent people. Where a
  trace names no person, the conversation stands in for one.
- **Two fixes to the same questions close together.** Few days are left to compare, so both usually end as unclear.
- **Trouble that follows none of the four rules.** Tables whose failures cannot rise any further, for example, move less than the
  others. With 1,000 reactions a table and one design of three, a table was then blamed in 13 of 60 worlds.
- **Flaky answers.** Whether the Diagnoser blames a table for answers that merely vary is not measured here. It belongs to its access test.
- **Slow harm.** A fix is judged at the end of its watch, not day by day.
- **Second looks nobody takes.** The estimate uses the ones people decided. If they skip the hard cases, it is too low.
- **How a real Genie answers twice.** The proof assumes that runs of one question are independent of each other.
