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


def _raters(by_case: dict[str, dict[tuple, set]], cases: list[dict]) -> dict[str, dict[str, set]]:
    """Who rated the answers behind these cases, by team: {team: {"up": people, "down": people}}. Only different people count."""
    out: dict = defaultdict(lambda: {"up": set(), "down": set()})
    for c in cases:
        for (team, thumb), people in by_case[c["case_id"]].items():
            if thumb in ("up", "down") and team and people - {None}:
                out[team][thumb] |= people - {None}
    return out


class Once:
    """What a lookup reads from the store, read once for all of them: the rulings on metrics that are in force."""

    def __init__(self, store):
        self.rows = store.select("precedents", {"scope": "metric", "state": "active"})

    def select(self, table, where):
        return [r for r in self.rows if all(r[k] == v for k, v in where.items())]


def raters_of(store, case_ids: list[str]) -> dict[str, dict[tuple, set]]:
    """Who rated the answers behind each of these cases: {case: {(team, "up" or "down"): people}}. Read together, whatever their number."""
    columns = ["turn_id", "team", "person_hash", "pattern_key"]
    cases = store.select("cases", {"case_id": ("in", case_ids)}, columns=["case_id", "turn_ids", "pattern_key"]) if case_ids else []
    keys, ids = sorted({c["pattern_key"] for c in cases if c["pattern_key"]}), sorted({t for c in cases for t in c["turn_ids"] or []})
    turns = {t["turn_id"]: t for column, wanted in (("pattern_key", keys), ("turn_id", ids)) if wanted for t in store.select("turns_redacted", {column: ("in", wanted)}, columns=columns)}
    alike, thumbs = defaultdict(set), defaultdict(set)
    for t in turns.values():
        alike[t["pattern_key"]].add(t["turn_id"])
    for s in store.select("signals", {"turn_id": ("in", sorted(turns))}, columns=["turn_id", "thumb"]) if turns else []:
        thumbs[s["turn_id"]].add(s["thumb"])
    out: dict[str, dict[tuple, set]] = {i: defaultdict(set) for i in case_ids}
    for c in cases:
        for i in (alike[c["pattern_key"]] if c["pattern_key"] else set()) | set(c["turn_ids"] or []):
            for thumb in thumbs[i] if i in turns else ():
                out[c["case_id"]][(turns[i]["team"], thumb)].add(turns[i]["person_hash"])
    return out


def metrics(store, cfg, platform, some_withheld: bool = False) -> dict:
    floor = max(1, int(cfg.setting("privacy.min_group_size")))
    cases = [c for c in store.select("cases", {"cause": "org_disagrees", "planted": False}, order="opened_at desc")]
    ids = [c["case_id"] for c in cases]
    board: dict[str, list] = defaultdict(list)
    for f in store.select("findings", {"case_id": ("in", ids), "claim": ("in", ["dual_definition", "definition_match", "certified_definition", "rating_split"])}, order="created_at asc") if ids else []:
        board[f["case_id"]].append(f)
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for c in cases:
        named = c["metric"] or next(((f["value"] or {}).get("metric") for f in reversed(board[c["case_id"]]) if f["claim"] == "dual_definition"), None)
        groups[("metric", named) if named else ("question", c["pattern_key"] or c["case_id"])].append(c)
    asked = views._questions(store, {rows[0]["turn_id"] for rows in groups.values()})
    settled = precedents.on_questions(store, {c["pattern_key"] for c in cases if c["pattern_key"]})
    waiting = {p["target"]: p for p in store.select("proposals", {"kind": "metric_ruling", "state": "proposed"})}
    out, by_case, rulings = [], raters_of(store, ids), Once(store)
    for (kind, name), rows in groups.items():
        domains, metric = sorted({c["domain"] or "unknown" for c in rows}), name if kind == "metric" else None
        domain, opened = domains[0] if len(domains) == 1 else None, [c for c in rows if c["state"] in views.OPEN]
        question = readable((asked.get(rows[0]["turn_id"]) or {}).get("question"))
        definitions = _definitions(platform, question, [f for c in reversed(rows) for f in board[c["case_id"]] if f["claim"] in ("definition_match", "certified_definition")])
        counted = max([len(definitions), *((f["value"] or {}).get("definitions") or 0 for c in rows for f in board[c["case_id"]] if f["claim"] == "dual_definition")])
        raters = _raters(by_case, rows)
        teams = [{"team": t, "accepts": len(r["up"]) >= floor, "rejects": len(r["down"]) >= floor} for t, r in sorted(raters.items()) if max(len(r["up"]), len(r["down"])) >= floor]
        ruled = precedents.in_force(rulings, metric, domain) or (settled.get(rows[0]["pattern_key"]) if kind == "question" else None)
        held = waiting.get(metric or "") or next((waiting[f"{metric} in {d}"] for d in domains if f"{metric} in {d}" in waiting), None) \
            or next((waiting[q] for c in rows if c["pattern_key"] and (q := precedents.about_question(c["pattern_key"])) in waiting), None)
        out.append({"metric": metric, "label": W(metric) if metric else question or "a figure whose name is not known", "domain": domain, "domains": domains, "cases": [c["case_id"] for c in rows[:CASES_SHOWN]],
                    "case_count": len(rows), "open_cases": len(opened), "definitions": definitions, "definitions_sentence": _count(counted) + (" Which they are could not be read." if counted > 1 and len(definitions) < 2 else " Not all of them are on record here." if counted > len(definitions) else ""),
                    "ready": len(definitions) > 1, "look_in": None if len(definitions) > 1 else _look_in(metric, counted), "teams": teams, "teams_sentence": _teams(teams, bool(raters), floor),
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


def _look_in(metric: str | None, counted: int) -> str:
    """What to read before a ruling, when this page cannot show what there is to choose between."""
    about = W(metric) if metric else "this figure"
    return f"Read them first: look up {about} in the ontology, where the certified definitions are kept." if counted > 1 else f"Look up {about} in the ontology first, and ask the teams what each of them counts: there is nothing here yet to choose between."


def _definitions(platform, question: str | None, found: list[dict]) -> list[dict]:
    """The certified definitions side by side: what the catalog says of each now, else what the agents wrote down at the time. The figure of each
    is the one an agent worked out for the latest case: `found` is in the order of time."""
    values = {}
    for f in found:
        v = f["value"] or {}
        values[v.get("definition")] = {**values.get(v.get("definition"), {}), **{k: x for k, x in v.items() if x is not None}}
    try:
        known = {d.id: d for d in platform.definitions(question) or []} if question else {}
    except Exception:       # a catalog that does not answer leaves what the agents wrote
        known = {}
    out = []
    for i in dict.fromkeys([*known, *filter(None, values)]):
        d, v = known.get(i), values.get(i) or {}
        out.append({"id": i, **{k: getattr(d, k, None) or v.get(k) for k in ("source", "measure", "aggregate", "owner")}, "is_default": bool(getattr(d, "is_default", v.get("is_default"))), "value": v.get("value")})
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
    asked = {x["subject"] for x in privacy.asked_in(store, who)}            # the case remembers who asked after the question is gone
    for c in cases:
        if own & set(c["turn_ids"] or []) or c["case_id"] in asked:          # nobody rules on their own complaint
            duties.check(store, "case.rule", c["case_id"], user["email"], base)
    subject = f"metric:{metric}"
    pid = precedents.record_ruling(store, metric, domain, privacy.staff_text(store, subject, user["email"], decision), user["email"], privacy.staff_text(store, subject, user["email"], reason),
                                   _date(effective_from), _date(expires_at), seen=privacy.Gate(store, {}, base.setting("privacy.min_group_size")).view())
    return waiting(store, base, pid, user)


def end(store, user: dict, precedent_id: str, reason: str) -> dict:
    privacy.reason_given(reason)
    precedents.in_force_or_refuse(store, precedent_id)
    over = precedents.end(store, precedent_id, user["email"], privacy.staff_text(store, f"ruling:{precedent_id}", user["email"], reason))
    holds = (precedents.on_question(store, over["pattern_key"]) if over["scope"] != "metric" else None) or precedents.in_force(store, over["metric"], over["domain"])
    return {"ended": precedent_id, "sentence": "Ended. " + (f"Another ruling applies from now on: {holds['decision']}" if holds else "No ruling is left on this, so a new dispute about it goes to a person.")}


def waiting(store, base, pid: str, user: dict) -> dict:
    """What to tell the person who has just made a ruling."""
    made = next(p for p in store.select("proposals", {"kind": "metric_ruling", "state": "proposed"}, order="created_at desc") if (p["change"] or {}).get("precedent_id") == pid)
    duties.asked_by_admin(store, made["proposal_id"], user)
    return {"state": "waiting", "precedent_id": pid, "proposal_id": made["proposal_id"], "sentence": f"{'An admin has' if not duties.two_person(base) else 'Another admin has' if 'admin' in user['roles'] else 'Two admins have'} to approve it before it decides anything."}


def _date(text: str | None) -> str | None:
    if not text:
        return None
    try:
        return util.iso(text)
    except ValueError:
        raise ValueError("a date is written like 2027-01-31") from None
