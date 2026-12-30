"""The platform, simulated over the invented world. Used by tests and the local demo."""
from __future__ import annotations

from core import util
from core.log import setting, set_setting
from core.platform import Answer, Health, Platform, QuestionContext, Variant, Verified
from fixtures import world as W

PROVABLE = {"ontology_page", "agent_instruction", "clarification_rule"}


class SimPlatform(Platform):
    name = "sim"

    def __init__(self, cfg, store):
        super().__init__(cfg, store)
        self._runs = 0

    def _fixed(self) -> set:
        return set(setting(self.store, "sim.fixed", []) or [])

    @staticmethod
    def _defect_of(question: str, sub_cause: str | None) -> str | None:
        did = W.defect_for(W.parse(question), "marketing" if "prescription" in question.lower() else None)
        return did if did and W.DEFECTS[did]["sub_cause"] == sub_cause else None

    def ask(self, question, identity=None, candidate_fix=None) -> Answer:
        self._runs += 1
        identity = identity or {}
        fixed = self._fixed()
        if candidate_fix:
            did = self._defect_of(candidate_fix.get("question", ""), candidate_fix.get("sub_cause"))
            if did:
                fixed = fixed | {did}
        flip = W.stable(question, identity.get("name"), self._runs) < 0.08
        a = W.genie_answer(question, identity.get("team"), identity.get("lacks", ()), fixed, flip)
        return Answer(a["text"], a["value"], a["cited"], a["agent"], a["status"], a["error"], a["clarifying"],
                      self.cfg.get("budget.cost_per_rerun", 0.05))

    def verify(self, question, at=None) -> Verified:
        v = W.certified_value(question)
        cost = self.cfg.get("budget.cost_per_verification", 0.1)
        return Verified(v, "sim", None if v is not None else "no_route", cost)

    def describe(self, question) -> QuestionContext:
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
        return QuestionContext(m, asset["domain"], asset["owner"], False, spec["page"], spec.get("definitions", 1), vs)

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

    def test_identities(self, assets):
        return [{"name": f"sim-without-{a.split('.')[-1].replace('agent:', '')}", "lacks": [a]} for a in assets]

    def send(self, fix, case) -> dict:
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
