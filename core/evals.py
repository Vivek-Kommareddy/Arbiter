"""The evaluation harness: no change to how verdicts are reached ships without a scorecard.

**The labelled set.** Every case whose cause a person ruled on is frozen: its label and the findings the agents posted
at the time. In the simulator, the invented data's answer key is frozen too. A frozen item changes only when a person
changes the label, and leaves the set when the ruling is taken back.

**A run.** The fixed rules are replayed over the frozen findings, with the candidate change applied (a different
threshold, a different rule set). No agent runs, nothing is asked again, so a run costs nothing and is repeatable.

**The scorecard.** Every share comes with the range it may lie in: a few dozen labels cannot show that errors are rare.
  * verdict accuracy and cause accuracy (the sub-cause counts), and the same for the decided cases alone, with how
    many were decided: "we do not know" is counted as an answer only where nobody was at fault
  * escaped errors: wrong verdicts that would NOT have gone to a person.
    This is the number that matters most, because nobody catches these.
  * review rate: the share of cases sent to a person. The price of safety.
  * precision and recall per verdict, and their macro average
  * calibration error: stated confidence against how often it was right

**The gate on a change.** It is compared with the current setup, case by case. It fails when a case would get a wrong
verdict that skips review and does not today, or when accuracy falls. It passes when the labels show, with 95%
confidence, that new escapes stay under the limit. When there are too few labels to show that, it does not pass: the
result says how many more are needed. A change that can only send more cases to a person needs no labels.

**The nightly check of the current rules** looks for a regression, and says beside it how many labels are missing.

**The evidence replay** covers what the frozen findings cannot: it runs the free agents again on the stored turns, so an
agent that starts to misread shows up here.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from board.schema import CORE_SUB_CAUSES, active_sub_causes
from core import approvals, learning, privacy, reasoning, stats, util
from core.log import activity, setting
from rules import engine, precedents

MIN_ITEMS = 8
KEPT = ("agent", "claim", "value", "confidence", "agent_version")      # what is frozen of a finding
TOLERANCE = 0.02
UNSOLVED_MAX, UNSOLVED_MIN = 0.08, 3      # share and count of labelled cases never decided correctly that fail the night
ESCAPE_LIMIT = 0.05         # new wrong verdicts that skip review: a change must be shown to stay under this (thresholds.escape_limit)
LEFT_OUT = "the figures here leave out cases few people asked about: with them the run did not pass"
REVIEW_TOLERANCE = 0.15     # a candidate that sends this much more of the set to a person says so in its result


def freeze(store, cfg) -> dict:
    """Add newly confirmed cases to the labelled set. Safe to run again."""
    have = {i["item_id"]: i for i in store.select("eval_set", columns=["item_id", "label"])}
    answer_key = (setting(store, "sim.expected", {}) or {}) if cfg.sim else {}
    rows, changed, removed = [], 0, 0
    for case in store.select("cases"):
        if case["planted"] or case["state"] in ("open", "enrich", "investigate"):
            continue
        state, label = learning.ruling(store, case, approvals.current_verdict(store, case["case_id"]))
        source = "reviewer" if label else None
        if state == "undetermined" and case["turn_id"] not in answer_key and case["case_id"] in have:
            store.delete("eval_set", {"item_id": case["case_id"]})
            removed += 1
        if label is None and case["turn_id"] in answer_key:
            e = answer_key[case["turn_id"]]
            label, source = reasoning.hypothesis_of(e["verdict"], e.get("sub_cause")), "answer_key"
        if label is None or (case["case_id"] in have and have[case["case_id"]]["label"] == label):
            continue
        findings = [{k: f[k] for k in KEPT} for f in learning.posted(store, case)]     # the frozen ones, once the case's own have begun to expire
        if not findings:
            continue
        changed += case["case_id"] in have
        # Only rulings that existed before this case was decided. A precedent made from the case itself, or
        # later from the same pattern, would hand the replay its own answer.
        decided = ((approvals.current_verdict(store, case["case_id"]) or {}).get("created_at")) or ""
        binding = [p for p in precedents.for_case(store, case) if p.get("binding") and (p.get("decided_at") or "") < decided
                   and case["case_id"] not in (p.get("cases") or [])]
        rows.append({"item_id": case["case_id"], "case_id": case["case_id"], "label": label, "source": source, "findings": findings,
                     "precedents": binding, "domain": case["domain"], "frozen_at": util.iso(), "strength": source, "causes": [label]})
    store.upsert_many("eval_set", rows)
    return {"added": len(rows) - changed, "relabelled": changed, "removed": removed, "size": store.count("eval_set")}


def score(items: list[dict], rules: dict | None = None, threshold: float = 0.7, review_rules: list[str] | None = None, sub_causes: list[str] | None = None,
          ruling: dict | None = None) -> dict:
    """Replay the rules over frozen findings and score the result against the labels.

    `review_rules` are rule names under standing review, applied exactly as the pipeline applies them. So are sub-causes
    outside `sub_causes`, when given. `ruling` is a decision on a metric that would bind the disputes about it."""
    held = set(review_rules or [])
    n = len(items)
    right = cause_right = escaped = reviewed = 0
    tp, fp, fn = Counter(), Counter(), Counter()
    bins: dict[int, list] = defaultdict(lambda: [0, 0, 0.0])
    wrong, right_ids, escaped_ids, decided_as = [], [], [], {}
    decided = decided_right = 0
    for it in items:
        v = engine.decide(it["findings"], rules, precedents=it.get("precedents") or [], review_threshold=threshold)
        if ruling and v["verdict"] == "org_disagrees" and it["item_id"] in ruling["applies_to"]:
            v = engine.decide(it["findings"], rules, precedents=[ruling], review_threshold=threshold)
        if v["rule"] in held or (sub_causes is not None and v["sub_cause"] and v["sub_cause"] not in sub_causes):
            v = {**v, "needs_review": True}
        want_v = reasoning.verdict_of(it["label"])[0]
        got_h = reasoning.said_by_rules(v["verdict"], v["sub_cause"])
        ok = v["verdict"] == want_v
        right += ok
        cause_right += got_h == it["label"] or (ok and want_v != "ai_wrong")
        reviewed += bool(v["needs_review"])
        decided += v["verdict"] != "unresolved"
        decided_right += ok and v["verdict"] != "unresolved"
        decided_as[it["item_id"]] = [got_h, bool(v["needs_review"])]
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
        b[2] += v["confidence"]
    classes = sorted(set(tp) | set(fp) | set(fn))
    per = {}
    for c in classes:
        p = tp[c] / (tp[c] + fp[c]) if tp[c] + fp[c] else None
        r = tp[c] / (tp[c] + fn[c]) if tp[c] + fn[c] else None
        per[c] = {"precision": None if p is None else round(p, 3), "recall": None if r is None else round(r, 3),
                  "f1": round(2 * p * r / (p + r), 3) if p and r else 0.0, "support": tp[c] + fn[c]}
    ece = sum(abs(hit - stated) for hit, _, stated in bins.values()) / n if n else None
    return {"n": n, "accuracy": round(right / n, 4) if n else None, "cause_accuracy": round(cause_right / n, 4) if n else None,
            "escaped": escaped, "escaped_rate": round(escaped / n, 4) if n else None, "review_rate": round(reviewed / n, 4) if n else None,
            "macro_f1": round(sum(v["f1"] for v in per.values()) / len(per), 4) if per else None, "calibration_error": None if ece is None else round(ece, 4),
            "accuracy_range": [round(x, 4) for x in stats.binom_interval(right, n)], "escaped_upper": round(stats.upper(escaped, n), 4),
            "decided": decided, "decided_accuracy": round(decided_right / decided, 4) if decided else None, "decided_as": decided_as,
            "per_verdict": per, "wrong": wrong[:25], "right_ids": right_ids, "escaped_ids": escaped_ids, "ids": [it["item_id"] for it in items],
            "labels": {it["item_id"]: it["label"] for it in items}}


def baseline(store, items: list[dict] | None = None, openly: bool = False) -> dict | None:
    """The reference for the nightly check: the best accepted run of the last thirty, so the bar cannot creep
    down two points at a time, and a string of failed runs never becomes the new normal. `openly`: over the cases everybody may see."""
    rows = store.select("eval_runs", {"subject": "current", "passed": True}, order="time desc", limit=30)
    rows = [privacy.shown_to_all(r) for r in rows] if openly else rows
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
        save: bool = True, review_rules: list[str] | None = None, sub_causes: list[str] | None = None, ruling: dict | None = None) -> dict:
    """Score the current setup, or a candidate change to it, on the labelled set.

    A candidate (any subject but `current`) is compared with the current setup scored in the same call on the
    same cases, so the comparison is like for like. The current setup is compared with its own best recent run.
    """
    items = store.select("eval_set")
    now_rules, now_threshold, now_review = current_setup(store, cfg)
    now_causes = active_sub_causes(store)
    candidate = subject != "current"
    use_rules, use_threshold = rules or now_rules, now_threshold if threshold is None else threshold
    use_review = now_review if review_rules is None else list(review_rules)
    use_causes = now_causes if sub_causes is None else CORE_SUB_CAUSES + list(sub_causes)
    limit = cfg.threshold("escape_limit", ESCAPE_LIMIT)
    if ruling:
        ruling = {**ruling, "binding": True, "state": "active", "applies_to": precedents.disputes(store, ruling.get("metric"), ruling.get("domain"))}
    extra = {k: v for k, v in (("sub_causes", use_causes if sub_causes is not None else None), ("ruling", ruling)) if v is not None}
    m = score(items, use_rules, use_threshold, use_review, **extra)
    base = score(items, now_rules, now_threshold, now_review, **({"sub_causes": now_causes} if sub_causes is not None else {})) if candidate else baseline(store, items)
    changes = _changes(items, base, m) if candidate else []
    if candidate:
        only_stricter = use_rules == now_rules and use_threshold >= now_threshold and set(use_review) >= set(now_review) and sub_causes is None and not ruling
        free = "it can only send more cases to a person" if only_stricter else "it changes no verdict, only whether a dispute about this metric waits for a person" if ruling else None
        passed, reasons = _judge_change(m, base, limit, free)
    else:
        passed, reasons = _judge_night(m, base, limit)
    out = {"run_id": util.new_id("evl"), "label": label, "subject": subject,
           "candidate": {"review_confidence": use_threshold, "rules_version": use_rules.get("version"), "always_review": use_review},
           "metrics": m, "baseline": {k: base.get(k) for k in ("n", "accuracy", "cause_accuracy", "escaped", "escaped_rate", "escaped_upper", "review_rate")} if base else None,
           "passed": passed, "reasons": reasons, "by": by, "time": util.iso()}
    m.pop("decided_as", None)
    if save and not candidate and m["n"] < MIN_ITEMS:       # nothing was judged, so there is no run to compare with or to raise an alarm about
        activity(store, by, "eval.skipped", "", {"n": m["n"], "needed": MIN_ITEMS})
    elif save:
        # Exact counts over all cases, less those over the cases a person may see, are the verdicts withheld from them. So the same
        # is worked out once more without the cases of small groups, and whoever may not see those gets that (`privacy.View`).
        closed = privacy.Gate(store, {}, cfg.setting("privacy.min_group_size")).closed_cases()
        left = [it for it in items if it["case_id"] not in closed]
        if candidate or len(left) == len(items):
            m["openly"] = None if closed else True
        else:
            part = score(left, use_rules, use_threshold, use_review)
            part.pop("decided_as")
            well, why = _judge_night(part, baseline(store, left, openly=True), limit)
            m["openly"] = {"metrics": part, "reasons": why if well == passed else [LEFT_OUT]}
        store.insert("eval_runs", out)
        activity(store, by, "eval.run", out["run_id"], {"subject": subject, "passed": passed, "accuracy": m["accuracy"], "escaped": m["escaped"], "escaped_upper": m["escaped_upper"], "n": m["n"]})
    return {**out, "changes": changes}


def _changes(items: list[dict], base: dict, m: dict) -> list[dict]:
    """Every labelled case the change decides differently, or sends to a person where it did not, and the other way round."""
    out, was, now = [], base.get("decided_as") or {}, m.get("decided_as") or {}
    for it in items:
        i = it["item_id"]
        if i in was and i in now and was[i] != now[i]:
            out.append({"case_id": it["case_id"], "label": it["label"], "now": was[i][0], "then": now[i][0], "review_now": was[i][1], "review": now[i][1],
                        "escapes_now": i in base["escaped_ids"], "escapes": i in m["escaped_ids"], "right_now": i in base["right_ids"], "right": i in m["right_ids"]})
    return out


def _judge_change(m: dict, base: dict, limit: float, free: str | None) -> tuple[bool, list[str]]:
    """May this change be approved? Too few labels is never a pass, unless the kind of change is safe by itself: `free` says why."""
    n, bad = m["n"], []
    if n and m["accuracy"] < base["accuracy"] - TOLERANCE:
        bad.append(f"verdict accuracy falls from {base['accuracy']:.0%} to {m['accuracy']:.0%} against the current rules on the same cases")
    broken, mended = (len(set(a["right_ids"]) - set(b["right_ids"])) for a, b in ((base, m), (m, base)))
    if not bad and broken > mended and stats.lower(broken, broken + mended) > 0.5:
        bad.append(f"it breaks {broken} right verdicts and mends {mended}, more than chance explains")
    if (m["escaped_rate"] or 0) > (base.get("escaped_rate") or 0) + 1e-9:
        bad.append(f"wrong verdicts that skip review rise from {(base.get('escaped_rate') or 0):.1%} to {m['escaped_rate']:.1%} of cases")
    loose = sorted(set(m["escaped_ids"]) - set(base["escaped_ids"]))
    if loose:           # case by case as well as in total: trading two fixed cases for two broken ones is not "no worse"
        bad.append(f"{len(loose)} case(s) would get a wrong verdict that skips review and does not today")
    if bad:
        return False, bad
    if free:
        reasons, passed = [free + ", so it needs no number of labels to be safe"], True
    elif stats.upper(0, n) <= limit:
        reasons, passed = [f"no worse than the current rules on the same {n} cases: new wrong verdicts that skip review are at most {stats.upper(0, n):.1%} of cases (95% confidence)"], True
    else:
        reasons, passed = [f"needs {stats.needed(limit) - n} more labels: with {n} labelled cases and no new escape, up to {stats.upper(0, n):.0%} of cases could still get a new "
                           f"wrong verdict that skips review, and the limit is {limit:.0%}"], False
    if (m["review_rate"] or 0) > (base.get("review_rate") or 0) + REVIEW_TOLERANCE:
        # Not a reason to refuse: it is safe. But the person approving must see what it costs.
        reasons.append(f"note: cases sent to a person rise from {(base.get('review_rate') or 0):.0%} to {m['review_rate']:.0%}")
    return passed, reasons


def _judge_night(m: dict, base: dict | None, limit: float) -> tuple[bool, list[str]]:
    """Did the current rules get worse? And is there enough to say that they are good?"""
    n, passed, reasons = m["n"], True, []
    if n < MIN_ITEMS:
        m["needs_labels"] = stats.needed(limit) - n
        return False, [f"needs {MIN_ITEMS - n} more labels before anything can be judged: there are {n}"]
    if base and base["n"] >= MIN_ITEMS and base.get("was_right"):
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
    else:
        reasons.append("first run: this becomes the reference")
    # A standing measure, the same on the first night as on every other: how much of what people have
    # labelled the rules get wrong at all. It is about the rules, not about last night.
    wrong_now = n - len(m["right_ids"])
    if wrong_now >= UNSOLVED_MIN and wrong_now / n > UNSOLVED_MAX:
        passed = False
        reasons.append(f"the rules decide {wrong_now} of {n} labelled cases wrongly ({wrong_now / n:.0%}, limit {UNSOLVED_MAX:.0%}): the rules need work")
    if m["escaped_upper"] > limit:
        m["needs_labels"] = stats.needed(limit, m["escaped"]) - n
        reasons.append(f"note: wrong verdicts that skip review may be up to {m['escaped_upper']:.1%} of cases; {m['needs_labels']} more labels without another escape would show at most {limit:.0%}")
    return passed, reasons


# ---- the evidence replay ---------------------------------------------------------------------------
FREE = ("forensic", "reader", "tracer")      # agents that read what is stored and cost nothing
GROWS, GROWTH = ("tracer",), 0.2             # what it reads keeps growing, so single cases may read differently. A claim that differs in more than this share is a fault
EXPIRES = ("similar_turns", "ratings")       # what the Tracer counts over turns that are themselves removed in time


def evidence_replay(store, cfg, platform, by: str = "evals", limit: int = 300, save: bool = True, keep: bool = False) -> dict:
    """Run the free agents again on the stored turns of labelled cases, and read the answer's figure again. Then decide
    each case on the fresh evidence.

    Red when a case that was decided right no longer is, when a wrong verdict newly skips review, when an agent's own
    evidence points at the labelled cause less often than it did, or when it reads right cases differently and comes no
    closer to their label by it. A finding that is gone, one that is new and one that says something else are all differences; a
    new field in it is not. When the difference is intended, a person accepts it (`accept_evidence`). A case whose turn has
    expired is left out."""
    turns = {t["turn_id"] for t in store.select("turns", columns=["turn_id"])}
    items, fresh = [], []
    agents = {a: {"changed": 0, "lost": 0, "gained": 0, "crashed": 0, "on_right_cases": 0} for a in (*FREE, "figure")}
    grown: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])         # (agent, claim): [read differently, cases that have it]
    setup = current_setup(store, cfg)
    for it in sorted(store.select("eval_set"), key=lambda i: i["frozen_at"] or "", reverse=True):
        case = store.get("cases", it["case_id"]) if len(items) < limit else None
        if not case or case["turn_id"] not in turns:
            continue
        was_right = bool(score([it], *setup)["right_ids"])
        findings = it["findings"]
        for name, new in _read_again(store, cfg, platform, case, findings).items():
            old = [f for f in findings if f["agent"] == name] if name != "figure" else [f for f in findings if f["claim"] in FIGURE and f["value"].get("answer_value") is not None]
            tally = agents[name]
            tally["crashed"] += new is None
            new = new or []
            changed = _reads_differently(name, old, new)
            for claim in {f["claim"] for f in old + new} if name in GROWS else ():
                grown[name, claim][0] += _reads_differently(name, *([f for f in fs if f["claim"] == claim] for fs in (old, new)))
                grown[name, claim][1] += 1
            hit = lambda fs: any(it["label"] in (learning.implied(f) or []) for f in fs)  # noqa: E731
            tally["changed"] += changed
            gained = hit(new) and not hit(old)
            tally["on_right_cases"] += changed and was_right and not gained
            tally["lost"] += hit(old) and not hit(new)
            tally["gained"] += gained
            at = next((k for k, f in enumerate(findings) if f in old), len(findings))
            findings = [f for f in findings[:at] if f not in old] + new + [f for f in findings[at:] if f not in old]
        items.append(it)
        fresh.append({**it, "findings": findings})
    base, m = score(items, *setup), score(fresh, *setup)
    lost, loose = set(base["right_ids"]) - set(m["right_ids"]), set(m["escaped_ids"]) - set(base["escaped_ids"])
    n, reasons = len(items) or 1, []
    if len(lost) / n > TOLERANCE:
        reasons.append(f"{len(lost)} of {len(items)} cases decided right on the stored evidence are decided wrong on a fresh reading")
    if loose:
        reasons.append(f"{len(loose)} case(s) would now get a wrong verdict that skips review")
    for name, t in agents.items():
        if t["crashed"]:
            reasons.append(f"{name}: it could not read {t['crashed']} stored turn(s)")
        if (t["lost"] - t["gained"]) / n > TOLERANCE:
            reasons.append(f"{name}: its evidence no longer points at the labelled cause in {t['lost']} case(s), and newly does in {t['gained']}")
        elif name not in GROWS and t["on_right_cases"] / n > TOLERANCE:
            reasons.append(f"{name}: it reads {t['on_right_cases']} rightly decided case(s) differently, and comes no closer to their label by it")
    for (name, claim), (differs, among) in sorted(grown.items()):
        if differs >= 2 and differs / among > GROWTH and not agents[name]["crashed"]:
            reasons.append(f"{name}: its {claim.replace('_', ' ')} differs in {differs} of {among} case(s), more than new reactions explain")
    m.pop("decided_as", None)
    out = {"run_id": util.new_id("evl"), "label": "Evidence replay of the free agents", "subject": "evidence", "candidate": {}, "metrics": {**m, "agents": agents, "lost": sorted(lost)[:25]},
           "baseline": {k: base[k] for k in ("n", "accuracy", "cause_accuracy", "escaped", "escaped_rate", "review_rate")}, "passed": not reasons,
           "reasons": reasons or [_unchanged(len(items), agents)], "by": by, "time": util.iso()}
    if save and items:
        store.insert("eval_runs", out)
        activity(store, by, "eval.evidence", out["run_id"], {"passed": out["passed"], "n": len(items), "changed": {k: v["changed"] for k, v in agents.items() if v["changed"]}})
    return {**out, "items": fresh} if keep else out


FIGURE = ("answer_correct", "answer_incorrect")


def _read_again(store, cfg, platform, case: dict, frozen: list[dict]) -> dict[str, list[dict] | None]:
    """What each free agent posts for this case today; None when it raised."""
    from agents.base import Ctx
    from agents.friday.agent import ROSTER
    from core.platform import LostLease, Unavailable
    ctx, out = Ctx(store, cfg, platform, case), {}
    for name in FREE:
        try:
            out[name] = [{k: f[k] for k in KEPT} for f in ROSTER[name].rows(ctx, ROSTER[name].run(ctx) or [])]
        except (Unavailable, LostLease):
            raise               # an outage says nothing about the agent
        except Exception:
            out[name] = None
    tolerance, value = cfg.threshold("judge_tolerance", 0.02), ctx.answer_value()
    out["figure"] = []
    for f in frozen:
        if f["claim"] in FIGURE and f["value"].get("answer_value") is not None:
            same = util.same_number(value, f["value"].get("verified_value"), tolerance)
            claim = "answer_unverifiable" if same is None else FIGURE[not same]
            out["figure"].append({**f, "claim": claim, "value": {**f["value"], "answer_value": value} if same is not None else {"reason": "no_number"}})
    return out


def _unchanged(n: int, agents: dict) -> str:
    """What a run without a fault says. Differences that fail nothing are named: "as before" must be true."""
    if not n:
        return "no labelled case has its turn any more: nothing was read"
    differs = ", ".join(f"{name} in {t['changed']}" for name, t in agents.items() if t["changed"])
    return f"{n} stored turns were read again" + (f"; readings differ within what is allowed: {differs}" if differs else " and read as before")


def _reads_differently(agent: str, old: list[dict], new: list[dict]) -> bool:
    """A finding is gone, a finding is new, or one says something else."""
    same = _still_says if agent in GROWS else _says_the_same
    return not (all(any(same(o, f) for f in new) for o in old) and all(any(same(o, f) for o in old) for f in new))


def _close(a, b) -> bool:
    return a == b or (isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= 1e-9 * max(abs(a), abs(b)))


def _says_the_same(old: dict, new: dict) -> bool:
    return old["claim"] == new["claim"] and all(_close(v, (new["value"] or {}).get(k)) for k, v in (old["value"] or {}).items())


def _still_says(old: dict, new: dict) -> bool:
    """The same for an agent that counts reactions: a count may have grown and a list may have more in it. Answers to similar
    questions expire, so how many of those there are may also have fallen."""
    def fits(k, a, b):
        if k in EXPIRES or a is None:
            return True
        if isinstance(a, list):
            return isinstance(b, list) and set(a) <= set(b)
        return b is not None and b >= a if isinstance(a, (int, float)) and not isinstance(a, bool) else _close(a, b)
    return old["claim"] == new["claim"] and all(fits(k, v, (new["value"] or {}).get(k)) for k, v in (old["value"] or {}).items())


def accept_evidence(store, cfg, platform, by: str, reason: str) -> int:
    """After a person has looked at what an agent change does, keep its fresh reading as the evidence later runs are
    compared with. Labels do not change. Returns how many cases read differently. An agent that crashed has read nothing, and
    nothing is no reading to accept."""
    if len((reason or "").strip()) < 10:
        raise ValueError("a written reason of at least 10 characters is required")
    before = {i["item_id"]: i["findings"] for i in store.select("eval_set")}
    replay = evidence_replay(store, cfg, platform, by, limit=10 ** 9, save=False, keep=True)
    agents = replay["metrics"]["agents"]
    if crashed := [f"{name} on {t['crashed']} turn(s)" for name, t in agents.items() if t["crashed"]]:
        raise ValueError("nothing was accepted, because an agent could not finish its reading: " + ", ".join(crashed))
    rows = [i for i in replay["items"] if i["findings"] != before[i["item_id"]]]
    store.upsert_many("eval_set", rows)
    activity(store, by, "eval.evidence_accepted", "eval_set", {"cases": len(rows), "changed": {name: t["changed"] for name, t in agents.items() if t["changed"]}, "reason": reason.strip()})
    return len(rows)


def nightly(store, cfg, platform=None) -> dict:
    """Freeze what was confirmed today, then score the current setup, and with a platform the free agents as well. A
    failure raises an alert; too few labels to judge does not."""
    frozen = freeze(store, cfg)
    result = run(store, cfg, "Nightly check of the current rules", "current", by="evals")
    if not result["passed"] and result["metrics"]["n"] >= MIN_ITEMS:
        approvals.alert(store, "eval_regression", "The nightly evaluation did not pass. The page Quality says why.", result["run_id"])
    out = {"set": frozen, "passed": result["passed"], "accuracy": result["metrics"]["accuracy"], "escaped": result["metrics"]["escaped"], "reasons": result["reasons"]}
    if platform is not None:
        evidence = evidence_replay(store, cfg, platform)
        if not evidence["passed"]:
            approvals.alert(store, "eval_regression", "The agents read stored turns differently: " + "; ".join(evidence["reasons"]) + ".", evidence["run_id"])
        out["evidence"] = {"passed": evidence["passed"], "reasons": evidence["reasons"]}
    return out
