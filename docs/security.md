# Security and privacy: what holds, and what does not

Written after an adversarial review of the code. Each line is either enforced
by code with a test, or listed as a limit. Nothing here has been tested by an
outside party or in a real workspace.

## Enforced, with a test

| Guarantee | Where | Test |
|---|---|---|
| Every route that shows or changes anything about cases needs a role. A signed-in person with no role sees `/api/me`, their own feedback and a known-issue lookup. | `app/backend/main.py` | `test_app_api.py` |
| The role picker header works only on the simulator. In a workspace a person is who their token says, never who a header says. | `app/backend/auth.py` | `control/test_http.py` |
| A new route without a line in a hand-written table of who may use it fails the tests. | `tests/control/test_authorisation.py` | the same |
| A yes is `true` and nothing else, in a request, in a stored setting and in the compliance file. An unknown field is refused. | `app/backend/guard.py`, `core/config.py` | `control/test_wrong_values.py` |
| A change is started by the app's own pages, as JSON, in at most 64 KB. Every answer carries a content policy and may not be framed. | `app/backend/guard.py` | `control/test_http.py` |
| A refusal is logged, in summary: the 1st, 10th, 100th of an hour. One alert is raised when a person opens the raw questions of more than 40 cases in a day. | `core/log.py`, `main.py` | `control/test_findings.py` |
| What staff type is redacted and kept in one restricted table. The log and the export hold its id. Another note's id is not accepted as a reason. | `core/privacy.py` | `control/test_canaries.py`, `control/test_second_attack.py` |
| Nothing leaves under a verdict that was corrected, after its fix was rolled back, or without an approval in the log. | `core/approvals.py` | `control/test_second_attack.py` |
| Raw questions, answers and SQL are returned only to a reviewer, read with the reviewer's own token, and the view is logged after it succeeds. | `main.py` `case` | `test_app_api.py` |
| A source table location is a plain or back-quoted name. Comments, spaces and extra parts are refused. The same check guards asset names taken from trace data. | `core/store.py` `check_location` | `test_hardening.py`, `test_guardrails.py` |
| Board SQL is built from schema column names and bound parameters only. | `core/store.py` | `test_guardrails.py` |
| The activity log and the guardrail log cannot be updated or deleted through the store. | `core/store.py` | `test_guardrails.py` |
| A verdict is issued only by a rule or a person. Model text is schema-checked and screened, and never becomes evidence. | `core/llm.py`, `rules/engine.py` | `test_friday.py` |
| Keys built from questions are built from the redacted text. | `core/fixes.py`, `agents/base.py` | `test_hardening.py` |
| A belief cell is shown only when five different people are in it, and never links to a case. A team smaller than five is not named. | `app/backend/views.py`, `core/privacy.py` | `test_hardening.py` |
| An error kept in the board is the kind of error only, never its text. | `core/queue.py` | `test_scale.py` |

## Who may do what, and with whom

With these rules on, which is the default, no one person can switch sending on,
approve a fix and see it leave. They are in `core/duties.py`, and every route asks
there.

| Nobody may | after they |
|---|---|
| review a case, rule on its definition, or decide on its fix | raised one of its complaints |
| decide on the fix of a case | changed that case's verdict |
| take the second look at a case | reviewed it, or decided on one of its fixes |
| approve a change | asked for it |

A reviewer who *confirmed* a verdict may still decide on the fix: only a
changed verdict bars them. To forbid that too, give the two roles to different
people.

These changes wait for a second admin, for seven days at most: turning outbound
or auto mode on; choosing auto for a fix type, unlocking one, or lowering its
threshold; clearing a compliance check; releasing the stop switch; approving a
rule change that sends fewer verdicts to a person; erasing a person's records. A
request is void once what it would change has changed. **Turning something off
never waits**, and anyone on staff may press the stop switch.

`duties.two_person: false` in the configuration file lets one person do both
parts, for a team of one. The app cannot change it. Each time it matters it is
logged as `duties.one_person` and shown as an open incident.

## Decisions and sending

- A decision, a review, an approval of a change and a decision on a proposal are
  each one conditional write. Of two people who decide at once one succeeds, and
  the other is told who did.
- The log hears of a decision before it is taken (`fix.deciding`) and again
  afterwards, with a fingerprint of the row in `approvals`. If that first write
  fails, nothing is decided. A fix whose approval is not in the log is not sent: a
  row in `approvals` alone is something anybody who can write the tables can make.
- An approval is for one text under one verdict. When a review corrects the verdict,
  or the fix a reply announces is rolled back, what was approved and not yet sent is
  withdrawn (`fix.withdrawn`). A notice that takes an answer back stays while the
  answer is still held to be wrong; if its cause was corrected it goes back to the
  desk to be read again. What `core/truth.py` calls untrue does not leave either.
- The approver's browser sends the digest of the text it showed. Another text is
  not approved. The digest is checked again before the fix is claimed for sending
  and once more after. A text that changed goes back to the desk with an alert,
  and auto mode never passes it a second time.
- A send that may have arrived is not started again by the worker: after a timeout, a
  dropped connection, or any error status of the target, 409 and 503 included, the
  fix waits as `check_at_target` until a person has looked. Only an address that is
  not set or that nobody listens on is tried again. **This does not hold inside one
  send yet:** the HTTP call of the Databricks connector (`core/databricks_platform.py`
  `_send`) tries a second time by itself after a timeout, so one hand-off can reach
  the target twice until that is changed.
- A verdict that is corrected in the moment between the last check and the send
  itself does not stop that send.
- Tested by running every order in which two approvers and a worker, or an
  approver, a worker and somebody who edits a field, can reach the database
  (`tests/control/test_interleavings.py`). That is on the local store. How a
  Delta table settles two writes at once is untested (U51).

## The sealed log

`seal` in `core/seal.py` covers the activity log, 200 rows at a time, with a chain
of digests signed with a key meant for the seal identity only
(`ARBITER_SEAL_KEY`). `verify_audit` recomputes everything, and names the rows that
were changed, removed, added or moved. It also holds the approvals table against
the log, both ways: a decision that is in one and not in the other, a word changed in
either, and anything sent that nobody approved. The bundle has a job for each, under
the seal identity (`arbiter_seal` hourly, `arbiter_verify_audit` daily). **They ship
paused, like every schedule: until they are switched on, nothing is sealed.**

Set `ARBITER_SEAL_HEADS` to a folder that only the seal identity can write, such as a
volume. Each run leaves the newest head there. When one of them is no longer in the
chain, seals were removed: `verify_audit` says so and `seal` refuses to go on. After a
restore from a backup that is older than the newest head, the same happens. Look into
it, then move the files of the lost heads away by hand.

The result of every check is kept in `audit_checks`. It is what the Operations page reads: without it a log nobody has
checked would look like one that passed. Only the seal identity's job writes there, but it is not the only one that could: the app and
the jobs may add rows to every table of that schema (`board/grants.py`). So each row is signed like a seal. A row that somebody else wrote
or changed is named by the next check as a difference of its own (`check_changed`). A row that somebody removed is not missed, but what it
had found is found again by the next check, because that one reads the whole log again.

When a check found a difference, the page says so until an admin writes down how it came about. That sentence is an entry in the
log itself (`audit.settled`). It counts for the differences that admin had on the screen, as those lines stood then: what was found, where,
and a digest of what the line holds. The same line changed once more, another line, or a line put back raises the alert again. A
check that could not read the log to its end cannot be explained at all. The job that checks stays red until the sentence is there.

What it does not show:

- A change made before the row was sealed. A row is sealed about an hour after it
  is written. Rows older than the first seal are sealed as they stood then.
- **Without that folder:** that the newest seals, or all of them, were removed by
  somebody who may write the table `seals`. What is left is a whole, shorter chain,
  and a row changed before the next run would be sealed as it is now. The result
  says `head_kept_outside: false`. An earlier head from a job's output can be given
  as `expect_head`.
- A decision that somebody writes into the log and into `approvals` together, before
  the row is sealed. It carries the name they chose. Reading the log finds it, no
  digest does.
- **Which person was behind an explanation, to somebody who controls the app itself.** The app signs each explanation with a key of its own
  (`ARBITER_EXPLAIN_KEY`), after it has checked that an admin is asking. Who said it, when, in which words and about which check is in the
  signature. The intake and erasure identities may write `activity_log` and do not hold that key. An entry they write by hand explains nothing:
  the next check names it as a difference of its own (`explanation_not_from_the_app`). Whoever runs code as the app, or may read the
  scope the key is in, can still sign as anybody. That cannot be closed with a table and a key: the app is the only one that sees who signed in.
  An explanation no admin remembers writing is therefore still an incident. Where the key is not set, nobody can explain anything, and the
  result of the check says so.
- Anything, to somebody who holds the key and can write the tables. Keep the two
  apart.

## Who was mistaken

"You were mistaken" is something Arbiter may conclude about a person, so what can
be found out about it is limited in one place (`core/privacy.py`, `Gate`). Every
JSON answer and the audit export pass there, for every route.

- Beside a case, nobody but the reviewer working it sees the team, the channel,
  the conversation or the hour a question came from.
- When fewer than five people had asked about a subject at the time a case was
  opened, its verdict is withheld, **whatever it is**: hiding only one kind would
  tell which kind it was. So is everything that follows from a verdict. Its drafts are
  not on the desk, its notices not in the register, and what became of it is not in the
  audit trail, the export, any total or any search: that a case has one draft and not two
  tells as much as the word does. The case itself is listed as `settled`.
- Beside such a case only the fields on one list are shown (`SHOWN`). A field that is
  added later is withheld until somebody puts it there.
- It stays withheld when the question is gone, by retention or by an erasure. And it
  does not become withheld by that: `staff_notes` keeps, for each subject, the hashes of the
  first twenty people who asked and when (twice the smallest
  group, where that is set above ten). This has no end date. An erasure removes the person from it.
- The counts on the beliefs screen are rounded down to a multiple of five.

Tested by building each invented organisation twice, the same in all but who
asked or what the verdict was, and comparing every answer
(`tests/control/test_privacy_attacks.py`). What this leaves open:

- **An approver or admin with a fix to decide on reads its verdict, in a group of
  any size.** Nobody can approve a text they may not read. They do not see who
  asked.
- **Question text is shown after redaction.** Somebody who recognises a colleague's
  way of asking knows who asked.
- **The audit screen and its export do not list everything.** They say so
  (`some_withheld`), and the table holds the rest. An auditor who has to follow a
  small group's case reads the table itself, or is given the role of reviewer.
- **It is the app that withholds.** Whoever may read the analytics schema in the
  workspace reads every verdict there. Grant it accordingly.
- An approver who has decided on a small group's fix does not find it on the desk any
  more. Rolling it back needs its id, or a reviewer.
- That a case went to a reviewer is shown. It says that the rules were not sure.
- The demand figures say whether at least five people asked about an area in the last
  thirty days. To somebody who knows exactly when each colleague asked, one more
  person crossing that line is news.
- Figures about agents (calibration, uncertainty) and the scores of the nightly
  evaluation are over all cases. They move a little with each one. The evaluation
  page shows a viewer only figures worked out without the cases withheld from them. An
  evaluation from before that was kept shows none. So do the figures under a proposal:
  whoever may not see every case reads them worked out without those cases. The comparison above runs the nightly
  evaluation in both of the two organisations. The calibration of the agents is still
  over all cases, and is the one thing left open here.
- A cell of the beliefs screen appears when a fifth mistaken person joins it. Whoever
  knows about the other four learns about the fifth. Measured on 200 invented organisations made to
  be crowded: exchanging one asker for another changed this screen in 27, and no other
  screen in any.
- Everybody of a group of exactly five may turn out to have been mistaken, and
  then the group's size protects nobody.

## Erasing one person

An admin asks for it, a second admin approves it, and `core/erasure.py` removes
the person's questions, answers and everything written about them, by hash. A
legal hold stops it, for one person or for everyone; governance or an admin places
a hold, and only governance lifts one. In a workspace the app may not remove raw
questions, so `run` in `core/erasure.py` does it, as the daily job `arbiter_erasure`
under an identity of its own. **It ships paused: until it is switched on, or started
by hand, an approved erasure waits.**

Nobody can see from a hash that an address was mistyped. So a hold or an erasure for
an address with nothing on record is refused, until the person says that they want to
go on all the same. The request shows the second admin how many questions and cases
were on record. Where a hold on somebody else covers a case they share, that case is
left as it is, the answer names it (`waiting_for_a_hold`), and the rest is removed. The
erasure is then finished when the hold is lifted. A planted test that was asked in
this person's words goes as well.

A question is deleted when its retention ends and its case stays. So that the case is
still found, `staff_notes` keeps for each question a case takes in: the case, the
question's id, the person's hash and a keyed fingerprint of the grouping key. This
link has no end date: it goes when the person is erased. The answer of an erasure
counts the cases that have neither question nor link (`cases_nobody_can_place`): one
of them may be this person's. A benchmark question that was taken from a turn that
never became a case has no link either, and is not found once the turn is past
retention.

The activity log, approvals and seals stay whole. They hold ids, digests and
closed-list values. What staff typed is redacted, kept in the restricted table
`staff_notes`, and blanked when it is about an erased case. Source tables are
read-only to Arbiter: remove the record there first, or intake may read it again.
The history that Delta keeps of a table still holds removed rows until `VACUUM`.

## Redaction: what was measured

Redaction has two stages.

1. **Patterns** (`core/privacy.py`), always on. Emails, phone numbers in
   national and international forms, card and bank numbers, government and
   record numbers after a word that announces them, dates of birth, street
   addresses, UK postcodes, IP addresses, names after a title or role word,
   runs of capitalised words that contain a given name or two unknown words,
   and common given names standing alone.
2. **A second pass by a Databricks-hosted model** (`features.redaction_model`),
   off until you switch it on. It reads only text that has been through stage
   1, inside the workspace, and removes what it still finds. It fails closed:
   text it could not check is withheld from the analytics tier.

**Measured twice.** On the corpus in `tests/test_hardening.py`, written by the
same hand as the patterns, stage 1 removes every identifier and changes no
ordinary question. That is a regression test, not a measure.

An independent reviewer then wrote their own corpus without seeing that one: 72
questions with identifiers and 70 ordinary analytics questions.

| | First measurement | After the fixes that followed |
|---|---|---|
| Identifier questions with something left | 16 of 72 (22%) | 7 of 72 (10%) |
| Ordinary questions altered | 31 of 70 (44%) | 8 of 70 (11%) with the starter glossary; 31 of 70 without it |

Read the second column with care: the fixes were made after seeing the misses,
and the glossary was extended with terms from that corpus, so it flatters. The
7 that remain are the kind patterns cannot catch: full names in lower case with
no cue word ("what did we pay out for oluwaseun adeyemi"), and a lone surname
or given name ("everything we have on nguyen", "What did we pay Tariq"). Expect
about one question in ten that names a person this way to keep the name after
stage 1. Stage 2 exists for these and has never run against a real model (U38).

Stage 1 leans towards removing too much: two capitalised words it does not know
("Mount Sinai", "Kaplan Meier") become `[NAME]`. Staff read the label instead
of the term until it is added to `privacy.known_terms`. Grouping is not harmed
(see below), and reviewers can open the raw question.

What this means for a deployment with health data:

- Treat the analytics schema as holding personal data until
  `python -m jobs.run redaction_audit` and a reviewer's sample on real traffic
  say otherwise. Grant it accordingly.
- Switch `redaction_model` on before real traffic, or put your own detector in
  front of `privacy.redact`.
- Keep `outbound` off until then: a fix draft quotes the redacted question and
  an outbound ticket or notice carries it out of the workspace.

Grouping does not depend on redaction being gentle. What is removed leaves a
keyed tag (64 bits, keyed with the hashing salt) in the grouping key, so
"claims for [NAME]" about two people are two cases, and a question that names a
person, a record or an unknown proper noun joins only its exact twin, never a
similar question. Without the salt a tag cannot be read back; with it, a short
number space such as a nine-digit id can be enumerated, so the salt is a secret
of the same weight as the raw data. Jobs refuse to build keys without it.

When stage 2 is on, the question text on cases, grouping keys and fix drafts
are all taken from what stage 2 stored. A withheld text is withheld everywhere.

## Limits you should know before approving

1. **Redaction can miss.** See the section above. `privacy.known_terms` lists
   business terms that look like names so they are kept.
2. **The app's identity reads typed evidence.** Findings, reruns, recalls and
   the labelled set sit in the restricted schema and the app is granted them, so
   it can show them to people with a role. Role checks in the app are what
   protect them. Only raw turns are protected by the reader's own rights.
3. **Roles can be changed by anyone who can write the `settings` table.** The
   intake and app identities can. Treat write access to the analytics schema as
   admin access to Arbiter. The next deploy and setup run put the roles back to
   the bundle's values. Where Arbiter sends requests, and as whom, cannot be
   changed from that table.
4. **Closed-list values are short free text.** Agent messages allow identifiers
   of up to 160 characters. The injection screen is a deny-list. This matters
   only where model output is read by another model; no rule reads it.
5. **Outbound connectors are plain webhooks.** The fix id is sent as an
   `Idempotency-Key`; whether the receiver honours it is up to the receiver.
6. **The limit on requests is kept in the app's own process.** It slows a
   script down (600 reads and 120 changes a minute for one person). It is not a
   wall, and two copies of the app each count for themselves.
7. **Secrets.** None are in the repository. Jobs read a secret scope at start;
   that path is written and untested (U32).
8. **The raw question leaves the restricted tier in two places.** The verifier
   job receives it as a job parameter, which is stored in the run's metadata
   and visible to anyone who can view that job; the ontology lookup receives
   it too. Both need the real question to do their work. Restrict view rights
   on the verifier job to the verifier and intake identities.
9. **Who the caller is comes from the token the platform forwards.** The app
   asks the workspace whose token it is, and refuses when the forwarded address
   says otherwise. The answer is kept for five minutes, so a person who is taken
   out of a role in the workspace may keep it that long. Never tried against a
   real workspace (U49).
10. **The compliance gate is cleared by two admins in the app.** The name of
    the compliance owner is typed; the admins who asked and approved, and when,
    are taken from their sign-in and logged. If your policy needs the compliance
    owner to do it themselves, keep the gate in `config/compliance.*.yaml` and
    clear it by a reviewed change to that file.
11. **Retention.** Raw and redacted turns, findings, reruns and model notes are
    deleted after `privacy.retention_days`, and closed cases lose their
    question text. Kept without limit: verdicts, fix drafts (which quote the
    redacted question), recalls, precedents, the labelled set, benchmark
    questions (raw, restricted tier, harvested only from questions redaction
    did not change) and the activity log.
12. **The known-issue lookup** tells any signed-in person whether a question
    matches an open problem, and that problem's cause. It shows no one's text, and
    it says nothing about a case whose verdict is withheld.
