"""Steward — what should happen now?

One draft for each cause the verdict carries, each with a typed patch beside the text where a change to Genie would put
it right, and the explanation, decision brief or reply. It writes drafts to the board only. Nothing it writes leaves the
system until the approval desk passes it.

What a person is told is put together from the closed table in core/truth.py: only sentences that are true of the case.
A reply is drafted before the corrections it speaks of have been sent, and it waits for them. `refresh` writes it again
from what really happened, just before it goes to the desk.
"""
from __future__ import annotations

from datetime import timedelta

from agents.base import Ctx
from board.findings import Finding
from core import approvals, intents, privacy, truth, util
from core.dossier import W

NAME, VERSION = "steward", "2"
PROVABLE = ("ontology_page", "agent_instruction", "clarification_rule")
REPLY_TYPES = ("reply", "explanation", "follow_up")
TRIES = 2       # the same change is not drafted again once it was sent this often and did not hold

FIX_FOR = {  # sub-cause -> (fix type, target, title)
    "wrong_source": ("ontology_page", "Ontology Manager review queue", "Name the authoritative source"),
    "wrong_metric_definition": ("ontology_page", "Ontology Manager review queue", "State the metric definition"),
    "missing_knowledge": ("ontology_page", "Ontology Manager review queue", "Add the missing definition"),
    "wrong_time_window": ("agent_instruction", "The Genie Agent's owner", "Add a time-window instruction and example"),
    "wrong_agent": ("agent_instruction", "The Genie Agent's owner", "Clarify the agent description"),
    "should_have_asked": ("clarification_rule", "Workspace instructions, by an admin", "Ask before answering an ambiguous question"),
    "access_gap": ("access_request", "The asset's owner", "Request access to the asset"),
    "tool_error": ("data_incident", "The platform team", "Find out why the tool failed"),
    "wrong_join_grain": ("agent_instruction", "The Genie Agent's owner", "Join the tables without repeating rows"),
    "wrong_filter": ("agent_instruction", "The Genie Agent's owner", "Apply the certified filters"),
    "wrong_aggregation": ("agent_instruction", "The Genie Agent's owner", "Use the certified calculation"),
    "presentation_error": ("agent_instruction", "The Genie Agent's owner", "Add a unit rule"),
    "lost_context": ("agent_instruction", "The Genie Agent's owner", "Keep what the person already set"),
}


PATCH_FOR = {  # sub-cause -> the part of an answer the change is about
    "wrong_source": "source", "wrong_metric_definition": "measure", "wrong_time_window": "window", "wrong_agent": "agent", "missing_knowledge": "page",
    "should_have_asked": "ask", "wrong_join_grain": "join", "wrong_filter": "filter", "wrong_aggregation": "aggregate", "presentation_error": "unit", "lost_context": "context"}
FOR_EACH = ("data_wrong", "access_gap")  # each of the tables has an owner, so each gets a draft of its own
TRANSIENT = ("page", "ask")             # adding these takes nothing away from a question that is right today


IN_DOUBT = {"disputed": "two checks of it gave different figures", "unsound": "a table it is worked out from may not have been right at that time"}


def _figures(wrong: dict, scoped: bool, doubt: str | None = None) -> str:
    """The two figures, for whoever makes the change. The certified one is left out where a policy limits who may see it, and
    where it is itself in doubt."""
    given, right = wrong.get("answer_value"), wrong.get("verified_value")
    said = [f"Answer given: {truth.num(given, right)}."] if given is not None else []
    if right is not None:
        said.append("The certified figure is not repeated here: a policy limits who may see it." if scoped else f"The certified figure is not given here: {IN_DOUBT[doubt]}." if doubt else f"Certified figure: {truth.num(right, given)}.")
    return "\n\n" + " ".join(said) if said else ""


class _Route:
    """How the certified figure is computed, from whichever source knows: the route, the ontology, or the certified definition."""

    def __init__(self, ctx: Ctx):
        self.context, self.asked = ctx.context(), ctx.asked()
        q, at = self.asked.question, ctx.turn.get("time")
        self.route = ctx.platform.certified_route(q, at)
        self._ctx, self._rows = ctx, None

    def _definitions(self) -> list:
        if self._rows is None:
            self._rows = self._ctx.platform.definitions(self.asked.question) or []
        return self._rows

    def get(self, name: str):
        found = getattr(self.route, name, None) or getattr(self.context, name, None)
        if found:
            return found
        rows = self._definitions()
        return getattr(next((d for d in rows if d.is_default), rows[0] if len(rows) == 1 else None), name, None)

    def certified(self, table: str) -> bool:
        """Whether this table is certified for the figure: the source of the route or of any definition, or the table under it."""
        known = [getattr(self.route, "source", None), getattr(self.route, "base", None), self.context.source]
        return any(_same(table, k) for k in known) or any(_same(table, d.source) for d in self._definitions())


def _same(a: str | None, b: str | None) -> bool:
    """The same table or agent, however much of its name is written out."""
    a, b = (str(x or "").replace("`", "").lower().split(".") for x in (a, b))
    n = min(len(a), len(b))
    return a != [""] and b != [""] and a[-n:] == b[-n:]


def _agent(name) -> bool:
    return str(name or "").startswith("agent:")


def _first(tiers: list[list], right) -> tuple[list[str], int | None, bool]:
    """What an answer went to, from the best evidence that names something: (names, which kind of evidence, whether all that
    is known of it is what was right anyway). What is right is never named as what was wrong."""
    seen = [x for tier in tiers for x in tier if x]
    for i, tier in enumerate(tiers):
        left = list(dict.fromkeys(x for x in tier if x and not right(x)))
        if left:
            return left, i, False
    return [], None, bool(seen)


def _and(names: list[str]) -> str:
    said = [f"`{n}`" for n in names]
    return " and ".join([", ".join(said[:-1]), said[-1]] if len(said) > 1 else said)


def patch_for(sub: str, route: _Route) -> dict | None:
    """The change as fields a machine can carry out: which part of the answer, what it should be, for which metric. None where
    what is right is not known: a patch that guesses would be followed."""
    part, metric = PATCH_FOR.get(sub), route.context.metric
    if not part or not metric:
        return None
    window = route.asked.window or route.context.window
    to = {"source": lambda: route.get("source"), "agent": lambda: route.get("agent"), "aggregate": lambda: route.get("aggregate"), "measure": lambda: metric, "page": lambda: metric,
          "window": lambda: window, "ask": lambda: "ask_first", "join": lambda: "one_row_per_key", "filter": lambda: "certified", "unit": lambda: "as_measured", "context": lambda: "keep"}[part]()
    if not to:
        return None
    return {"part": part, "to": to, "metric": metric, **({"window": window} if part == "window" else {})}


def draft(ctx: Ctx, verdict: dict, reply_only: bool = False) -> list[dict]:
    """Write the drafts for a verdict to the board, with the log entry in the same step. Returns the new fix rows."""
    store, case, v = ctx.store, ctx.case, verdict["verdict"]
    findings = ctx.findings()
    board = {f["claim"]: f["value"] for f in findings}
    told, rows, notes = _facts(ctx, verdict, findings), [], []
    if not reply_only:          # the fix already shipped under an earlier case: only the person is owed an answer
        q = truth.quoted(told["question"]) or "this one"
        for cause, assets in _named(verdict, told):
            made = _primary(ctx, board, told, cause, assets, q)
            if made:
                rows.append(_row(case, *made[:4], cause=cause, patch=made[4]))
        notes = _notes(ctx, rows, board, told) if any(r["patch"] for r in rows) else []
    if v == "belief_wrong":
        rows.append(_row(case, "explanation", "The rater", "Explanation: why the number is right", truth.compose(names_for(verdict, []), told), cause=v))
    elif not _nobody(case):
        rows.append(_row(case, "reply", "The rater", "Reply to the person who gave the feedback", _reply(verdict, {**told, "fixes": [_as_sent(r) for r in rows]})))
    if notes:
        if any(f["agent"] == NAME for f in findings):       # a step that is taken again says it once
            store.delete("findings", {"case_id": case["case_id"], "agent": NAME})
        store.insert("findings", notes)
    intents.run(store, "steward.draft", case["case_id"], None, [{"do": "insert", "table": "fixes", "row": r} for r in rows]
                + [intents.log(NAME, "steward.drafted", case["case_id"], {"types": [r["type"] for r in rows], "causes": [r["cause"] for r in rows if r["cause"]], "version": VERSION})])
    return rows


def _named(verdict: dict, told: dict) -> list[tuple[str, list[str]]]:
    """Every cause that needs somebody to change something, the headline first: (cause, the tables or agents it is about, as far
    as they are known). Two broken tables are two causes: each has an owner who must hear of it."""
    v, out = verdict["verdict"], {}
    if v not in ("ai_wrong", "data_wrong", "org_disagrees"):
        return []
    out[(verdict.get("sub_cause") or "missing_knowledge") if v == "ai_wrong" else v] = []
    for c in verdict.get("contributing") or []:
        name = str(c.get("cause") or "").split(":")[-1]
        if name in FIX_FOR or name in ("data_wrong", "org_disagrees"):
            out.setdefault(name, []).append(c.get("asset"))
    for name, assets in out.items():            # the verdict names the assets of the causes beside its own. Those of its own are on the board
        found = [x.get("asset") for x in _every(told, "context_cause") if x.get("sub_cause") == name] if name != "data_wrong" else [x.get("asset") for x in _every(told, "source_unhealthy") if x.get("material") != "no"]
        out[name] = list(dict.fromkeys(a for a in [*found, *assets] if a))
    return [(name, one) for name, assets in out.items() for one in ([[a] for a in assets] if name in FOR_EACH and assets else [assets])]


def _every(told: dict, claim: str) -> list[dict]:
    """Every value on the board for one claim, oldest first."""
    return [f["value"] or {} for f in told["findings"] if f["claim"] == claim]


def _nobody(case: dict) -> bool:
    """Arbiter's own checks: no person asked, so there is nobody to write to."""
    return str(case.get("turn_id") or "").startswith(("sentinel_", "planted_"))


def _primary(ctx: Ctx, b: dict, told: dict, cause: str, assets: list[str], q: str) -> tuple | None:
    """The draft for one cause: (type, target, title, text, patch). `assets` are those the evidence names for this cause. What
    the answer only cites is said to be cited, and nothing more."""
    context, case, impact = ctx.context(), ctx.case, b.get("impact") or {}
    owner, metric, cited = context.owner or "the asset owner", context.metric, [a for a in ctx.turn.get("cited_assets") or [] if a]
    tables = [a for a in cited if not _agent(a)]
    if cause == "data_wrong":
        table = assets[0] if assets else tables[0] if len(tables) == 1 else None
        sick = next((v for v in reversed(_every(told, "source_unhealthy")) if table and v.get("asset") == table and v.get("material") != "no"), {})
        hours = sick.get("age_hours")
        said = {"freshness": "it had not been updated" + (f" for {truth.hours(hours)} hours" if hours is not None else "") + " when the question was asked", "quality": "it failed a quality check",
                "changed_just_before": "it changed" + (f" {truth.hours(hours)} hours" if hours is not None else " shortly") + " before the answer", "partial_load": "a load brought only part of its rows",
                "schema_change": "its columns changed before the answer", "null_spike": "far more of its values than usual are empty", "duplicate_keys": "it holds the same key more than once"}.get(sick.get("check"), "a reviewer found it was not right")
        rests = f"`{table}`, and {said}" if table else f"{_and(tables)}, and a reviewer found that the data was not right. Which of these tables is meant is not on record" if tables else \
            "data that a reviewer found was not right. Which table is meant is not on record"
        answer, named = (b.get("answer_correct") or b.get("answer_incorrect") or {}).get("answer_value"), table or "the tables behind the answer"
        return ("data_incident", f"Engineer who owns {named}" + (f" ({owner})" if not context.source or _same(table, context.source) else ""), f"Data incident: {named}",
                f"The answer to {q} rests on {rests}." + (f" The figure was {truth.num(sick['figure_before'])} before that and {truth.num(sick['figure_after'])} after it. If that was a correction made on purpose, say so to whoever sent you this."
                                                           if sick.get("figure_before") is not None and sick.get("figure_after") is not None and truth.sees_all(told) else "") + (f"\n\nAnswer given: {truth.num(answer)}." if answer is not None else "")
                + f"\n\nImpact tier: {impact.get('tier', 0)}. Similar turns on record: {impact.get('similar_turns', 1)}.\n\nThe evidence is with case {case['case_id']}.", None)
    if cause == "org_disagrees":
        return _brief(ctx, b, told, q)
    ftype, target, title = FIX_FOR[cause]
    wrong, sql = b.get("answer_incorrect") or {}, [v for v in _every(told, "sql_part") if v.get("outcome") == "different"]
    route = _Route(ctx) if cause in PATCH_FOR else None
    patch, name = patch_for(cause, route) if route else None, metric or "this metric"
    right, went = f"`{patch['to']}`" if patch and cause in ("wrong_source", "wrong_agent") else None, ""
    read = lambda part: [v.get("found") for v in sql if v.get("part") == part and v.get("found") != "other_value"]      # noqa: E731    what the statement itself was seen to use
    if cause == "wrong_source":
        names, how, only_right = _first([[a for a in assets if not _agent(a)], read("source"), tables], route.certified)
        went = "" if not names else f" The answer cites {_and(names)}, which {'is' if len(names) == 1 else 'are'} not certified for this metric." if how == 2 and right else \
            f" The answer cites {_and(names)}." if how == 2 else f" The answer read {_and(names)}, which {'is' if len(names) == 1 else 'are'} not certified for this metric."
    elif cause == "wrong_agent":
        names, how, only_right = _first([[a for a in assets if _agent(a)], [a for a in read("agent") if _agent(a)], [ctx.turn.get("agent")] if ctx.turn.get("agent") else [a for a in cited if _agent(a)]], lambda a: bool(patch) and _same(a, patch["to"]))
        went = f" They went to {_and(names)}. Narrow the description of {_and(names)} so that it no longer claims this metric." if names else ""
    else:
        names, only_right = assets, False
    if only_right:          # the evidence at hand and the cause contradict each other: a change to what is there already would change nothing
        went, patch = f"As far as is on record, the answer to {q} came from {right or 'a certified source'} already, and it was wrong.", None
    asset = names[0] if names else None
    earlier = [f for f in approvals.did_not_hold(ctx.store, case["case_id"]) if ftype in PROVABLE and f["type"] == ftype and f["title"] == f"{title}: {W(metric) if metric else 'metric not known'}"]
    if only_right or len(earlier) >= TRIES:
        return _look_into(earlier, only_right, went, q, metric, _figures(wrong, "visibility_scoped" in b, truth.doubt(told)))
    figures, region = _figures(wrong, "visibility_scoped" in b, truth.doubt(told)), b.get("failure_region") or {}
    text = {
        "wrong_source": f"# Authoritative source: {name}\n\nQuestions like {q} must be answered from {right or 'the certified source for this metric'}.{went}{figures}",
        "wrong_metric_definition": f"# Definition: {name}\n\nQuestions like {q} were answered with another measure. State the definition, its numerator and denominator, and how it differs from related metrics.{figures}",
        "missing_knowledge": f"# New page: {name}\n\nThe ontology holds no definition for the metric behind {q}. Add the definition and name its certified source.{figures}",
        "wrong_time_window": f"Instruction for the agent: when a question names a period, as in {q}, filter to exactly that period.{figures}",
        "wrong_agent": f"Agent description: questions like {q} belong to {right or 'the agent that owns ' + (context.domain or 'this subject')}.{went}{figures}",
        "should_have_asked": f"Clarification rule: when a question such as {q} fits more than one certified metric, ask which one is meant before answering.",
        "access_gap": f"Access request: a person asking {q} was refused on {f'`{asset}`' if asset else 'a table it needs'}. Decide whether their group should be granted read access, or whether Genie One should say who to ask.",
        "tool_error": f"Incident: Genie One failed on {q} with a tool error or timeout.{f' Asset involved: `{asset}`.' if asset else f' The answer cites {_and(cited)}.' if cited else ''} Similar turns on record: {impact.get('similar_turns', 1)}.",
        "wrong_join_grain": f"Instruction for the agent: when a question like {q} joins two tables, join on a key that is unique on one side, so that no row is counted twice.{figures}",
        "wrong_filter": f"Instruction for the agent: for questions like {q}, apply the filters of the certified definition, and no others unless the person asks for them.{figures}",
        "wrong_aggregation": f"Instruction for the agent: for questions like {q}, calculate the metric as its certified definition does (a sum, an average or a distinct count are not interchangeable).{figures}",
        "presentation_error": f"Unit rule for the agent: always state the unit and scale of a figure (thousands, millions, percent, currency), and convert before answering. The answer to {q} gave the figure in the wrong unit or scale.",
        "lost_context": f"Instruction for the agent: in a follow-up such as {q}, keep the metric, period and filters the person set earlier in the conversation, and drop only what they change.{figures}",
    }[cause]
    text += f"\n\nReach: {region['failed'] or 0} of {region['tested']} question variants failed the same way." if region.get("tested") else "\n\nReach was not measured."
    if cause in PATCH_FOR and not patch:
        text += "\n\nNo exact change is attached: what it should be is not known to Arbiter. Say it in the page or instruction."
    return ftype, (f"Owner of {asset} ({owner})" if asset else "The owner of the data") if cause == "access_gap" else target, f"Request access to {asset}" if cause == "access_gap" and asset else f"{title}: {W(metric) if metric else 'metric not known'}", text, patch


def _look_into(earlier: list[dict], only_right: bool, went: str, q: str, metric: str | None, figures: str) -> tuple:
    """What is drafted instead of a change that would alter nothing: one to what is in place already, or one that was sent
    `TRIES` times while the question went on failing. Somebody must find out why, before anybody writes it again."""
    if only_right:
        why = f"{went} A page or instruction that names it would change nothing."
    else:
        why = f"The same change was sent {len(earlier)} times for this case, last on {max(f['handed_off_at'] for f in earlier)[:10]}, and {q} still fails. Sending it again would change nothing."
    return ("data_incident", "The platform team", f"Find out why the answer stays wrong: {W(metric) if metric else 'metric not known'}",
            f"{why}\n\nFind out what Genie One read when it answered: whether the page or instruction was in front of it, and what else it can read for this metric that says something different.{figures}", None)


def _brief(ctx: Ctx, b: dict, told: dict, q: str) -> tuple:
    metric, split, dual = ctx.context().metric, b.get("rating_split") or {}, b.get("dual_definition") or {}
    correct, said = b.get("answer_correct") or {}, []
    figure = correct.get("answer_value")
    if split.get("teams_up") or split.get("teams_down"):
        said.append(f"The answer to {q} is rated up by some teams and down by others.")
    lines = [f"- Teams that accept the answer: {', '.join(_teams(ctx, split.get('teams_up')))}", f"- Teams that reject it: {', '.join(_teams(ctx, split.get('teams_down')))}"] if said else []
    others = [v for v in _every(told, "definition_match") if v.get("definition")]
    formal, known = {v["definition"]: v for v in _every(told, "certified_definition") if v.get("definition")}, {v["definition"] for v in others}
    others += [v for i, v in formal.items() if i not in known]
    count = dual.get("definitions") or len(others)
    lines += [f"- Certified definitions on record: {count}"] if count else []
    formula = lambda v: ", ".join([*([f"{W(v['aggregate'])} of `{v['measure']}`"] if v.get("aggregate") and v.get("measure") else []), *([f"from `{v['source']}`"] if v.get("source") else [])])        # noqa: E731
    gives = lambda v: truth.num(v["value"], figure) if v.get("value") is not None and "visibility_scoped" not in b and not truth.doubt(told) else None      # noqa: E731
    for v in others:
        about, given = formula(formal.get(v["definition"], {})), gives(v)
        lines.append(f"- `{v['definition']}`" + (" (the default)" if v.get("is_default") else "") + (f": {about}." + (f" It gives {given}." if given else "") if about else f" gives {given}" if given else ""))
    lines += [f"- Which they are could not be read. Look in the ontology for {W(metric) if metric else 'this figure'}: without them there is nothing to choose between."] if (count or 0) > 1 and not others else []
    broken = [v for v in _every(told, "source_unhealthy") if v.get("material") != "no" and v.get("asset")]
    how = lambda v: "gap" if v.get("material") == "yes" else "moved" if v.get("figure_before") is not None else "open"      # noqa: E731
    moved, shifted, open_ = (list(dict.fromkeys(v["asset"] for v in broken if how(v) == h)) for h in ("gap", "moved", "open"))
    if moved:          # a ruling made on these figures would rest on a fault in the data
        lines.append(f"\nBefore you rule: {_and(moved)} {'was' if len(moved) == 1 else 'were'} not sound when the answer was given, and that changed the figures. They say nothing about the definitions until the data is put right.")
    if shifted:
        lines.append(f"\nBefore you rule: {_and(shifted)} changed before the answer was given, and the figures moved with it. That may be a fault or a correction. They say nothing about the definitions until the owner of the data has said which.")
    if open_:
        lines.append(f"\nBefore you rule: {_and(open_)} may not have been sound when the answer was given. Whether that made the figures wrong is not known.")
    return ("decision_brief", "Data governance", f"Decision brief: {W(metric) if metric else 'metric not known'}",
            f"# Contested definition: {metric or 'this metric'}\n\n" + (" ".join(said) or f"The answer to {q} follows a definition that not everybody shares.") + ("\n\n" + "\n".join(lines) if lines else "")
            + (f"\n\nThe answer that was given: {truth.num(figure)}." if figure is not None else "")
            + "\n\nDecision needed: which definition is the organisation's. What a ruling covers is stated on the governance page before it is made.", None)


# ---- what a person is told ---------------------------------------------------------------------------------------------
def _facts(ctx: Ctx, verdict: dict, findings: list[dict]) -> dict:
    """What core.truth.facts reads, from what is in hand while the case is being worked."""
    case, earlier = ctx.case, []
    if (case.get("note") or "").startswith("known pattern") and case.get("related_cases"):
        earlier = ctx.store.select("fixes", {"case_id": case["related_cases"][0]}, order="created_at asc")
    return {"fix": {}, "case": case, "verdict": verdict, "findings": findings, "fixes": [], "recalls": [], "recall": None, "earlier": earlier,
            "question": truth.readable(privacy.stored_question(ctx.store, ctx.turn)), "asked_at": ctx.turn.get("time"), "thumb": ctx.signals.get("thumb")}


def _as_sent(row: dict) -> dict:
    """A correction as it will stand when the reply goes to the desk: a reply waits until every one of them has been sent."""
    return {**row, "state": truth.SENT[0], "handed_off_at": row["created_at"]}


def names_for(verdict: dict, fixes: list[dict]) -> list:
    """The claims a text for this verdict may make, in the order they are said. Those that are not true are left out by core.truth."""
    v, found = verdict["verdict"], [verdict.get("sub_cause"), *(str(c.get("cause") or "").split(":")[-1] for c in verdict.get("contributing") or [])]
    causes = [f"cause_{c}" for c in dict.fromkeys(found) if c in truth.CAUSE_SAID]
    data = ["data_was_wrong", ("table_late", "table_out_of_date"), "table_failed_check", "table_changed"] if v == "data_wrong" or "data_wrong" in found else []
    done = ["sent_ontology_page", "sent_agent_instruction", "sent_clarification_rule", "sent_access_request", "owner_told", "platform_told", "sent_decision_brief", "proved", "sent_before"]
    corrected = any(f["type"] in truth.CORRECTIONS and f["state"] in truth.SENT for f in fixes)
    if v == "ai_wrong":
        sub = verdict.get("sub_cause")
        figures = ["answer_was_wrong", "answer_said"], [("certified_figure", "figure_withheld", "figure_disputed", "figure_unsound")]
        if sub in (*truth.NO_ANSWER, "should_have_asked"):          # no figure was wrong: there was none, or nobody can say which was meant
            figures = [], []
        return [*figures[0], *causes, *figures[1], *data, *done, *(["may_repeat"] if corrected else []), *(["say_which"] if sub == "should_have_asked" else []),
                "still_unanswered" if sub in truth.NO_ANSWER else "still_wrong"]
    if v == "data_wrong":
        return ["data_was_wrong", "answer_matched_table", *data[1:], *causes, *done, "ask_again_later", "still_wrong"]
    if v == "belief_wrong":
        return ["asked", "figure_was_right", "recomputed", "certified_figure", "source_sound", "other_definition", "still_wrong"]
    if v == "org_disagrees":
        return [("definitions_differ", "teams_differ", "definition_contested"), *causes, *data, *done, "still_wrong"]
    return ["not_settled", "person_read", "still_wrong"]


def _reply(verdict: dict, f: dict) -> str:
    return truth.compose([("flagged", "flagged_any", "asked"), *names_for(verdict, f["fixes"])], f)


def refresh(store, fix: dict) -> dict:
    """Write a reply again from what is on record now: what was really sent, and whether its test passed. Only while it is
    still a draft: a text that somebody may be reading at the desk is never changed under them."""
    if fix["type"] != "reply" or fix["state"] != "drafted":
        return fix
    f = truth.facts(store, fix)
    text = _reply(f["verdict"], f) if f["verdict"] else fix["draft"]
    if text != fix["draft"] and store.update("fixes", {"fix_id": fix["fix_id"], "state": "drafted"}, {"draft": text}) != 0:
        return {**fix, "draft": text}
    return fix


def draft_follow_up(ctx: Ctx) -> dict:
    """One question to the rater, asked only when its answer would change the verdict."""
    f = _facts(ctx, {}, ctx.findings())
    row = _row(ctx.case, "follow_up", "The rater", "One question for the person who gave the feedback",
               truth.compose([("marked", "asked"), "compared", "which_figure"], f))
    intents.run(ctx.store, "steward.follow_up", ctx.case["case_id"], None, [{"do": "insert", "table": "fixes", "row": row}, intents.log(NAME, "steward.follow_up", ctx.case["case_id"], {})])
    return row


def draft_recall_notice(store, case: dict, recall: dict) -> dict:
    """What somebody is told whose answer is taken back. The figure they were given is theirs; the corrected one is written
    only where it is established that everybody may see it."""
    row = _row(case, "recall_notice", "A person who used the answer", "Recall notice", "")
    row["handoff_ref"] = recall["recall_id"]
    f = {**truth.facts(store, {**row, "undo": None}), "recall": recall}
    # How late or how sound a table was is known for the case's own question. This person asked something else at another time, and only
    # their figure was checked: a notice says what is on the recall itself, and what went wrong with questions like theirs.
    said = names_for(f["verdict"], []) if f["verdict"] else []
    causes = [n.replace("cause_", "like_") for n in said if isinstance(n, str) and n.startswith("cause_")] + ["table_out_of_date"]
    row["draft"] = "\n\n".join(filter(None, (truth.compose([("recall_data", "recall_answer")], f), truth.compose(["recall_question", "recall_said", "recall_figure", "recall_figure_withheld", "recall_figure_disputed", "recall_figure_unsound", "recall_no_figure"], f, "\n"),
                                             truth.compose(causes, f), truth.compose((["ask_again_later"] if recall.get("corrected_value") is None else []) + ["check_what_you_built"], f))))
    store.insert("fixes", row)
    return row


# ---- what the change would touch -----------------------------------------------------------------------------------------
def _notes(ctx: Ctx, rows: list[dict], b: dict, told: dict) -> list[dict]:
    """What an approver must weigh: another certified definition, or another fix under way, that says something else; and how
    many of the last month's questions the change would touch."""
    store, case, out, seen = ctx.store, ctx.case, [], set()
    patches = [r["patch"] for r in rows if r["patch"]]
    sources = [p["to"] for p in patches if p["part"] == "source"]
    about = next(iter(sources), None) or next(iter(case.get("assets") or ctx.turn.get("cited_assets") or []), None)
    ev = [{"table": "cases", "id": case["case_id"]}]

    def conflict(name):
        if about and name and name not in seen:
            seen.add(name)
            out.append(Finding(NAME, "fix_conflict", {"asset": about, "with_definition": name}, ev, 0.9))
    if any(p["part"] in ("source", "measure", "aggregate", "page") for p in patches):
        for v in _every(told, "definition_match"):
            if v.get("definition") and not v.get("is_default"):
                conflict(v["definition"])
    under_way = store.select("fixes", {"type": ("in", list(PROVABLE)), "state": ("in", ["awaiting_approval", "approved", *truth.SENT])}, columns=["fix_id", "case_id", "patch"], order="created_at desc", limit=500)
    for x in under_way:
        for p in patches:
            y = x["patch"] or {}
            if x["case_id"] != case["case_id"] and (y.get("part"), y.get("metric"), y.get("window")) == (p["part"], p["metric"], p.get("window")) and y.get("to") != p["to"]:
                conflict(x["fix_id"])
    mine = {case["pattern_key"], *((b.get("failure_region") or {}).get("failing_keys") or [])}
    touched = set(case.get("assets") or ctx.turn.get("cited_assets") or []) | set(sources)
    if touched:
        # The month before the case, not the month before now: a draft that an outage delayed says the same.
        month = util.iso(util.parse_ts(case.get("opened_at") or util.iso()) - timedelta(days=30))
        known = {t["pattern_key"] for t in store.select("turns_redacted", {"domain": case["domain"], "time": (">=", month)}, columns=["pattern_key", "cited_assets"], order="time desc", limit=5000) if touched & set(t["cited_assets"] or [])}
        right = {i["pattern_key"] for i in store.select("benchmark", {"state": "active"}, columns=["pattern_key", "assets"]) if touched & set(i["assets"] or [])} - mine
        risky = any(p["part"] not in TRANSIENT for p in patches)
        out.append(Finding(NAME, "blast_radius", {"questions": len(known | right | mine), "at_risk": len((known | right) - mine) if risky else 0, "covered": len(right) if risky else 0}, ev, 0.9))
    good = []
    for f in out:
        try:
            f.validate()
        except ValueError:          # a name with a character no finding may carry is left out, and the fix is still drafted
            continue
        good.append({"finding_id": util.new_id("fnd"), "case_id": case["case_id"], "agent": NAME, "claim": f.claim, "value": f.value, "evidence": f.evidence, "confidence": f.confidence,
                     "cost": 0.0, "agent_version": VERSION, "created_at": util.iso()})
    return good


def _row(case, ftype, target, title, body, cause=None, patch=None) -> dict:
    return {"fix_id": util.new_id("fix"), "case_id": case["case_id"], "type": ftype, "target": target, "title": title,
            "draft": body, "proof": None, "state": "drafted", "mode": None, "created_at": util.iso(), "patch": patch, "cause": cause}


def _teams(ctx, names) -> list[str]:
    """Team names for a brief that leaves Arbiter: a team too small to hide one person is not named."""
    floor = int(ctx.cfg.get("privacy.min_group_size", 5))
    return sorted({privacy.safe_team(ctx.store, n, floor) for n in names or []}) or ["not enough ratings"]
