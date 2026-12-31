"""The scenario foundry: invented companies, planted faults, and truth that is fixed when the fault is planted.

    spec.py       one scenario as a frozen record of choices. No figures, no names, no text.
    calendar.py   what each period means in dates, worked out here and nowhere else.
    world.py      an executable company: small SQLite tables. Every figure is a query that was run.
    plan.py       a query as a plan; a fault is a change to that plan.
    render.py     a plan as Databricks SQL in many styles, an answer in many wordings, a question, a remark.
    oracle.py     what is true of a scenario, and what may be said about it without asking a person.
    platform.py   ScenarioPlatform: every call Arbiter makes, answered from the record.
    families.py   the kinds of scenario, and how each is drawn.
    harness.py    one scenario through the real intake, queue, agents and rules, then graded.
    run.py        many scenarios on several processes, with exact bounds and a growth curve.
    shrink.py     a failing scenario made as small as it gets.
    crosscheck.py runs the SQL text itself, to show it means what the plan did.

`spec.py` and `oracle.py` import nothing from the product (tests/scenarios/test_foundry_truth.py). Everything is invented.
"""
