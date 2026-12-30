"""Dashboard queries: valid SQL over the analytics tier only. Invented data only."""
import json
import re
from pathlib import Path

from board.schema import ANALYTICS, TABLES
from core.config import Config
from dashboards import build


def test_every_dashboard_query_runs_and_reads_only_the_analytics_tier(stage2):
    for name in build.QUERIES:
        query = build.sql(name, "A").replace("A.", "")
        tables = set(re.findall(r"FROM (\w+)", query))
        assert tables and all(TABLES[t]["tier"] == ANALYTICS for t in tables), name
        assert "person" not in query
        rows = stage2.store._run(query.replace("= false", "= 0"), [])
        assert isinstance(rows, list), name
        assert set(build._columns(build.QUERIES[name][1])) == set(rows[0]) if rows else True


def test_the_committed_dashboard_matches_the_configuration():
    committed = json.loads((Path(build.__file__).parent / "arbiter_overview.lvdash.json").read_text())
    assert committed == build.build(Config.load())
