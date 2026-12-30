# Security and privacy: what holds, and what does not

Written after an adversarial review of the code. Each line is either enforced
by code with a test, or listed as a limit. Nothing here has been tested by an
outside party or in a real workspace.

## Enforced, with a test

| Guarantee | Where | Test |
|---|---|---|
| Every route that shows or changes anything about cases needs a role. A signed-in person with no role sees `/api/me`, their own feedback and a known-issue lookup. | `app/backend/main.py` | `test_app_api.py` |
| The role picker header works only on the simulator. | `app/backend/auth.py` | `test_app_api.py` |
| Raw questions, answers and SQL are returned only to a reviewer, read with the reviewer's own token, and the view is logged after it succeeds. | `main.py` `case` | `test_app_api.py` |
| A source table location is a plain or back-quoted name. Comments, spaces and extra parts are refused. The same check guards asset names taken from trace data. | `core/store.py` `check_location` | `test_hardening.py`, `test_guardrails.py` |
| Board SQL is built from schema column names and bound parameters only. | `core/store.py` | `test_guardrails.py` |
| The activity log and the guardrail log cannot be updated or deleted through the store. | `core/store.py` | `test_guardrails.py` |
| A verdict is issued only by a rule or a person. Model text is schema-checked and screened, and never becomes evidence. | `core/llm.py`, `rules/engine.py` | `test_friday.py` |
| Keys built from questions are built from the redacted text. | `core/fixes.py`, `agents/base.py` | `test_hardening.py` |
| A belief cell is shown only when five different people are in it, and never links to a case. A team smaller than five is not named. | `app/backend/views.py`, `core/privacy.py` | `test_hardening.py` |
| An error kept in the board is the kind of error only, never its text. | `core/queue.py` | `test_scale.py` |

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
6. **No rate limiting, no CSRF token, no audit of reads** other than restricted
   views. The app relies on the Databricks Apps front door for sign-in.
7. **Secrets.** None are in the repository. Jobs read a secret scope at start;
   that path is written and untested (U32).
8. **The raw question leaves the restricted tier in two places.** The verifier
   job receives it as a job parameter, which is stored in the run's metadata
   and visible to anyone who can view that job; the ontology lookup receives
   it too. Both need the real question to do their work. Restrict view rights
   on the verifier job to the verifier and intake identities.
9. **Who the caller is comes from the Databricks Apps front door.** The app
   trusts the `x-forwarded-email` header and assumes nothing reaches it except
   through that proxy. It does not check the forwarded token against the
   email. Do not expose the app's port any other way.
10. **The compliance gate is cleared by an admin in the app.** The name of the
    compliance owner is typed; the admin who recorded it, and when, is taken
    from their sign-in and logged. If your policy needs the compliance owner
    to do it themselves, keep the gate in `config/compliance.*.yaml` and
    clear it by a reviewed change to that file.
11. **Retention.** Raw and redacted turns, findings, reruns and model notes are
    deleted after `privacy.retention_days`, and closed cases lose their
    question text. Kept without limit: verdicts, fix drafts (which quote the
    redacted question), recalls, precedents, the labelled set, benchmark
    questions (raw, restricted tier, harvested only from questions redaction
    did not change) and the activity log.
12. **The known-issue lookup** tells any signed-in person whether a question
    matches an open problem, and that problem's cause. It shows no one's text.
