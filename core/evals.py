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
from core import approvals
from rules import engine, precedents

MIN_ITEMS = 8
TOLERANCE = 0.02
UNSOLVED_MAX, UNSOLVED_MIN = 0.08, 3      # share and count of labelled cases never decided correctly that fail the night
REVIEW_TOLERANCE = 0.15     # a candidate that sends this much more of the set to a person says so in its result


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
        # Only rulings that existed before this case was decided. A precedent made from the case itself, or
        # later from the same pattern, would hand the replay its own answer.
        decided = ((approvals.current_verdict(store, case["case_id"]) or {}).get("created_at")) or ""
        binding = [p for p in precedents.for_case(store, case) if p.get("binding") and (p.get("decided_at") or "") < decided
                   and case["case_id"] not in (p.get("cases") or [])]
        rows.append({"item_id": case["case_id"], "case_id": case["case_id"], "label": label, "source": source, "findings": findings,
                     "precedents": binding, "domain": case["domain"], "frozen_at": util.iso()})
    store.upsert_many("eval_set", rows)
    return {"added": len(rows) - changed, "relabelled": changed, "size": store.count("eval_set")}


def score(items: list[dict], rules: dict | None = None, threshold: float = 0.7, review_rules: list[str] | None = None) -> dict:
    """Replay the rules over frozen findings and score the result against the labels.

    `review_rules` are rule names under standing review, applied exactly as the pipeline applies them."""
    held = set(review_rules or [])
    n = len(items)
    right = cause_right = escaped = reviewed = 0
    tp, fp, fn = Counter(), Counter(), Counter()
    bins: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    wrong, right_ids, escaped_ids = [], [], []
    for it in items:
        v = engine.decide(it["findings"], rules, precedents=it.get("precedents") or [], review_threshold=threshold)
        if v["rule"] in held:
            v = {**v, "needs_review": True}
        want_v = reasoning.verdict_of(it["label"])[0]
        got_h = reasoning.hypothesis_of(v["verdict"], v["sub_cause"])
        ok = v["verdict"] == want_v
        right += ok
        cause_right += got_h == it["label"] or (ok and want_v != "ai_wrong")
        reviewed += bool(v["needs_review"])
        if ok:
            right_ids.append(it["item_id"])
        if not ok and not v["needs_review"]:
            escaped += 1
            escaped_ids.append(it["item_id"])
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
            "per_verdict": per, "wrong": wrong[:25], "right_ids": right_ids, "escaped_ids": escaped_ids, "ids": [it["item_id"] for it in items],
            "labels": {it["item_id"]: it["label"] for it in items}}


def baseline(store, items: list[dict] | None = None) -> dict | None:
    """The reference for the nightly check: the best accepted run of the last thirty, so the bar cannot creep
    down two points at a time, and a string of failed runs never becomes the new normal."""
    rows = store.select("eval_runs", {"subject": "current", "passed": True}, order="time desc", limit=30)
    rows = [r["metrics"] for r in rows if (r["metrics"] or {}).get("n", 0) >= MIN_ITEMS]
    if not rows:
        return None
    best = max(rows, key=lambda m: (m["accuracy"], -(m.get("escaped_rate") or 0)))
    # Case by case: which cases any accepted run got right, and which it kept from skipping review. Tonight is
    # judged on those same cases, so a newly labelled hard case lowers the score shown without failing the night.
    was_right, was_safe = set(), set()
    now = {it["item_id"]: it["label"] for it in items or []}
    for m in rows:
        # A case whose label a person has since changed is a different question: the old result says nothing about it.
        same = {i for i in (m.get("ids") or []) if items is None or now.get(i) == (m.get("labels") or {}).get(i, now.get(i))}
        was_right |= set(m.get("right_ids") or []) & same
        was_safe |= same - set(m.get("escaped_ids") or [])
    return {**best, "escaped_rate": min((m.get("escaped_rate") or 0) for m in rows), "was_right": was_right, "was_safe": was_safe}


def current_setup(store, cfg) -> tuple[dict, float, list[str]]:
    return engine.active_rules(store), cfg.threshold("review_confidence", 0.7), list(setting(store, "rules.always_review", []) or [])


def run(store, cfg, label: str, subject: str = "current", rules: dict | None = None, threshold: float | None = None, by: str = "evals",
        save: bool = True, review_rules: list[str] | None = None) -> dict:
    """Score the current setup, or a candidate change to it, on the labelled set.

    A candidate (any subject but `current`) is compared with the current setup scored in the same call on the
    same cases, so the comparison is like for like. The current setup is compared with its own best recent run.
    """
    items = store.select("eval_set")
    now_rules, now_threshold, now_review = current_setup(store, cfg)
    candidate = subject != "current"
    use_rules, use_threshold = rules or now_rules, now_threshold if threshold is None else threshold
    use_review = now_review if review_rules is None else list(review_rules)
    m = score(items, use_rules, use_threshold, use_review)
    base = score(items, now_rules, now_threshold, now_review) if candidate else baseline(store, items)
    reasons, passed = [], True
    if m["n"] < MIN_ITEMS:
        reasons.append(f"only {m['n']} labelled cases: too few to judge, so nothing is blocked yet")
    elif base and base["n"] >= MIN_ITEMS and not candidate and base.get("was_right"):
        lost = sorted(base["was_right"] & (set(m["ids"]) - set(m["right_ids"])))
        loose = sorted(base["was_safe"] & set(m["escaped_ids"]))
        shared = len(base["was_right"] & set(m["ids"])) or 1
        if len(lost) / shared > TOLERANCE:
            passed = False
            reasons.append(f"{len(lost)} of {shared} cases that an accepted run got right are now wrong")
        if loose:
            passed = False
            reasons.append(f"{len(loose)} wrong verdict(s) that used to go to a person now skip review")
        # Cases no accepted run ever got right: newly labelled, or relabelled by a person. One hard case is a note.
        # Many of them means people keep proving the rules wrong, and that stays red until the rules are fixed.
        never = set(m["ids"]) - base["was_right"] - set(m["right_ids"])
        new, slipping = len(never), len(never & set(m["escaped_ids"]))
        if passed:
            reasons.append("no worse than accepted runs on the same cases" + (f"; note: {new} case(s) the rules have never got right" if new else "")
                           + (f", {slipping} of them with a wrong verdict that skips review" if slipping else ""))
        m["never_right"], m["never_right_skipping_review"] = new, slipping
        m["regressed"] = lost[:25]
    elif base and base["n"] >= MIN_ITEMS:
        against = "the current rules on the same cases" if candidate else "the best recent run"
        if m["accuracy"] < base["accuracy"] - TOLERANCE:
            passed = False
            reasons.append(f"verdict accuracy falls from {base['accuracy']:.0%} to {m['accuracy']:.0%} against {against}")
        if (m["escaped_rate"] or 0) > (base.get("escaped_rate") or 0) + 1e-9:
            passed = False
            reasons.append(f"wrong verdicts that skip review rise from {(base.get('escaped_rate') or 0):.1%} to {m['escaped_rate']:.1%} of cases")
        if candidate:
            # Case by case as well as in total: trading two fixed cases for two broken ones is not "no worse".
            loose = sorted(set(m["escaped_ids"]) - set(base["escaped_ids"]))
            if loose:
                passed = False
                reasons.append(f"{len(loose)} case(s) would get a wrong verdict that skips review and does not today")
        if passed:
            reasons.append(f"no worse than {against}")
        if candidate and (m["review_rate"] or 0) > (base.get("review_rate") or 0) + REVIEW_TOLERANCE:
            # Not a reason to refuse: it is safe. But the person approving must see what it costs.
            reasons.append(f"note: cases sent to a person rise from {(base.get('review_rate') or 0):.0%} to {m['review_rate']:.0%}")
    else:
        reasons.append("first run: this becomes the baseline")
    if not candidate and m["n"] >= MIN_ITEMS:
        # A standing measure, the same on the first night as on every other: how much of what people have
        # labelled the rules get wrong at all. It is about the rules, not about last night.
        wrong_now = m["n"] - len(m["right_ids"])
        if wrong_now >= UNSOLVED_MIN and wrong_now / m["n"] > UNSOLVED_MAX:
            passed = False
            reasons.append(f"the rules decide {wrong_now} of {m['n']} labelled cases wrongly ({wrong_now / m['n']:.0%}, limit {UNSOLVED_MAX:.0%}): the rules need work")
    out = {"run_id": util.new_id("evl"), "label": label, "subject": subject,
           "candidate": {"review_confidence": use_threshold, "rules_version": use_rules.get("version"), "always_review": use_review},
           "metrics": m, "baseline": {k: base.get(k) for k in ("n", "accuracy", "cause_accuracy", "escaped", "escaped_rate", "review_rate")} if base else None,
           "passed": passed, "reasons": reasons, "by": by, "time": util.iso()}
    if save:
        store.insert("eval_runs", out)
        activity(store, by, "eval.run", out["run_id"], {"subject": subject, "passed": passed, "accuracy": m["accuracy"], "escaped": m["escaped"], "n": m["n"]})
    return out


def nightly(store, cfg) -> dict:
    """Freeze what was confirmed today, then score the current setup. A failure raises an alert."""
    frozen = freeze(store, cfg)
    result = run(store, cfg, "Nightly check of the current rules", "current", by="evals")
    if not result["passed"]:
        approvals.alert(store, "eval_regression", "The nightly evaluation did not pass: " + "; ".join(result["reasons"]) + ".", result["run_id"])
    return {"set": frozen, "passed": result["passed"], "accuracy": result["metrics"]["accuracy"], "escaped": result["metrics"]["escaped"], "reasons": result["reasons"]}
