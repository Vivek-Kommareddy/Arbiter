"""The evaluation harness: no change to how verdicts are reached ships without a scorecard.

**The labelled set.** Every case whose cause a person confirmed (or a fix
proved in use) is frozen: its label and the findings the agents posted at the
time. In the simulator, the invented data's answer key is frozen too. The set
only grows, and a frozen item never changes unless a person changes its label.

**A run.** The fixed rules are replayed over the frozen findings, with the
candidate change applied (a different threshold, a different rule file). No
agent runs, nothing is asked again, so a run costs nothing and is repeatable.

**The scorecard.**
  * verdict accuracy and cause accuracy (the sub-cause counts)
  * escaped errors: wrong verdicts that would NOT have gone to a person.
    This is the number that matters most, because nobody catches these.
  * review rate: the share of cases sent to a person. The price of safety.
  * precision and recall per verdict, and their macro average
  * calibration error: stated confidence against how often it was right

**The gate.** A candidate passes if, against the last accepted run, accuracy
does not fall by more than two points and escaped errors do not rise. A
proposal that fails cannot be approved.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from core import learning, reasoning, util
from core.log import activity, setting
from rules import engine, precedents

MIN_ITEMS = 8
TOLERANCE = 0.02


def freeze(store, cfg) -> dict:
    """Add newly confirmed cases to the labelled set. Safe to run again."""
    have = {i["item_id"]: i for i in store.select("eval_set", columns=["item_id", "label"])}
    answer_key = (setting(store, "sim.expected", {}) or {}) if cfg.sim else {}
    rows, changed = [], 0
    for case in store.select("cases"):
        if case["planted"] or case["state"] in ("open", "enrich", "investigate"):
            continue
        truth = learning.truth_for(store, case)
        label, source = (truth[0], truth[1]) if truth else (None, None)
        if label is None and case["turn_id"] in answer_key:
            e = answer_key[case["turn_id"]]
            label, source = reasoning.hypothesis_of(e["verdict"], e.get("sub_cause")), "answer_key"
        if label is None or (case["case_id"] in have and have[case["case_id"]]["label"] == label):
            continue
        findings = [{k: f[k] for k in ("agent", "claim", "value", "confidence")} for f in store.select("findings", {"case_id": case["case_id"]}, order="created_at asc")]
        if not findings:
            continue
        changed += case["case_id"] in have
        rows.append({"item_id": case["case_id"], "case_id": case["case_id"], "label": label, "source": source, "findings": findings,
                     "precedents": [p for p in precedents.for_case(store, case) if p.get("binding")], "domain": case["domain"], "frozen_at": util.iso()})
    store.upsert_many("eval_set", rows)
    return {"added": len(rows) - changed, "relabelled": changed, "size": store.count("eval_set")}


def score(items: list[dict], rules: dict | None = None, threshold: float = 0.7) -> dict:
    """Replay the rules over frozen findings and score the result against the labels."""
    n = len(items)
    right = cause_right = escaped = reviewed = 0
    tp, fp, fn = Counter(), Counter(), Counter()
    bins: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    wrong = []
    for it in items:
        v = engine.decide(it["findings"], rules, precedents=it.get("precedents") or [], review_threshold=threshold)
        want_v = reasoning.verdict_of(it["label"])[0]
        got_h = reasoning.hypothesis_of(v["verdict"], v["sub_cause"])
        ok = v["verdict"] == want_v
        right += ok
        cause_right += got_h == it["label"] or (ok and want_v != "ai_wrong")
        reviewed += bool(v["needs_review"])
        if not ok and not v["needs_review"]:
            escaped += 1
        if not ok:
            wrong.append({"case_id": it["case_id"], "label": it["label"], "got": got_h, "confidence": v["confidence"], "reviewed": bool(v["needs_review"])})
        (tp if ok else fp)[v["verdict"]] += 1
        if not ok:
            fn[want_v] += 1
        b = bins[min(9, int(v["confidence"] * 10))]
        b[0] += ok
        b[1] += 1
    classes = sorted(set(tp) | set(fp) | set(fn))
    per = {}
    for c in classes:
        p = tp[c] / (tp[c] + fp[c]) if tp[c] + fp[c] else None
        r = tp[c] / (tp[c] + fn[c]) if tp[c] + fn[c] else None
        per[c] = {"precision": None if p is None else round(p, 3), "recall": None if r is None else round(r, 3),
                  "f1": round(2 * p * r / (p + r), 3) if p and r else 0.0, "support": tp[c] + fn[c]}
    ece = sum(abs(hit / m - (k + 0.5) / 10) * m for k, (hit, m) in bins.items()) / n if n else None
    return {"n": n, "accuracy": round(right / n, 4) if n else None, "cause_accuracy": round(cause_right / n, 4) if n else None,
            "escaped": escaped, "escaped_rate": round(escaped / n, 4) if n else None, "review_rate": round(reviewed / n, 4) if n else None,
            "macro_f1": round(sum(v["f1"] for v in per.values()) / len(per), 4) if per else None, "calibration_error": None if ece is None else round(ece, 4),
            "per_verdict": per, "wrong": wrong[:25]}


def baseline(store) -> dict | None:
    rows = [r for r in store.select("eval_runs", {"subject": "current"}, order="time desc", limit=20) if r["passed"]]
    return rows[0]["metrics"] if rows else None


def run(store, cfg, label: str, subject: str = "current", rules: dict | None = None, threshold: float | None = None, by: str = "evals", save: bool = True) -> dict:
    """Score a candidate (or the current setup) and compare it with the last accepted run."""
    items = store.select("eval_set")
    threshold = cfg.threshold("review_confidence", 0.7) if threshold is None else threshold
    extra = setting(store, "rules.always_review", []) or []
    rules = rules or engine.load_rules()
    if extra:
        rules = {**rules, "always_review": list(rules.get("always_review", [])) + [rules["rules"][r]["verdict"] for r in extra if r in rules.get("rules", {})]}
    m, base = score(items, rules, threshold), baseline(store)
    reasons = []
    if m["n"] < MIN_ITEMS:
        passed = True
        reasons.append(f"only {m['n']} labelled cases: too few to judge, so nothing is blocked yet")
    else:
        passed = True
        if base and base["n"] >= MIN_ITEMS:
            if m["accuracy"] < base["accuracy"] - TOLERANCE:
                passed = False
                reasons.append(f"verdict accuracy falls from {base['accuracy']:.0%} to {m['accuracy']:.0%}")
            if m["escaped"] > base["escaped"]:
                passed = False
                reasons.append(f"escaped errors rise from {base['escaped']} to {m['escaped']}")
        if passed:
            reasons.append("no worse than the last accepted run" if base else "first run: this becomes the baseline")
    out = {"run_id": util.new_id("evl"), "label": label, "subject": subject, "candidate": {"review_confidence": threshold, "rules_version": rules.get("version")},
           "metrics": m, "baseline": {k: base[k] for k in ("n", "accuracy", "cause_accuracy", "escaped", "review_rate")} if base else None,
           "passed": passed, "reasons": reasons, "by": by, "time": util.iso()}
    if save:
        store.insert("eval_runs", out)
        activity(store, by, "eval.run", out["run_id"], {"subject": subject, "passed": passed, "accuracy": m["accuracy"], "escaped": m["escaped"], "n": m["n"]})
    return out


def nightly(store, cfg) -> dict:
    """Freeze what was confirmed today, then score the current setup. A failure raises an alert."""
    from core import approvals
    frozen = freeze(store, cfg)
    result = run(store, cfg, "Nightly check of the current rules", "current", by="evals")
    if not result["passed"]:
        approvals.alert(store, "eval_regression", "The nightly evaluation is worse than the last accepted run: " + "; ".join(result["reasons"]) + ".", result["run_id"])
    return {"set": frozen, "passed": result["passed"], "accuracy": result["metrics"]["accuracy"], "escaped": result["metrics"]["escaped"], "reasons": result["reasons"]}
