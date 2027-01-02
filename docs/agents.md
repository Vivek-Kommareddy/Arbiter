# The agents, FRIDAY and the agent board

This page explains who does what in an investigation, and why its result can be relied on. It is
written for someone who has not read the code. Every figure on it comes from the simulator and invented data.

## Who does what

FRIDAY leads thirteen investigators. Each has one question, a charter
(`config/charters.yaml`) that lists the only findings it may post, a cap on what
it may spend on one case, and an identity it runs as.

| Agent | Its one question | Calls a model? | Reruns Genie One? |
|---|---|---|---|
| **FRIDAY** | Supervisor. Plans, dispatches, challenges, guards. Posts no findings. | Yes, for the reviewer's brief | No |
| Context Keeper | What had the person asked for by this turn? | No | No |
| Access Steward | Could a policy have limited what the person saw? | No | No |
| Reader | What did the person expect? | No | No |
| Forensic | What did the SQL actually do? | No, code only | No |
| Verifier | Is the answer right? | No | No (uses the Genie Code task, and its own query on the certified source) |
| Lineage | Were the tables behind the answer sound? | No | No (asks the certified source for the figure again) |
| Reconciler | Does the figure agree with its own parts and definitions? | No | No |
| Diagnoser | What caused it? | No | Yes |
| Repairer | Which single change to the query gives the right figure? | No | No |
| Sceptic | Is a cause named that is not there? | No | Yes |
| Analyst | What has everyone else missed? | Yes | No (uses the Genie Code task) |
| Hunter | How far does it reach? Asked after the verdict. | No | Yes |
| Tracer | Who relied on it? | No | No |

Four more work around the cases and post no evidence about a cause:

| Agent | What it does |
|---|---|
| Steward | Writes the drafts: one correction for each cause, and one text for the person. Notes which other fixes or definitions a draft contradicts and how many questions it would touch. |
| Sentinel | Watches tables, pages and instructions, and checks the benchmark questions a change touches. |
| Librarian | Merges settled cases into patterns and retires the ones that no longer hold. |
| Auditor | Draws verdicts nobody read for a second look and plants cases with a known answer. |

## What each one can say, and what it cannot

| Agent | What it posts | What it never says |
|---|---|---|
| Context Keeper | The full request, built from the earlier turns of the same person. A filter Genie One dropped, or kept after the person changed it. A question that fits more than one reading. | What the person meant when the turns do not say. A change of subject starts afresh. |
| Access Steward | That a row filter, a column mask or a dynamic view exists on a cited table. | That this person was filtered. Only a hash of the person is stored, so nobody can look that up. |
| Reader | What the person said they expected: higher, lower, another figure. | That a wish for another period, source or format means the figure was wrong. |
| Forensic | Each part of the SQL against the certified route: the same, different, or cannot be told. | That a statement it could not read in full is fine. |
| Verifier | The answer matches the certified figure, does not, or could not be checked. | That an answer is right because no check was possible. |
| Lineage | What was wrong with a table at the time of the answer, and whether that changed the figure when that can be shown. A table that was still on time then and turned out late within two hours, with nothing loaded in between, is reported as such. Where a load or a change moved the figure and it stayed there, it gives the figure before and after. | That the new figure is the wrong one. A correction made on purpose looks the same as a bad load, so a person decides. That a table which stopped loading for two weeks or less missed something, unless a table that feeds it went on or an admin keeps the closed days of the business (`freshness.closed_days`). That a stale table explains a wrong figure, only because it was stale. |
| Reconciler | Whether the answer and the certified figure agree with their own parts, and what each certified definition gives. | Which of two certified definitions is the right one. People rule on that. |
| Diagnoser | A cause shown by experiment, and which experiment. | A cause it only suspects, as if it were shown. |
| Repairer | One change that gives the certified figure, and how the difference splits over the parts. | A cause when two changes fit equally well. What it cannot recompute it reports as unexplained. |
| Sceptic | Whether the leading explanation held against a test meant to break it, and every other named cause that the statement itself clears. | That an explanation is right. Its result can send a case to a person and is never evidence for a cause. |
| Analyst | A hypothesis a model proposed and the platform tested. | A cause a person need not look at. Without a checker it can show that a question should have been asked back. That a metric has no page is then only a coincidence, and a person looks. |
| Hunter | How many related questions fail the same way, and which kinds. | Anything about questions it did not ask. |
| Tracer | Follow-ups, shares, schedules and notices that rest on the answer, and how teams rated it. | Who a person is. Small teams are not named. |

### What each agent is worth

Taking one agent out and working the same 620 invented cases again shows what the outcome rests on: 20 cases of each of 31
kinds of fault, reruns off, rules as shipped, measured on 1 January 2027 before the last changes to the agents. An outcome is the
verdict, its cause, and whether a person is asked. With all agents 448 of the 620 verdicts were right before anybody
looked, 384 went to a person, and no wrong one closed unread.

| Taken out | Outcomes changed | Right, of 620 (448 with all) | To a person (384 with all) | Wrong and unread (0 with all) |
|---|---|---|---|---|
| Verifier | 373 | 189 | 601 | 0 |
| Diagnoser | 205 | 346 | 535 | 0 |
| Lineage | 146 | 346 | 449 | **14** |
| Forensic | 57 | 432 | 417 | **1** |
| Reader | 35 | 448 | 384 | 0 |
| Reconciler | 12 | 448 | 372 | 0 |
| Repairer | 8 | 448 | 390 | 0 |
| Context Keeper | 3 | 448 | 387 | 0 |
| Analyst | 3 | 447 | 384 | 0 |
| Access Steward, Tracer, Hunter, Sceptic | 0 | 448 | 384 | 0 |

On 2 January 2027, after those changes, new cases from seeds nobody had used gave: 3,000 with the rules as shipped, 71.5% right before anybody
looked and 62.9% sent to a person; 3,000 with the proposed rules, 92.8% right and 44.9% to a person; 1,023 as shipped with reruns on, 71.3% right and
62.0% to a person. No wrong verdict closed unread in any of them. With none seen in 3,000, the true rate could still be up to about 1 in 1,000.

Read it as it stands. Four agents carry the verdicts. Two keep wrong ones from closing unread: Lineage and Forensic.
**Four changed no outcome here:**

- The **Hunter** and the **Tracer** say how far a failure reaches and who relied on it. That goes into the fix, the recalls and the
  order of work, not into the verdict.
  The Hunter now runs after the verdict, so it cannot change one (see "After the verdict").
- The **Access Steward** and the **Tracer** have changed no outcome in any measurement, also not in 60 more cases from the six kinds of fault that
  turn on ratings and access, under the rules as shipped and under the proposed ones. The rules do read whether ratings split along team lines. So far
  something else settled the same case, or a person had it anyway. In 600 cases the Access Steward changed the written reasons of 14 and the Tracer the contributing causes of 6. What they add is for
  the reader: the Access Steward says that a cited table has a row filter, a mask or a dynamic view, and a reply then leaves the certified
  figure out. The Tracer lists who else built on the answer, which sets the order of work and who gets a notice, and says whether ratings
  split along team lines. Both are free. The generator of faults cannot put a row filter and a fault
  in one case, so what the Access Steward protects against is not measured.
- The **Sceptic** has never broken an explanation while every other agent works as it should: none in about 9,000 cases. It is there for
  the day one does not. With a Diagnoser that was made to name the wrong cause every time, 22 of 180 cases closed wrong
  and unread without the Sceptic, 9 with the Sceptic as it was, and 2 since it tests every cause that is named and not only the leading one.
  It wrongly stopped none that was right. With the Verifier, the Forensic or the Lineage agent lying, other checks caught every case
  and the Sceptic added nothing. Reruns were off, rules approved, seed 5104. It costs 0.007 units a case.

Without the Reconciler fewer cases go to a person. Those are cases in which the checker and a certified definition disagree: it finds
that, and a person settles it. The Analyst adds little here: hosted models were off, as
shipped, so it had only its built-in tests.

In use, the FRIDAY page shows the same from the other side: in how many verdicts a finding of each agent was used, and how
often its step put the cause in front that the case ended with.

An agent that had nothing to check on a case records `skipped` with the reason, and the board says what it looked at.
One that could not reach something records `could_not_check`. Neither counts as
evidence, and the case page shows both as gaps.

## What the Steward may write

Every sentence a person reads comes from a closed list (`core/truth.py`). Each
sentence is tied to a fact in the store, and it is chosen only when that fact is
there. Before a text leaves, it is read again against the store: a sentence that
is not on the list, or that has stopped being true, holds it back.

- A reply waits until every correction it speaks of has been sent, and is then
  written again from what was really sent. When the case is opened again for
  somebody else's question, a reply that has not left yet is withdrawn.
- A recall notice goes to somebody who asked at another time than the case did.
  So it never repeats how late a table was for the case, and says what went wrong
  "with a question like yours".
- "The owner of the data has been told" is said once an incident has gone out for
  every table that was found wrong. Each table gets an incident of its own.
- A definition page names a table as the wrong one only where the evidence names
  it. What the answer only cites is said to be cited. A certified table is never
  named as the wrong one. When the evidence shows that the answer came from the
  certified table already, the page says so and carries no change.
- The certified figure is in a reply, a page or a recall only when it was established
  that everybody may see the tables, when no two checks of it gave different
  figures, and when no table it is worked out from was found wrong. Otherwise the
  text says that it is left out, and why. Such a figure is not taught to the
  benchmark either, whatever a person approves afterwards.
- Every correction carries its change as typed fields as well, for example
  `{"part": "source", "to": "main.finance.revenue_certified", "metric": "net_revenue"}`.
  Where the right value is not known there are no such fields, and the draft
  says so. A guess is never written down as a change.

## Four promises

1. **Models investigate, rules decide.** A hosted model may propose a
   hypothesis and write a brief. The verdict comes from `rules/rules.yaml`, or
   from a person. A cause first proposed by a model is posted below the review
   threshold, so a person always sees it.
2. **Databricks-hosted models only.** `core/llm.py` is the only door to a
   model. It accepts a serving endpoint name from the configuration and refuses
   anything that looks like a URL.
3. **Typed messages.** Agents exchange structured messages (numbers, booleans,
   identifiers). The board you read is rendered from them. Model-written text
   is stored apart, in the restricted tier, for reviewers. No agent reads it.
4. **Learn freely, change rules with approval.** Memory updates by itself.
   Thresholds and rules change only when an admin approves a proposal.

## How FRIDAY runs one case

1. **Prior.** FRIDAY holds a belief over eighteen candidate causes: thirteen
   ways the AI can be wrong, wrong data, a wrong belief, an organizational
   disagreement, nobody at fault, and a cause on none of these lists. Five of
   the thirteen are proposals: a verdict that names one goes to a person until
   an admin approves it. The belief starts from a design-time prior
   blended with what confirmed cases in the same domain turned out to be.
2. **Plan.** Each agent is an experiment. FRIDAY computes the expected
   information gain of each one (how much uncertainty it should remove) and
   orders them by gain per unit of cost. If a playbook says which experiment
   settled earlier cases of this kind, that one goes first.
3. **Dispatch, check, update.** One agent runs. FRIDAY checks its findings
   against its charter, then updates the belief with Bayes' rule from a
   likelihood table (`core/reasoning.py`). The table is blended with outcome
   counts from confirmed cases, so it drifts toward how this workspace fails.
4. **Deep dive, only when needed.** If the cause is still open, the Analyst
   runs: a hosted model proposes up to four hypotheses, each with one probe
   from a closed list, and the platform runs the probes read-only. If the
   cause is settled, FRIDAY skips the Analyst and says so on the board.
5. **Challenge.** FRIDAY takes the two strongest alternatives and asks what on
   the board rules each one out. An alternative with real weight that nothing
   rules out sends the case to a person.
6. **Compare with the rules.** The rules decide. If FRIDAY's belief strongly
   favours a different cause, or the evidence matches a verdict that was
   overturned before, the case goes to a person.

### After the verdict

Once the fault is settled, by the rules or by a person, and the cause lies in how Genie One answered, FRIDAY sends the **Hunter**. It asks
the related questions again and maps which of them fail too. The fix is proved and watched on those questions, the recall looks for
past answers to them, and the priority of the case follows the number that fail. It has a budget of its own
(`budget.reach_cost_cap`, 2 units a case) and runs only while reruns are on. For a question that failed outright there is no wrong
figure that could spread, so only the question itself is asked again. The map is no evidence about the cause: it used to
move the confidence of a verdict, and no longer does. A case that waits for a person has no map until the person has confirmed it.

Before, the Hunter ran during the investigation of every wrong answer and made three quarters of the cost of a case.
On the same 992 invented cases, with reruns on, a case cost 2.13 units before and 0.96 after, of which the Hunter is 0.40. Had a person
confirmed every cause that waited for one, it would be about 1.2. Not one verdict, cause or request for a person changed.

### When a person has to look

An agent is skipped only if nothing it could find would change the verdict, the causes, or whether a person is asked.
Beyond the rules and the confidence they ask for, these send a case to a person (`agents/friday/holds.py`):

- **The cause was reached by elimination.** That includes a missing page, and two definitions with no sign of which one was meant.
- **The checked figure is in doubt.** The checker and a certified route differ, or the figure was read from a table shown to be unsound.
- **A label stood for the period.** The question named a period by a label on a table that is not the certified one, and no rerun without that table came right.
- **A part of the statement could not be read,** or more than one fault is likely and only some are named.
- **Both a wrong metric and a wrong way of adding up are named.** One slip looks like both, and the second label was often false.
- **The explanation did not hold,** or FRIDAY's belief favours another one.

SQL forensics deserves a note. `core/sqlshape.py` reads the SQL a Genie agent ran
without running it, and `core/sqldiff.py` compares it with the certified route
part by part: source, measure, aggregate, period, conditions, joins, grouping
and rows. Each part is the same, different, or cannot be told, and every
difference is reported. A statement that is not fully read never clears
anything. This works with reruns switched off, which is how Arbiter ships.

The case page (`core/dossier.py`) shows what came of it: every cause with its
fix, every part of the SQL including the ones that could not be read, how the
difference splits, what happens next and who has to act. It also shows the
shortest change to the evidence that would give another verdict. That is found
by running the same fixed rules again (`core/replay.py`), and says what the
verdict rests on, not what is likely.

## What the agents say to each other

Agents do not read each other's reasoning. They see the findings on the board, and FRIDAY puts a question to one of them
where two findings do not fit (`agents/friday/crossexam.py`): the SQL follows the certified route and the answer is still
wrong; an answer was judged wrong and comes out right when it is asked again. The one that is asked answers from the board: it stands by
what it found and says what bears it out, it gives way, or the question stays open. An open question is shown as a gap on
the case page and can send the case to a person.

The board (`app/backend/exchange.py`) shows each of these as one exchange: who asked, what, who answered, and how it ended.
Beside it stand the steps at which the belief changed its leading cause, with the finding that moved it. Messages are written
when an investigation ends. While one runs, the board shows which agents have worked so far and what they found.

## Guardrails

Checked on every agent run. Each event is logged and shown on the FRIDAY page.

| What FRIDAY catches | What it does |
|---|---|
| A finding type outside the agent's charter | Removes it; one strike |
| Evidence that points at nothing | Removes it; one strike |
| Spending over the charter's cap on one case | One strike |
| Confidence above what the agent's record has earned | Caps the confidence |
| Two agents contradicting each other | Holds the case for a person |
| Model output with instruction-like text, or the wrong shape | Discards it; one strike |
| An agent that crashes | Discards the run; one strike; holds the case |

Three strikes suspend an agent. FRIDAY stops dispatching it and sends every
case that needed it to a person. Only an admin can reinstate it, with a
written reason.

FRIDAY has a charter too: it may post no findings and issue no verdicts
(`agents/friday/test_agent.py` checks this).

## What is learned, and from what

Learning happens only from a verdict a person confirmed or a fix that held up
in use. Memory holds counts and evidence patterns, never a question, an
answer or a person.

| Learned by itself | Used for |
|---|---|
| Priors per domain | FRIDAY's starting belief |
| Outcome counts per cause | The likelihood table |
| Calibration per agent | Capping over-confident findings |
| Playbooks | Which experiment to run first |
| Lessons from overturned verdicts | Sending look-alike cases to a person |

What was learned may send a case to a person. It never keeps one from a person: FRIDAY also holds the belief it would have
without it, and a case waits where either of the two disagrees with the rules. One confirmation is one click, and no admin approved
what follows from it. For the same reason an earlier case with the same verdict adds confidence only to a verdict that was
already sure enough to go without a review.

The learning page lists what was learned case by case: what a person decided, what that taught, and how often it has
counted since. It names a case only to somebody who may see it.

| Proposed, replayed on past cases, decided by an admin |
|---|
| Raising the confidence below which verdicts are reviewed |
| Putting one rule's verdicts under standing review |
| Deciding with another set of rules, or going back to the one before |
| A ruling on which definition of a metric stands, or on which one answers one exact question |

A ruling settles a dispute about definitions and nothing else. The case is investigated like any other. Only when its own evidence
comes out as such a dispute, with no other cause beside it, does the verdict rest on the ruling. A late table or a wrong
filter under the same question is found as before. A ruling can have an end, an admin can end it, and no case that closes changes it.

## The model judge

The code judge compares numbers and stays the judge wherever an answer holds
one clear number. For answers it cannot read, a hosted model is asked one
closed question: does this answer state this value? It is used only when the
`model_judge` switch is on **and** it has agreed with the code judge on at
least 90% of at least 10 answers (the nightly learning job measures this).
