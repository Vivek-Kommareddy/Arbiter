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
  numbers below and prints them again. It takes about an hour of processor time.
- The brackets give the 95% range for the measured rate.
- "Exact" means every possible result was counted, with no random draw.

## Did the fix help? (the watch)

Two weeks before and after a fix ships, Arbiter compares how often its questions failed with how often other questions of
the same subject area failed. Only answers somebody reacted to count. A shared move is taken off both as points and in
proportion, and the wider range is used. If the result is unclear the watch runs once more for as long again.

The worlds: two questions that the fix touches, asked 1, 3 or 8 times a day each; 10% to 60% of answers get a reaction; the
questions fail 30% to 90% of the time before; at the same moment everything else in the workspace may get better or worse, in
points, in proportion or in odds. The case opens with a complaint, as real ones do.

| What was true | What the watch said | Limit | Measured |
| --- | --- | --- | --- |
| The fix did nothing | helped | 5% | 163 of 10,000 = 1.6% (1.4% to 1.9%) |
| The fix did nothing | harmed | 5% | 143 of 10,000 = 1.4% (1.2% to 1.7%) |
| The fix did harm (half of the good answers now fail) | helped | 1% | 11 of 10,000 = 0.11% (0.05% to 0.2%) |
| Nobody reacted after the fix | anything but "unclear" | 0% | 0 of 2,000 |

Power, for a fix that takes failures from 70% to about 10%:

| Answers a day to the fixed questions | Share with a reaction | Found |
| --- | --- | --- |
| 2 | 30% | 73.0% of 1,000 |
| 6 | 30% | 92.3% of 1,000 |
| 16 | 50% | 96.7% of 1,000 |

A fix that did nothing is sent back as "no use" in 8% (838 of 10,000) of worlds, and a harmful one is sent back in 44% (4,352 of 10,000). **The rest end
as unclear.** An unclear fix closes without being called useful: its case is not reopened, and it counts neither for nor
against the fix type.

## Does the fix work before it ships? (the proof)

Every failing question is asked again with and without the fix, three times each way. An unclear result buys another set
of runs, at most three sets. The test is exact, compares each question only with itself, and shares its 5% over the three looks.

| What was true | What the proof said | Limit | Measured |
| --- | --- | --- | --- |
| The fix did nothing, 1 to 8 questions of any difficulty | passed | 5% | 144 of 10,000 = 1.4% (1.2% to 1.7%) |
| The same, one question right half of the time | passed | 5% | 84 of 10,000 = 0.8% (0.7% to 1.0%) |
| The same, four such questions | passed | 5% | 177 of 10,000 = 1.8% (1.5% to 2.1%) |
| The same, eight such questions | passed | 5% | 228 of 10,000 = 2.3% (2.0% to 2.6%) |
| The fix works and breaks one of twelve benchmark questions | passed | 5% | 78 of 3,000 = 2.6% (2.1% to 3.2%) |
| The fix works and harms nothing | not passed | none set | 189 of 3,000 = 6.3% (5.5% to 7.2%) |

| Failing questions | Right without, with the fix | Runs on average | Passed |
| --- | --- | --- | --- |
| 1 | 0%, 100% | 48 | 99.95% of 2,000 |
| 1 | 10%, 90% | 47 | 90.5% of 2,000 |
| 4 | 10%, 90% | 61 | 99.9% of 2,000 |
| 8 | 20%, 70% | 89 | 99.8% of 2,000 |
| 4 | 30%, 60% | 80 | 61.5% of 2,000 |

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

An area is compared with itself a fortnight earlier. A table is compared with the rest of its area over the same time.

The worlds: two areas of six tables, none, one or two of them broken by 30 to 50 points in equal shares, areas that move as a
whole in most worlds, 10 to 120 answers a table, 15% to 60% with a reaction.

| What was measured | Limit | Measured |
| --- | --- | --- |
| Reported table falls that are not real | 10% | 38 of 1,419 = 2.7% (1.9% to 3.7%), in 10,000 worlds |
| Reported area falls that are not real | 10% | 8 of 3,503 = 0.2% (0.1% to 0.5%) |
| No table broken, and one is named | 5% | 18 of 3,334 = 0.5% (0.3% to 0.9%) |
| A whole area falls, and a table is blamed | 5% | 12 of 3,000 = 0.4% (0.2% to 0.7%) |

**The first line depends on how often tables really break.** In a workspace of twelve tables where nothing ever breaks, every
alert is false: computed daily, that is about 2 a year (197 in 100 simulated years). To keep false alerts under 10% of all
alerts there, about 18 real falls a year have to be found.

Power, for one table that fails 40 points more often:

| Reactions to its answers in a fortnight | Found within three weeks, computed daily |
| --- | --- |
| 10 | 7.8% of 1,000 |
| 21 | 32.9% of 1,000 |
| 70 | 96.2% of 1,000 |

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
- **Answers that hang together.** The simulations treat reactions as independent. Ten complaints from one person in one hour count as ten.
- **Slow harm.** A fix is judged at the end of its watch, not day by day.
- **Second looks nobody takes.** The estimate uses the ones people decided. If they skip the hard cases, it is too low.
- **How a real Genie answers twice.** The proof assumes that runs of one question are independent of each other.
