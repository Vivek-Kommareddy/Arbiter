# Arbiter

Genie One answers questions about a company's data, and people give its answers a thumb up or down. A thumb down says
that somebody was unhappy. It does not say whether the answer was wrong, why, or who should do something about it.

Arbiter finds out. It reads the complaints, and the wrong answers nobody complained about, from the trace tables of a
Databricks workspace. Each becomes a case. Agents collect evidence, fixed rules reach one of five verdicts, and Arbiter
drafts a fix. A person decides whether the fix is sent.

| Verdict | In plain words | What is drafted |
|---|---|---|
| The answer was wrong | The data was sound and Genie One used it wrongly | A correction to the definition, the instruction or the agent, and a reply |
| The data was wrong | The query was right, the table was not | An incident for the owner of the table |
| The answer was right | The person expected another figure | An explanation |
| The definition is contested | Two teams mean different things by the same word | A brief for the people who rule on definitions |
| Not settled | The evidence does not decide it | At most one question back to the person; a reviewer reads the case |

> **Status.** Everything here was built and tested on **invented data** in a simulated workspace. **Nothing has been run in
> a real Databricks workspace.** The parts that talk to the platform are written but unproven.
> [docs/untested.md](docs/untested.md) lists each one with the smallest test that settles it. Read it before deploying.

## Try it on your machine

You need Python (tested on 3.13) and Node. No workspace, no account, invented data only.

```bash
pip install -r requirements-dev.txt
(cd app/frontend && npm install && npm run build)
ARBITER_MODE=sim python -m uvicorn app.backend.main:app --port 8000
```

Open http://localhost:8000. The first start takes a few minutes: it plays 60 days of an invented company through the same
code a workspace would run. You get about 160 problems, with fixes that were approved, sent, watched and taken back, an
outage, and problems that came back. In this demo an invented admin has switched reruns and sending on.
`ARBITER_DEMO_DAYS=0` gives a small set instead, with every switch as shipped.

Where to look first:

1. **Overview**, then the first case in the list. "What happens next" says who has to act.
2. In the case, **Evidence** shows the answer beside the certified figure, and the SQL compared part by part.
   **Investigation** shows what the agents asked each other and which finding changed the leading explanation.
3. **Approval desk**: a draft, what it rests on, and the decision. An incident, a reply or a notice has nothing to prove.
   A change of the ontology has test runs: choose "Passed" in the filter for the proof to see one.
4. **View as** in the top bar shows the app as an admin, an approver, a reviewer, a governance member, or a person who
   gave feedback. Ctrl+K searches.

## How it decides

- **Agents investigate, rules decide.** FRIDAY, the supervisor, sends out thirteen investigators, each with one question.
  They may post only typed findings (numbers, flags, names), never free text. The verdict comes from
  `rules/rules.yaml` or from a person, never from a model. [docs/agents.md](docs/agents.md)
- **It compares like with like.** An answer is checked only against a figure for the same metric, period and segment.
  When answer and check differ, a second query on the certified source decides, or a person does.
- **Doubt goes to a person.** So does a cause reached only by elimination, every "the person was mistaken", and any case
  in which two checks of the figure differ.
- **A fix is tried before anybody approves it** (once reruns are on): the failing questions are asked again with and
  without it, and so are benchmark questions that must not get worse. [docs/statistics.md](docs/statistics.md)
- **What people are told is checked.** Every sentence sent to a person comes from a closed list, each tied to a fact in the
  store and read again before it leaves.

## What ships switched off

Reruns, sending anything, auto mode and hosted models are all off until an admin switches them on. Source tables are only
read. Only models served by Databricks can be used, by the name of the endpoint.

By default a named approver reads every draft and decides with a written reason. An admin may let a fix type pass without a
person (**auto mode**). Even then it passes only when the policy allows it, the proof passed, the confidence is high enough,
an undo exists and was rehearsed, and no earlier fix for the case failed. One overturned verdict or one regression
returns that type to a person.

## How good is it?

On the simulator, with invented faults, reruns off and the rules as shipped. No figure says what a real workspace will show.

| | Result |
|---|---|
| Wrong verdicts closed without a person | 0 in 18,000 distinct cases (600 in each of 30 kinds of fault); again 0 in 3,100 on the merged code |
| Cases that go to a person | 62% of the 3,100, where most cases hold a fault that is hard on purpose |
| The same for one plain fault with every piece of evidence there (the clean control) | 4%, and every verdict right |
| Breaks planted in the code by chance that the tests notice | 90% (180 of 200). The goal was 95% and is **not met** ([docs/test-honesty.md](docs/test-honesty.md)) |

Zero in 600 still allows a true rate of about 0.5% for one kind of fault. And the same people wrote the faults and the agents.

## Where things are

| Folder | What it holds |
|---|---|
| `config/` | `arbiter.yaml`, the one configuration file; what each agent may do (`charters.yaml`); a compliance checklist per cloud |
| `intake/` | Reads the trace, annotation and audit tables; removes personal data; opens cases |
| `board/` | Table definitions, typed findings, the states of a case, grants |
| `agents/` | FRIDAY, thirteen investigators, and four agents that work around the cases |
| `rules/` | The verdict rules, the engine that applies them, and how past rulings count |
| `core/` | Everything shared: the store, the queue, approvals and sending, proof, privacy, the SQL reader (`sqlshape.py`, `sqldiff.py`), learning, and what people are told (`truth.py`) |
| `app/` | The Databricks App: a FastAPI back end and a React front end |
| `jobs/` | One entry point for every scheduled job |
| `migrations/`, `dashboards/` | Numbered changes of the tables; the AI/BI dashboard |
| `fixtures/` | The invented company and the generator of faults. Never deployed |
| `tests/` | The tests, by subject |

| Read this | When |
|---|---|
| [docs/setup.md](docs/setup.md) | You install it: checklist, `databricks bundle deploy -t azure_dev`, the setup job, the source tables, then the schedules |
| [docs/untested.md](docs/untested.md) | You have a workspace and want to know whether it works there |
| [docs/runbook.md](docs/runbook.md) | You run it |
| [docs/security.md](docs/security.md) | You have to approve it |
| [docs/scale.md](docs/scale.md) | You want to know how much it can take |
| [docs/handback.md](docs/handback.md) | You own it and want the state of the work in a few pages |

## Testing a change

```bash
ARBITER_MODE=sim python -m pytest -q tests/product    # one subject
python -m jobs.suite gate                             # before a merge: the tests your change touches, about 4 minutes
python -m jobs.suite night                            # everything: 10 to 12 minutes on four free cores
```

`gate` measures against `main`; name another branch with `--since`.
