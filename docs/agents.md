# The agents, FRIDAY and the agent board

This page explains how an investigation runs since FRIDAY was added. It is
written for someone who has not read the code.

## Who does what

| Agent | Its one question | Calls a model? | Reruns Genie One? |
|---|---|---|---|
| **FRIDAY** | Supervisor. Plans, dispatches, challenges, guards. Posts no findings. | Yes, for the reviewer's brief | No |
| Reader | What did the person expect? | Optional | No |
| Forensic | What did the SQL actually do? | No, code only | No |
| Verifier | Is the answer right? | No | No (uses the Genie Code task) |
| Lineage | Were the tables behind the answer sound? | No | No |
| Reconciler | Does the figure agree with its own parts and definitions? | No | No |
| Diagnoser | What caused it? | No | Yes |
| Analyst | What has everyone else missed? | Yes | No (uses the Genie Code task) |
| Hunter | How far does it reach? | No | Yes |
| Tracer | Who relied on it? | No | No |
| Steward, Sentinel, Librarian, Auditor | Draft fixes, watch sources, keep patterns, audit | as before | as before |

Lineage and the Reconciler took over the Diagnoser's checks of table health and
of double definitions. Four more agents hold a seat and a charter and are **not
built yet**: the Context Keeper, the Access Steward, the Repairer and the
Sceptic. On each case they record `skipped: not_built`. They post no message,
cost nothing and move no belief, and the FRIDAY page marks them. Charters for
all of them are in `config/charters.yaml`.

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

SQL forensics deserves a note. `core/sqlscan.py` reads the shape of the SQL a
Genie agent ran (tables, measures, filters, time window, joins) without
running it. Comparing that shape with the certified route names a wrong
source, wrong measure or wrong time window at no cost. This works with reruns
switched off, which is how Arbiter ships.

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

| Proposed, replayed on past cases, decided by an admin |
|---|
| Raising the confidence below which verdicts are reviewed |
| Putting one rule's verdicts under standing review |

## The model judge

The code judge compares numbers and stays the judge wherever an answer holds
one clear number. For answers it cannot read, a hosted model is asked one
closed question: does this answer state this value? It is used only when the
`model_judge` switch is on **and** it has agreed with the code judge on at
least 90% of at least 10 answers (the nightly learning job measures this).
