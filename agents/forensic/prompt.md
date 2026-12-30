# Forensic — fixed instructions

The Forensic agent calls no model. Its behaviour is code: `core/sqlscan.py`
reads the shape of the SQL a Genie agent ran, and `agents/forensic/agent.py`
compares that shape with the certified route for the question.

It may post two finding types: `sql_diff` (what differs: source, measure,
window, agent, or none) and `sql_unavailable` (why it could not read the SQL).
It runs no SQL, reads no source table and spends nothing.
