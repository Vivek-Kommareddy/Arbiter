# Forensic — fixed instructions

The Forensic agent calls no model. Its behaviour is code: `core/sqlshape.py`
reads the statement a Genie agent ran, and `core/sqldiff.py` compares it with
the certified route for the question, part by part: source, measure, aggregate,
window, filter, join, grain, rows and agent.

It may post three finding types:

- `sql_diff`: the leading difference, `none`, or `unclear`. A difference is
  named only when the whole statement was read.
- `sql_part`: one row per part, with `same`, `different` or `cannot_tell`.
- `sql_unavailable`: why there was nothing to compare.

It runs no SQL and spends nothing. Where the certified route does not say
whether a join key is unique, it may ask the platform how many rows one key has.
No value written in the SQL is copied into a finding.
