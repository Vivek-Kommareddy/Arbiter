"""An invented company and its invented Genie One. No real data anywhere.

The world knows the truth: what every metric really is, which answers Genie One
gets wrong and why. The generator uses it to produce traces shaped like real
ones, each thumbs-down labelled with the verdict a careful human would reach.
The simulator uses it to answer reruns. Arbiter itself never reads this module:
it sees only the source tables and the platform interface.
"""
from __future__ import annotations

import hashlib

TEAMS = {"finance": 8, "sales": 9, "clinical_ops": 7, "marketing": 6, "actuarial": 3}

WINDOWS = {  # id: (phrase, scale for sums, shift for rates)
    "last_month": ("last month", 1.0, 1.00),
    "last_quarter": ("last quarter", 3.1, 1.03),
    "ytd": ("year to date", 11.4, 0.98),
    "last_year": ("last year", 12.6, 1.05),
}
SUM_SHARE = [0.31, 0.27, 0.24, 0.18]
RATE_SHIFT = [1.08, 0.95, 1.02, 0.97]

T = "table"
ASSETS = {
    "main.finance.revenue_certified": dict(type="metric_view", certified=True, every_h=24, age_h=6, domain="revenue", owner="finance"),
    "main.finance.bookings_raw": dict(type=T, certified=False, every_h=24, age_h=5, domain="revenue", owner="sales"),
    "main.claims.claims_daily": dict(type=T, certified=True, every_h=24, age_h=220, domain="claims", owner="clinical_ops"),
    "main.claims.adjudication": dict(type=T, certified=True, every_h=24, age_h=8, domain="claims", owner="clinical_ops"),
    "main.members.enrollment": dict(type=T, certified=True, every_h=24, age_h=3, domain="membership", owner="actuarial"),
    "main.pharmacy.rx_fills": dict(type=T, certified=True, every_h=24, age_h=7, domain="pharmacy", owner="clinical_ops"),
    "main.marketing.campaign_spend": dict(type=T, certified=True, every_h=24, age_h=9, domain="marketing", owner="marketing"),
    "main.clinical.encounters": dict(type=T, certified=True, every_h=24, age_h=4, domain="clinical", owner="clinical_ops"),
    "main.clinical.provider_survey": dict(type=T, certified=False, every_h=168, age_h=40, domain="clinical", owner="clinical_ops"),
    "agent:finance_genie": dict(type="agent", certified=True, domain="revenue", owner="finance"),
    "agent:claims_genie": dict(type="agent", certified=True, domain="claims", owner="clinical_ops"),
}

REGION, PLAN = ["north", "south", "east", "west"], ["hmo", "ppo", "medicare", "medicaid"]
METRICS = {
    "net_revenue": dict(alias="net revenue", unit="$", base=4_200_000, source="main.finance.revenue_certified", seg=REGION, near=["gross_revenue"], agent="agent:finance_genie", page=True),
    "gross_revenue": dict(alias="gross revenue", unit="$", base=5_150_000, source="main.finance.revenue_certified", seg=REGION, near=["net_revenue"], agent="agent:finance_genie", page=True),
    "claims_paid": dict(alias="paid claims", unit="$", base=9_800_000, source="main.claims.claims_daily", seg=PLAN, near=["avg_cost_per_claim"], agent="agent:claims_genie", page=True),
    "denial_rate": dict(alias="claim denial rate", unit="%", base=8.4, source="main.claims.adjudication", seg=PLAN, near=["rejection_rate"], agent="agent:claims_genie", page=True),
    "rejection_rate": dict(alias="claim rejection rate", unit="%", base=11.9, source="main.claims.adjudication", seg=PLAN, near=["denial_rate"], agent="agent:claims_genie", page=True),
    "avg_cost_per_claim": dict(alias="average cost per claim", unit="$", base=412.0, source="main.claims.adjudication", seg=PLAN, near=["claims_paid"], agent="agent:claims_genie", page=True, rate=True),
    "active_members": dict(alias="active members", unit="", base=182_000, source="main.members.enrollment", seg=PLAN, near=["member_churn"], agent=None, page=True, stock=True),
    "member_churn": dict(alias="member churn rate", unit="%", base=2.3, source="main.members.enrollment", seg=PLAN, near=["active_members"], agent=None, page=True),
    "rx_fill_count": dict(alias="prescription fills", unit="", base=356_000, source="main.pharmacy.rx_fills", seg=PLAN, near=[], agent=None, page=True),
    "campaign_roi": dict(alias="campaign roi", unit="%", base=138.0, source="main.marketing.campaign_spend", seg=REGION, near=[], agent=None, page=True, definitions=2),
    "avg_length_of_stay": dict(alias="average length of stay", unit=" days", base=4.6, source="main.clinical.encounters", seg=REGION, near=["readmission_rate"], agent=None, page=True, rate=True),
    "readmission_rate": dict(alias="readmission rate", unit="%", base=11.2, source="main.clinical.encounters", seg=REGION, near=["avg_length_of_stay"], agent=None, page=False),
    "provider_satisfaction": dict(alias="provider satisfaction score", unit="", base=7.8, source="main.clinical.provider_survey", seg=REGION, near=[], agent=None, page=False, rate=True, unverifiable=True),
}

# Why Genie One is wrong, where. `when` limits the failing region.
DEFECTS = {
    "D1": dict(metric="net_revenue", when=dict(window=["last_quarter", "last_year"]), sub_cause="wrong_source", factor=1.18, culprit="main.finance.bookings_raw"),
    "D2": dict(metric="denial_rate", when={}, sub_cause="wrong_metric_definition", as_metric="rejection_rate"),
    "D3": dict(metric="active_members", when=dict(window=["ytd"]), sub_cause="wrong_time_window", as_window="last_year"),
    "D4": dict(metric="claims_paid", when=dict(segment=["ppo"]), sub_cause="wrong_agent", factor=0.9, culprit="agent:finance_genie"),
    "D5": dict(metric="readmission_rate", when={}, sub_cause="missing_knowledge", factor=1.3),
    "D6": dict(metric="?revenue", when={}, sub_cause="should_have_asked", as_metric="gross_revenue"),
    "D7": dict(metric="rx_fill_count", when=dict(team=["marketing"]), sub_cause="access_gap", error="PERMISSION_DENIED: user lacks SELECT on main.pharmacy.rx_fills"),
    "D8": dict(metric="avg_cost_per_claim", when=dict(window=["last_year"]), sub_cause="tool_error", error="TIMEOUT: tool execute_sql exceeded 120 seconds"),
}
# Verdicts that are not the AI's fault.
STALE_ASSET = "main.claims.claims_daily"              # data wrong: stale for nine days
CHANGED_ASSET = "main.members.enrollment"             # data wrong: changed just before (member_churn)
CHANGED_HOURS_AGO = 60
BELIEF = {"avg_length_of_stay": ("too low", 6.2), "gross_revenue": ("too high", None)}
CONTESTED = "campaign_roi"                            # two certified definitions: where each is read, what it adds up, and who keeps it
TWO_WAYS = {"campaign_roi_all_sales": ("main.marketing.campaign_spend", "campaign_roi", "avg", "marketing"),
            "campaign_roi_new_customers": ("main.marketing.campaign_spend", "campaign_roi_new_customers", "avg", "finance")}
OTHER_WAY = 0.74                                      # what the second one gives, as a share of the first

REWORDINGS = ["What was {m} {w}{s}?", "Show me {m} for {w}{s}", "How much was {m} {w}{s}?", "Give me the {m} figure {w}{s}", "{m} {w}{s} please"]


def people() -> list[tuple[str, str]]:
    return [(f"{team}.{i:02d}@example.invalid", team) for team, n in TEAMS.items() for i in range(1, n + 1)]


def phrase(metric: str, window: str, segment: str | None = None, template: int = 0) -> str:
    m = METRICS[metric]["alias"] if metric in METRICS else metric.lstrip("?")
    s = f" for {segment}" if segment else ""
    return REWORDINGS[template % len(REWORDINGS)].format(m=m, w=WINDOWS[window][0], s=s)


def parse(question: str) -> dict:
    """What a question is about: metric, window, segment. `?revenue` when ambiguous."""
    q = " " + question.lower() + " "
    metric = None
    for name, spec in sorted(METRICS.items(), key=lambda kv: -len(kv[1]["alias"])):
        if spec["alias"] in q:
            metric = name
            break
    if metric is None and " revenue" in q:
        metric = "?revenue"
    window = next((w for w, spec in WINDOWS.items() if spec[0] in q), "last_month")
    segs = METRICS[metric]["seg"] if metric in METRICS else REGION
    segment = next((s for s in segs if f" {s} " in q.replace("?", " ").replace(".", " ")), None)
    return {"metric": metric, "window": window, "segment": segment}


def true_value(metric: str, window: str, segment: str | None) -> float:
    spec = METRICS[metric]
    is_rate = spec["unit"] == "%" or spec.get("rate")
    v = spec["base"]
    if is_rate:
        v *= WINDOWS[window][2]
    elif not spec.get("stock"):
        v *= WINDOWS[window][1]
    else:
        v *= {"last_month": 1.0, "last_quarter": 0.99, "ytd": 1.0, "last_year": 0.94}[window]
    if segment:
        i = spec["seg"].index(segment)
        v *= RATE_SHIFT[i] if is_rate else SUM_SHARE[i]
    return round(v, 1) if is_rate else float(round(v, -3 if v > 100_000 else 0))


def fmt(metric: str, value: float) -> str:
    unit = METRICS[metric]["unit"]
    num = f"{value:,.1f}" if value < 1000 and value != int(value) or unit == "%" else f"{value:,.0f}"
    return f"${num}" if unit == "$" else f"{num}{unit}"


def defect_for(p: dict, team: str | None = None) -> str | None:
    for did, d in DEFECTS.items():
        if d["metric"] != p["metric"]:
            continue
        w = d["when"]
        if "window" in w and p["window"] not in w["window"]:
            continue
        if "segment" in w and p["segment"] not in w["segment"]:
            continue
        if "team" in w and team not in w["team"]:
            continue
        return did
    return None


def expected_verdict(p: dict, team: str | None) -> tuple[str, str | None]:
    """The verdict a careful human reaches for a thumbs-down on this question."""
    did = defect_for(p, team)
    if did:
        return "ai_wrong", DEFECTS[did]["sub_cause"]
    m = p["metric"]
    if m in METRICS and METRICS[m]["source"] == STALE_ASSET:
        return "data_wrong", None
    if m == "member_churn":
        return "data_wrong", None
    if m == CONTESTED:
        return "org_disagrees", None
    if m in BELIEF:
        return "belief_wrong", None
    return "unresolved", None


def expected_causes(p: dict, team: str | None) -> list[str]:
    """Every cause that is true of this answer, the leading one first. A wrong turn over a table that is itself bad has two."""
    verdict, sub = expected_verdict(p, team)
    if verdict not in ("ai_wrong", "data_wrong"):
        return []
    bad = p["metric"] == "member_churn" or p["metric"] in METRICS and METRICS[p["metric"]]["source"] == STALE_ASSET
    return ([f"ai_wrong/{sub}"] if verdict == "ai_wrong" else []) + (["data_wrong"] if bad else [])


def stable(*parts) -> float:
    """A repeatable number in [0, 1) from any values."""
    h = hashlib.sha256("|".join(str(x) for x in parts).encode()).hexdigest()
    return int(h[:8], 16) / 0xFFFFFFFF


def genie_answer(question: str, team: str | None = None, lacks=(), fixed=(), flip: bool = False) -> dict:
    """What the invented Genie One answers. Returns a plain dict shaped like a turn."""
    p = parse(question)
    metric = p["metric"]
    if metric is None:
        return dict(text="I could not find data to answer that.", value=None, cited=[], agent=None, status="ok", error=None, clarifying=False)
    did = defect_for(p, team)
    active = did is not None and did not in fixed
    if active and flip:
        active = False
    d = DEFECTS.get(did, {}) if active else {}
    if metric == "?revenue":
        if not active:
            return dict(text="Do you mean net revenue or gross revenue?", value=None, cited=[], agent=None, status="ok", error=None, clarifying=True)
        real, shown_metric = "gross_revenue", "gross_revenue"
    else:
        real, shown_metric = metric, metric
    spec = METRICS[real]
    if d.get("error"):
        return dict(text="", value=None, cited=[], agent=spec["agent"], status="error", error=d["error"], clarifying=False)
    cited, agent = [spec["source"]], spec["agent"]
    value = true_value(real, p["window"], p["segment"])
    if d.get("culprit") and d["culprit"] not in lacks:
        value = true_value(real, p["window"], p["segment"]) * d["factor"]
        if d["culprit"].startswith("agent:"):
            agent = d["culprit"]
        else:
            cited = [d["culprit"]]
    elif d.get("as_metric") and metric != "?revenue":
        value = true_value(d["as_metric"], p["window"], p["segment"])
    elif d.get("as_window"):
        value = true_value(real, d["as_window"], p["segment"])
    elif d.get("factor") and not d.get("culprit"):
        value = true_value(real, p["window"], p["segment"]) * d["factor"]
    is_rate = spec["unit"] == "%" or spec.get("rate")
    value = round(value, 1) if is_rate else float(round(value))
    seg = f" for {p['segment']}" if p["segment"] else ""
    text = f"{METRICS[shown_metric]['alias'].capitalize()} {WINDOWS[p['window']][0]}{seg} was {fmt(shown_metric, value)}."
    ran_measure = d["as_metric"] if d.get("as_metric") and metric != "?revenue" else real
    ran_window = d.get("as_window") or p["window"]
    sql = sql_for(ran_measure, cited[0], ran_window, p["segment"])
    return dict(text=text, value=value, cited=cited, agent=agent, status="ok", error=None, clarifying=False, sql=sql)


def sql_for(measure: str, table: str, window: str, segment: str | None, seg_col: str = "segment") -> str:
    """SQL shaped like what a Genie agent writes. Invented."""
    spec = METRICS[measure]
    agg = "AVG" if spec["unit"] == "%" or spec.get("rate") else "MAX" if spec.get("stock") else "SUM"
    where = f"t.period = '{window}'" + (f" AND t.{seg_col} = '{segment}'" if segment else "")
    return f"SELECT {agg}(t.{measure}) AS value\nFROM {table} AS t\nWHERE {where} -- generated"


def certified_route(question: str) -> dict | None:
    p = parse(question)
    metric = "net_revenue" if p["metric"] == "?revenue" else p["metric"]
    if metric is None:
        return None
    spec = METRICS[metric]
    return {"source": spec["source"], "measure": metric, "window": p["window"], "segment": p["segment"], "agent": spec["agent"]}


def certified_value(question: str) -> float | None:
    """What an independent recomputation from certified sources returns."""
    p = parse(question)
    metric = "net_revenue" if p["metric"] == "?revenue" else p["metric"]
    if metric is None or METRICS[metric].get("unverifiable"):
        return None
    return true_value(metric, p["window"], p["segment"])
