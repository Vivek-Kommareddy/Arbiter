"""librarian: read-only toward the source tables. Invented data only."""
from agents.librarian import agent
from fixtures.generate import SOURCES


def test_librarian_runs_and_leaves_the_sources_alone(make_world):
    w = make_world(investigate=True)
    before = {k: w.store.count_source(v) for k, v in SOURCES.items()}
    out = agent.run(w.store, w.cfg, w.platform)
    assert isinstance(out, dict)
    assert before == {k: w.store.count_source(v) for k, v in SOURCES.items()}
