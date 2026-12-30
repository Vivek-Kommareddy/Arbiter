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

## Limits you should know before approving

1. **Redaction is pattern based.** It removes emails, phone numbers, card and
   account numbers, ids after a keyword, dates of birth, names after a title or
   role word, and two capitalised words in a row. It will miss a lone first
   name, a lower-case name with no cue, an address, and anything unusual. Text
   that slips through reaches the analytics tables. For health data, put a
   proper detector in front (a Databricks-hosted model or a library chosen by
   your privacy team) before production. `privacy.known_terms` lists business
   terms that look like names so they are kept.
2. **The app's identity reads typed evidence.** Findings, reruns, recalls and
   the labelled set sit in the restricted schema and the app is granted them, so
   it can show them to people with a role. Role checks in the app are what
   protect them. Only raw turns are protected by the reader's own rights.
3. **Roles can be changed by anyone who can write the `settings` table.** The
   intake and app identities can. Treat write access to the analytics schema as
   admin access to Arbiter, or move roles to bundle variables only.
4. **Closed-list values are short free text.** Agent messages allow identifiers
   of up to 160 characters. The injection screen is a deny-list. This matters
   only where model output is read by another model; no rule reads it.
5. **Outbound connectors are plain webhooks.** The fix id is sent as an
   `Idempotency-Key`; whether the receiver honours it is up to the receiver.
6. **No rate limiting, no CSRF token, no audit of reads** other than restricted
   views. The app relies on the Databricks Apps front door for sign-in.
7. **Secrets.** None are in the repository. Jobs read a secret scope at start;
   that path is written and untested (U32).
