"""What people do not agree about, one item for each metric: its definitions side by side, who uses which, and what a
ruling would really settle."""
from __future__ import annotations

from collections import defaultdict

from app.backend import views
from core import duties, privacy, util
from core.dossier import W
from core.truth import readable
from rules import precedents

CASES_SHOWN = 20


def _raters(store, cases: list[dict]) -> dict[str, dict[str, set]]:
    """Who rated the answers to these questions, by team: {team: {"up": people, "down": people}}. Only different people count."""
    ids, keys = {t for c in cases for t in c["turn_ids"] or []}, {c["pattern_key"] for c in cases if c["pattern_key"]}
    columns, turns = ["turn_id", "team", "person_hash"], {}
    for column, wanted in (("turn_id", ids), ("pattern_key", keys)):
        turns.update({t["turn_id"]: t for t in store.select("turns_redacted", {column: ("in", sorted(wanted))}, columns=columns)} if wanted else {})
    out: dict = defaultdict(lambda: {"up": set(), "down": set()})
    for s in store.select("signals", {"turn_id": ("in", sorted(turns))}, columns=["turn_id", "thumb"]) if turns else []:
        t = turns[s["turn_id"]]
        if s["thumb"] in ("up", "down") and t["team"] and t["person_hash"]:
            out[t["team"]][s["thumb"]].add(t["person_hash"])
    return out


def metrics(store, cfg, platform, some_withheld: bool = False) -> dict:
    floor = max(1, int(cfg.get("privacy.min_group_size", 5)))
    cases = [c for c in store.select("cases", {"cause": "org_disagrees", "planted": False}, order="opened_at desc")]
    ids = [c["case_id"] for c in cases]
    board: dict[str, list] = defaultdict(list)
    for f in store.select("findings", {"case_id": ("in", ids), "claim": ("in", ["dual_definition", "definition_match", "rating_split"])}, order="created_at asc") if ids else []:
        board[f["case_id"]].append(f)
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for c in cases:
        named = c["metric"] or next(((f["value"] or {}).get("metric") for f in reversed(board[c["case_id"]]) if f["claim"] == "dual_definition"), None)
        groups[("metric", named) if named else ("question", c["pattern_key"] or c["case_id"])].append(c)
    bound = {p["pattern_key"] for p in store.select("precedents", {"binding": True, "state": "active"}, columns=["pattern_key"])}
    asked = views._questions(store, {rows[0]["turn_id"] for rows in groups.values()})
    settled = {k: p for k in {c["pattern_key"] for c in cases if c["pattern_key"]} if k in bound and (p := precedents.on_question(store, k))}
    waiting = {p["target"]: p for p in store.select("proposals", {"kind": "metric_ruling", "state": "proposed"})}
    out = []
    for (kind, name), rows in groups.items():
        domains, metric = sorted({c["domain"] or "unknown" for c in rows}), name if kind == "metric" else None
        domain, opened = domains[0] if len(domains) == 1 else None, [c for c in rows if c["state"] in views.OPEN]
        question = readable((asked.get(rows[0]["turn_id"]) or {}).get("question"))
        definitions = _definitions(platform, question, [f for c in rows for f in board[c["case_id"]] if f["claim"] == "definition_match"])
        counted = max([len(definitions), *((f["value"] or {}).get("definitions") or 0 for c in rows for f in board[c["case_id"]] if f["claim"] == "dual_definition")])
        raters = _raters(store, rows)
        teams = [{"team": t, "accepts": len(r["up"]) >= floor, "rejects": len(r["down"]) >= floor} for t, r in sorted(raters.items()) if max(len(r["up"]), len(r["down"])) >= floor]
        ruled = precedents.in_force(store, metric, domain) or (precedents.on_question(store, rows[0]["pattern_key"]) if kind == "question" else None)
        held = waiting.get(metric or "") or next((waiting[f"{metric} in {d}"] for d in domains if f"{metric} in {d}" in waiting), None) \
            or next((waiting[q] for c in rows if c["pattern_key"] and (q := precedents.about_question(c["pattern_key"])) in waiting), None)
        out.append({"metric": metric, "label": W(metric) if metric else question or "a figure whose name is not known", "domain": domain, "domains": domains, "cases": [c["case_id"] for c in rows[:CASES_SHOWN]],
                    "case_count": len(rows), "open_cases": len(opened), "definitions": definitions, "definitions_sentence": _count(counted) + (" Which they are is not on record here." if counted > len(definitions) else ""), "teams": teams, "teams_sentence": _teams(teams, bool(raters), floor),
                    "last_seen": max(c["updated_at"] or c["opened_at"] or "" for c in rows) or None,
                    "ruling": ruled and {k: ruled[k] for k in ("precedent_id", "decision", "domain", "effective_from", "expires_at", "decided_at")},
                    # A ruling on one exact question leaves the metric open. Without this, whoever made it would find no trace of it.
                    "questions_settled": [{"precedent_id": settled[k]["precedent_id"], "expires_at": settled[k]["expires_at"], "case_id": c["case_id"], "decision": settled[k]["decision"], "decided_at": settled[k]["decided_at"]} for k, c in {c["pattern_key"]: c for c in rows}.items() if k in settled and not (ruled and ruled["precedent_id"] == settled[k]["precedent_id"])],
                    "waiting": held and {"proposal_id": held["proposal_id"], "decision": (held["change"] or {}).get("decision"), "proposed_by": held["proposed_by"], "created_at": held["created_at"]},
                    "ruling_scope": scope(metric, domain, rows, opened)})
    out.sort(key=lambda m: (-m["open_cases"], -m["case_count"], m["label"]))
    return {"metrics": out, "floor": floor, "some_withheld": some_withheld}


def scope(metric: str | None, domain: str | None, rows: list[dict], opened: list[dict]) -> dict:
    """What a ruling reaches. It is asked of each case by the metric written on the case, so it is stated from that."""
    bound = [c for c in rows if metric and c["metric"] == metric]
    if not bound:
        why = "The metric is not written on the cases" if metric else "The metric behind this question is not known"
        return {"kind": "pattern", "cases_now": len(opened), "sentence": f"{why}, so a ruling made here settles only this exact question, and not other questions about the same figure. It has to be approved first."}
    now, where = sum(1 for c in bound if c["state"] in views.OPEN), f" in {W(domain)}" if domain else " in every subject area"
    return {"kind": "metric", "cases_now": now, "sentence": f"A ruling applies to every question about {W(metric)}{where} whose evidence comes down to which definition stands, from the day it starts. "
            f"{_n(now, 'open case')} now. It has to be approved first. Closed cases do not change."}


def _n(n: int, what: str) -> str:
    return f"{n or 'No'} {what}{'' if n == 1 else 's'}"


def _count(n: int) -> str:
    return "How many certified definitions there are is not known." if not n else "One certified definition is on record: people differ in how they use it." if n == 1 else f"{n} certified definitions exist."


def _teams(teams: list[dict], rated: bool, floor: int) -> str:
    if not rated:
        return "Nobody has rated answers about this."
    return "Teams with fewer raters are not shown." if teams else f"No team has {floor} people who rated the same way, so none is named."


def _definitions(platform, question: str | None, found: list[dict]) -> list[dict]:
    """The certified definitions side by side. The figure of each is the one an agent worked out for the latest case."""
    values = {(f["value"] or {}).get("definition"): f["value"] for f in found}
    try:
        known = {d.id: d for d in platform.definitions(question) or []} if question else {}
    except Exception:       # a catalog that does not answer leaves what the agents wrote
        known = {}
    out = []
    for i in dict.fromkeys([*known, *filter(None, values)]):
        d, v = known.get(i), values.get(i) or {}
        out.append({"id": i, **{k: getattr(d, k, None) for k in ("source", "measure", "aggregate", "owner")}, "is_default": bool(getattr(d, "is_default", v.get("is_default"))), "value": v.get("value")})
    return sorted(out, key=lambda d: (not d["is_default"], d["id"]))


def rule(store, seen, base, user: dict, metric: str, domain: str | None, decision: str, reason: str, effective_from: str | None, expires_at: str | None) -> dict:
    """Propose which definition of a metric stands. It decides nothing before it is approved, which takes two admins. `seen` is what this person
    may see: a refusal must not tell them that somebody disputes a metric."""
    metric = metric.strip()
    for text in (decision, reason):
        privacy.reason_given(text)
    cases = [c for c in seen.select("cases", {"metric": metric, "cause": "org_disagrees", "planted": False}, columns=["case_id", "turn_ids", "domain"]) if domain in (None, c["domain"])]
    if not cases:
        raise LookupError("No dispute about that metric is on record, so there is nothing a ruling on it would settle.")
    who = privacy.hash_person(user["email"], base)
    own = {t["turn_id"] for t in store.select("turns_redacted", {"person_hash": who}, columns=["turn_id"])}
    for c in cases:
        if own & set(c["turn_ids"] or []):          # nobody rules on their own complaint
            duties.check(store, "case.rule", c["case_id"], user["email"], base)
    subject = f"metric:{metric}"
    pid = precedents.record_ruling(store, metric, domain, privacy.staff_text(store, subject, user["email"], decision), user["email"], privacy.staff_text(store, subject, user["email"], reason),
                                   _date(effective_from), _date(expires_at))
    return waiting(store, base, pid)


def end(store, user: dict, precedent_id: str, reason: str) -> dict:
    privacy.reason_given(reason)
    precedents.in_force_or_refuse(store, precedent_id)
    over = precedents.end(store, precedent_id, user["email"], privacy.staff_text(store, f"ruling:{precedent_id}", user["email"], reason))
    holds = (precedents.on_question(store, over["pattern_key"]) if over["scope"] != "metric" else None) or precedents.in_force(store, over["metric"], over["domain"])
    return {"ended": precedent_id, "sentence": "Ended. " + (f"Another ruling applies from now on: {holds['decision']}" if holds else "No ruling is left on this, so a new dispute about it goes to a person.")}


def waiting(store, base, pid: str) -> dict:
    """What to tell the person who has just made a ruling."""
    made = next(p for p in store.select("proposals", {"kind": "metric_ruling", "state": "proposed"}, order="created_at desc") if (p["change"] or {}).get("precedent_id") == pid)
    return {"state": "waiting", "precedent_id": pid, "proposal_id": made["proposal_id"], "sentence": f"{'Two admins have' if duties.two_person(base) else 'An admin has'} to approve it before it decides anything."}


def _date(text: str | None) -> str | None:
    if not text:
        return None
    try:
        return util.iso(text)
    except ValueError:
        raise ValueError("a date is written like 2027-01-31") from None
