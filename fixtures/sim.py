"""The platform, simulated over the invented world. Used by tests and the local demo."""
from __future__ import annotations

import dataclasses
from collections import Counter

from core import periods, util
from core.log import setting, set_setting
from core.platform import Answer, CertifiedRoute, Definition, Health, Platform, QuestionContext, Variant, Verified, Visibility
from fixtures import world as W

MEMBERS, LINES = "main.members.enrollment", "main.finance.revenue_lines"        # a lookup the claims tables may join, and the table under the revenue view
PROVABLE = {"ontology_page", "agent_instruction", "clarification_rule"}


class SimPlatform(Platform):
    name = "sim"

    def __init__(self, cfg, store):
        super().__init__(cfg, store)
        self._runs, self._asked = 0, Counter()

    def _fixed(self) -> set:
        return set(setting(self.store, "sim.fixed", []) or [])

    @staticmethod
    def _defect_of(question: str, sub_cause: str | None) -> str | None:
        did = W.defect_for(W.parse(question), "marketing" if "prescription" in question.lower() else None)
        return did if did and W.DEFECTS[did]["sub_cause"] == sub_cause else None

    def _takes(self, low: float, high: float, *key) -> None:
        """While the demo history plays, simulated work takes simulated time (core/util.py advance)."""
        util.advance(low + (high - low) * W.stable("latency", self._runs, *key))

    def ask(self, question, identity=None, candidate_fix=None) -> Answer:
        self._runs += 1
        self._takes(3.5, 11.0, question)
        identity = identity or {}
        fixed = self._fixed()
        if candidate_fix:
            did = self._defect_of(candidate_fix.get("question", ""), candidate_fix.get("sub_cause"))
            if did:
                fixed = fixed | {did}
        who = identity.get("name")
        self._asked[question, who] += 1       # the n-th time this person asks it, whatever was asked in between: cases are worked in an order of their own
        flip = W.stable(question, who, self._asked[question, who]) < 0.08
        a = W.genie_answer(question, identity.get("team"), identity.get("lacks", ()), fixed, flip)
        return Answer(a["text"], a["value"], a["cited"], a["agent"], a["status"], a["error"], a["clarifying"],
                      self.cfg.get("budget.cost_per_rerun", 0.05))

    def verify(self, question, at=None, asked=None) -> Verified:
        self._takes(24.0, 75.0, question)
        v = W.certified_value(question)
        cost = self.cfg.get("budget.cost_per_verification", 0.1)
        return Verified(v, "sim", None if v is not None else "no_route", cost)

    def certified_route(self, question, at=None) -> CertifiedRoute | None:
        """The whole route, as the invented agents write their SQL (fixtures/world.py, sql_for). Where no page defines the metric
        nobody has said what to measure, and the route says so: else the SQL would follow it exactly and still give another figure."""
        r = W.certified_route(question)
        if r is None:
            return None
        spec, segment = W.METRICS[r["measure"]], r["segment"]
        how = "avg" if spec["unit"] == "%" or spec.get("rate") else "max" if spec.get("stock") else "sum"
        route = CertifiedRoute(r["source"], r["measure"], how, periods.window(r["window"], at or util.iso()), {"segment": segment} if segment else {}, segment, r["agent"],
                               [{"table": MEMBERS, "keys": ["member_id"], "on": ["member_id"], "kind": "left", "optional": True}] if r["source"].startswith("main.claims.") else [],
                               {MEMBERS: ["member_id"]}, "sim", [] if r["agent"] else ["agent"], "period")
        if not spec["page"]:
            route.measure, route.aggregate, route.unknown = None, None, [*route.unknown, "measure"]
        if W.ASSETS[route.source]["type"] == "metric_view":
            route.base, route.on_base = LINES, dataclasses.replace(route, source=LINES)
        return route

    def describe(self, question) -> QuestionContext:
        self._takes(0.3, 1.2, question)
        p = W.parse(question)
        m = p["metric"]
        if m is None:
            return QuestionContext()
        if m == "?revenue":
            spec = W.METRICS["net_revenue"]
            return QuestionContext("revenue", "revenue", "finance", True, True, 1,
                                   [Variant("rewording", f"Show me revenue for {W.WINDOWS[p['window']][0]}"),
                                    Variant("rewording", f"How much revenue did we make {W.WINDOWS[p['window']][0]}?"),
                                    Variant("neighbor_metric", W.phrase("net_revenue", p["window"])),
                                    Variant("neighbor_metric", W.phrase("gross_revenue", p["window"]))])
        spec = W.METRICS[m]
        vs = [Variant("rewording", W.phrase(m, p["window"], p["segment"], t)) for t in (1, 2, 3)]
        vs += [Variant("time_window", W.phrase(m, w, p["segment"])) for w in W.WINDOWS if w != p["window"]]
        segs = [s for s in spec["seg"] if s != p["segment"]]
        if p["segment"]:
            vs.append(Variant("segment", W.phrase(m, p["window"], None)))
        vs += [Variant("segment", W.phrase(m, p["window"], s)) for s in segs[:3]]
        vs += [Variant("neighbor_metric", W.phrase(n, p["window"], p["segment"] if p["segment"] in W.METRICS[n]["seg"] else None)) for n in spec["near"]]
        vs += [Variant("time_window", W.phrase(m, w, s)) for w in ("last_quarter", "last_year") for s in segs[:2] if w != p["window"]]
        asset = W.ASSETS[spec["source"]]
        return QuestionContext(m, asset["domain"], asset["owner"], False, spec["page"], spec.get("definitions", 1), vs,
                               source=spec["source"], measure=m, window=p["window"], segment=p["segment"], agent=spec["agent"])

    def definitions(self, question) -> list[Definition]:
        """Two for the metric people disagree on. Every other metric has one, and nobody asks for it here."""
        metric = W.parse(question)["metric"]
        return [Definition(name, *about, k == 0) for k, (name, about) in enumerate(W.TWO_WAYS.items())] if metric == W.CONTESTED else []

    def recompute(self, spec, at=None) -> Verified:
        """Arbiter's own query, for the two definitions above: the same rows, summed up in two ways."""
        about = next((a for a in W.TWO_WAYS.values() if (a[0], a[1]) == (spec.source, spec.measure)), None)
        window = next((w for w in W.WINDOWS if spec.window and periods.window(w, spec.window.end.isoformat() + "T12:00:00.000Z") == spec.window), None)
        if about is None or window is None:
            return super().recompute(spec, at)
        whole = W.true_value(W.CONTESTED, window, spec.filters.get("segment"))
        return Verified(whole if about[1] == W.CONTESTED else round(whole * W.OTHER_WAY, 1), "sim", None, 0.02)

    def complete(self, prompt: str, endpoint: str | None = None) -> str | None:
        """A stand-in for a hosted model: deterministic, and shaped like a real reply (JSON inside prose)."""
        import json as _json
        self._takes(1.8, 6.5, len(prompt))
        attack = setting(self.store, "sim.model_attack", None)
        if attack:
            return _json.dumps(attack) if not isinstance(attack, str) else attack
        data = {}
        if "\nDATA (" in prompt:
            try:
                data = _json.loads(prompt[prompt.index("{", prompt.rindex("\nDATA (")):])
            except ValueError:
                data = {}
        if "You are a judge" in prompt:
            from core import util as _util
            same = _util.same_number(_util.extract_number(str(data.get("ANSWER") or "")), data.get("EXPECTED"), float(data.get("TOLERANCE") or 0.02))
            return _json.dumps({"states_value": "unsure" if same is None else "yes" if same else "no", "note": "Compared the stated figure with the expected one."})
        if "reviewer's brief" in prompt:
            top = (data.get("belief") or [["no_fault", 0]])[0]
            held = data.get("hold") or []
            words = str(top[0]).replace("ai_wrong:", "the AI being wrong, sub-cause ").replace("_", " ")
            return _json.dumps({"summary": f"The evidence points to {words} at about {round(float(top[1]) * 100)}%. "
                                           f"It rests on {len(data.get('claims') or [])} typed findings and leaves {data.get('entropy', 0)} bits of uncertainty. "
                                           + ("It is held for a person because: " + ", ".join(h.replace('_', ' ') for h in held) + "." if held else "Nothing on the board contradicts it, so the rules decide."),
                                "risk": "high" if held else "low"})
        probes = {"ai_wrong:wrong_time_window": "compare_window", "ai_wrong:wrong_metric_definition": "compare_neighbor", "ai_wrong:wrong_source": "compare_neighbor",
                  "ai_wrong:missing_knowledge": "definition_lookup", "ai_wrong:should_have_asked": "definition_lookup", "ai_wrong:wrong_agent": "recompute",
                  "data_wrong": "lineage_freshness", "belief_wrong": "rating_review", "org_disagrees": "definition_lookup"}
        picks = [h for h, _ in (data.get("belief") or []) if h in probes][:3]
        return "Here is my analysis.\n" + _json.dumps({"hypotheses": [
            {"hypothesis": h, "probe": probes[h], "rationale": f"Ranked {i + 1}: the findings so far leave {h.split(':')[-1].replace('_', ' ')} open, and this probe separates it from the alternatives."}
            for i, h in enumerate(picks)]})

    def asset_health(self, asset, at=None) -> Health:
        a = W.ASSETS.get(asset)
        if not a:
            return Health()
        if a["type"] == "agent":
            return Health(True, True, None, True, None, "agent", a["owner"], a["domain"])
        grace = self.cfg.threshold("freshness_grace", 1.5)
        changed = None
        if asset == W.CHANGED_ASSET and at:
            gap = (util.parse_ts(at) - (util.now() - _hours(W.CHANGED_HOURS_AGO))).total_seconds() / 3600
            changed = gap if gap >= 0 else None
        return Health(True, a["age_h"] <= a["every_h"] * grace, float(a["age_h"]), True, changed, a["type"], a["owner"], a["domain"])

    def visibility(self, assets) -> list[Visibility]:
        """No table of this company hides rows from anybody, and its catalog says so."""
        return [Visibility(a, None, "no", True) if W.ASSETS.get(a, {}).get("type") not in (None, "agent") else Visibility(a) for a in assets]

    def test_identities(self, assets):
        return [{"name": f"sim-without-{a.split('.')[-1].replace('agent:', '')}", "lacks": [a]} for a in assets]

    def send(self, fix, case) -> dict:
        self._takes(0.8, 3.0, fix["fix_id"])
        ref = f"sim:{fix['type']}:{fix['fix_id']}"
        if fix["type"] in PROVABLE:
            turn = self.store.get("turns", case["turn_id"]) or {}
            did = self._defect_of(turn.get("question", ""), case.get("sub_cause"))
            if did:
                set_setting(self.store, "sim.fixed", sorted(self._fixed() | {did}), "sim")
            return {"ref": ref, "undo": {"defect": did}}
        return {"ref": ref, "undo": {}}

    def undo(self, fix) -> bool:
        did = (fix.get("undo") or {}).get("defect")
        if did:
            set_setting(self.store, "sim.fixed", sorted(self._fixed() - {did}), "sim")
        return True

    def pulse(self) -> dict:
        return {k: {"ok": True, "detail": "simulated"} for k in
                ("trace_table", "annotations_table", "audit_logs", "genie_one_mcp", "verifier", "ontology", "warehouse")}


def _hours(h):
    from datetime import timedelta
    return timedelta(hours=h)
