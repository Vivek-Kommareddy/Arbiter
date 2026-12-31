"""Builds the AI/BI dashboard definition from the one configuration file.

    python -m dashboards.build            # writes dashboards/arbiter_overview.lvdash.json

Every query reads the analytics tier only: redacted text, hashed people, counts
by team or coarser. Nothing here names a person or reads the restricted tier.
UNTESTED: the widget JSON follows the published dashboard file format but has
not been opened in a workspace (docs/untested.md, U10). The SQL is checked for
syntax against the invented data in tests/test_dashboards.py.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.config import Config  # noqa: E402

# name → (title, SQL with {a} for the analytics schema, chart, x field, y field, colour field)
QUERIES = {
    "cases_by_state": ("Cases in each state", "SELECT state, COUNT(*) AS cases FROM {a}.cases WHERE planted = false GROUP BY state", "bar", "state", "cases", None),
    "verdicts_by_day": ("Verdicts issued per day",
                         "SELECT CAST(created_at AS DATE) AS day, verdict, COUNT(*) AS verdicts FROM {a}.verdicts WHERE superseded = false GROUP BY CAST(created_at AS DATE), verdict", "bar", "day", "verdicts", "verdict"),
    "satisfaction_by_day": ("Satisfaction estimate per day", "SELECT CAST(scored_at AS DATE) AS day, AVG(satisfaction) AS satisfaction, COUNT(*) AS turns FROM {a}.scores GROUP BY CAST(scored_at AS DATE)", "line", "day", "satisfaction", None),
    "ai_wrong_sub_causes": ("Why the AI was wrong", "SELECT sub_cause, COUNT(*) AS cases FROM {a}.cases WHERE cause = 'ai_wrong' AND planted = false GROUP BY sub_cause", "bar", "sub_cause", "cases", None),
    "least_trusted_assets": ("Least trusted assets", "SELECT asset, asset_type, domain, trust, low, high, volume FROM {a}.asset_trust WHERE computed_at = (SELECT MAX(n.computed_at) FROM {a}.asset_trust n WHERE n.asset = asset_trust.asset) ORDER BY trust ASC LIMIT 25", "table", None, None, None),
    "approvals_by_mode": ("Approvals by mode", "SELECT mode, decision, COUNT(*) AS approvals FROM {a}.approvals GROUP BY mode, decision", "bar", "mode", "approvals", "decision"),
    "fixes_by_state": ("Fixes in each state", "SELECT type, state, COUNT(*) AS fixes FROM {a}.fixes GROUP BY type, state", "bar", "type", "fixes", "state"),
    "overturned_by_rule": ("Verdicts reviewed and overturned, by rule",
                           "SELECT rule, COUNT(*) AS reviewed, SUM(CASE WHEN review_outcome = 'overturned' THEN 1 ELSE 0 END) AS overturned FROM {a}.verdicts WHERE reviewer IS NOT NULL GROUP BY rule", "table", None, None, None),
}


def sql(name: str, analytics: str) -> str:
    return QUERIES[name][1].format(a=analytics)


def _widget(name: str, columns: list[str]) -> dict:
    title, _, chart, x, y, colour = QUERIES[name]
    fields = [{"name": c, "expression": f"`{c}`"} for c in columns]
    if chart == "table":
        spec = {"version": 1, "widgetType": "table", "encodings": {"columns": [{"fieldName": c, "displayName": c.replace("_", " ")} for c in columns]}}
    else:
        enc = {"x": {"fieldName": x, "scale": {"type": "temporal" if x == "day" else "categorical"}, "displayName": x.replace("_", " ")},
               "y": {"fieldName": y, "scale": {"type": "quantitative"}, "displayName": y.replace("_", " ")}}
        if colour:
            enc["color"] = {"fieldName": colour, "scale": {"type": "categorical"}, "displayName": colour.replace("_", " ")}
        spec = {"version": 3, "widgetType": chart, "encodings": enc}
    spec["frame"] = {"showTitle": True, "title": title}
    return {"name": f"w_{name}", "queries": [{"name": "main_query", "query": {"datasetName": name, "fields": fields, "disaggregated": True}}], "spec": spec}


def _columns(query: str) -> list[str]:
    head = query[len("SELECT "): query.index(" FROM ")]
    return [part.strip().split(" AS ")[-1].split(".")[-1] for part in head.split(", ")]


def build(cfg: Config) -> dict:
    analytics = f"`{cfg.get('catalog')}`.`{cfg.get('schemas')['analytics']}`"
    datasets = [{"name": n, "displayName": QUERIES[n][0], "query": sql(n, analytics)} for n in QUERIES]
    layout = [{"widget": _widget(n, _columns(QUERIES[n][1])), "position": {"x": (i % 2) * 3, "y": (i // 2) * 6, "width": 3, "height": 6}} for i, n in enumerate(QUERIES)]
    return {"datasets": datasets, "pages": [{"name": "overview", "displayName": "Arbiter overview", "layout": layout}]}


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "arbiter_overview.lvdash.json"
    out.write_text(json.dumps(build(Config.load()), indent=2) + "\n")
    print(f"wrote {out}")
