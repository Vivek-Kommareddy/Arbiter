> Working plan for the enterprise passes. "Today" figures were measured on
> 31 December on commit 5fd57e3, on invented data with deliberately heavy
> faults. They are not field rates. Nothing has run on a real workspace.

# Arbiter: enterprise bar and parallel build plan

**How this was made.** I read the board, rules, reasoning, all agents, the pipeline, approvals, the queue, the simulator and the platform adapter. I did not rerun the review scripts. "Today" figures are the reviews' independently checked numbers on invented, deliberately fault-heavy cases, so they are not field rates. Points marked **[code]** are things I found in the code that change the plan and are not in the reviews. Line numbers will move after Step 0.

---

## 0. Decisions that shape the plan

1. **Truth before breadth.** Adding agents or cases on top of today's text matching multiplies confident errors. The order is: stop false claims, hold what is uncertain, then add specialists.
2. **Unknown is a first-class answer.** Every new reader, platform call and stub returns `cannot_tell`, `unknown` or `None` by default. No stream can create a confident wrong verdict by being late.
3. **Holds now, rule changes by approval.**
   - Extra holds use FRIDAY's existing `hold` list. They only send more cases to a person.
   - Anything that changes *which verdict* is issued ships as `rules/challenger.yaml` (rule set v2). It becomes live only through a scored proposal that an admin approves.
   - The bar is measured under **both** the current rules and v2.
4. **A new agent must earn its place.** Remove it, and accuracy must drop on its own fault class. If it does not, it is deleted before release.
5. **Do not wire the certified route before the SQL reader is replaced.** Today the adapter never fills the route, which hides the false causes in production. Wiring it first would switch them on.

### Things found in the code that the plan must handle [code]

| Point | Consequence |
|---|---|
| `engine._board()` keeps one finding per claim type | Several causes, SQL parts or unhealthy tables cannot be represented. It must hold lists. |
| `_supervise` stops at `step < 12` | Six more agents make 13 dispatchable. The limit must become `2 * len(ROSTER)`. |
| `reasoning.observe` sets `source` and `definitions` only when the Diagnoser posted | Moving source health to a Lineage agent silently breaks belief and lesson signatures unless this changes at the same time. |
| Only `person_hash` is stored | Arbiter **cannot** look up a person's effective grants. The Access Steward can say "a policy exists here", never "this person was filtered". |
| The verifier identity reads certified sources only | The Repairer can prove window, filter, measure and join causes by recomputing. It cannot recompute from an *uncertified* wrong table, so that share is reported as unexplained. |
| Finding type `id` allows spaces and 160 characters | This is how a person's name reached a finding. New claims need narrower types. |
| `CaseDetail.tsx` hard-codes the sub-cause list | New sub-causes would be invisible to reviewers. The list must come from the API. |
| Learned counts already contain double-counted and false labels | On upgrade, memory is rebuilt from stored cases, not carried over. |

---

# PART 1. THE ENTERPRISE BAR

**Terms**
- **Escape:** a wrong verdict, wrong cause or missing second cause that no person was asked to check.
- **Family:** one type of planted fault or variation.
- **Distinct signature:** see criterion 19. Raw case counts never count.
- All bounds are one-sided 95% exact binomial. With zero failures, 600 cases support "at most 0.5%", 3,000 support "at most 0.1%" and 300 support only "at most 1%".

## 1.1 Pass/fail criteria (no workspace needed)

| # | Criterion | Today | Pass |
|---|---|---|---|
| **1** | **Escapes.** Scenario suite, reruns off and on, current rules and v2 | 60% wrong plus 20% partial, unreviewed (15 stress families) | Pooled upper bound ≤ 0.5%. Every family: at least 600 distinct cases and at most 1 escape. |
| **2** | **Not over-cautious.** Clean single-cause control, ≥ 1,000 distinct cases in varied wording and SQL | Not measured on varied input | ≥ 95% right. New holds send ≤ 10% more of them to a person. |
| **3** | **SQL reading.** Golden set (≥ 400 labelled statements, starting from the 105) plus ≥ 10,000 generated pairs | Of 105: 39 false clears, 14 false accusations | At quality `exact`: 0 false differences, 0 false clears. Not `exact`: ≤ 5% of the golden set, listed by reason. |
| **4** | **Numbers and periods.** ≥ 5,000 rendered figures (units, scales, locales, dates or counts first, negatives, lists) and ≥ 5,000 period predicates checked day by day | Common phrasings misread | 0 silent misreads. Ambiguity posts a typed reason. ≤ 5% ambiguous on the single-figure subset. |
| **5** | **Same meaning, same verdict.** Rewriting SQL or wording, renaming the company or rescaling amounts | Cause accuracy 27/27 falls to 18/27 with one table alias | The verdict and cause never change to a *different* one. They may become "a person decides". |
| **6** | **Compound faults.** Every valid pair of causes, plus sampled triples | One cause dropped, 100% unreviewed | All causes named, or a person is asked: ≥ 99.5%. One draft per named cause. |
| **7** | **Unknown faults.** Leave-one-cause-out, plus faults outside the taxonomy (currency, HAVING, time zone) | Relabelled as a known cause | ≥ 99% reach a person. |
| **8** | **Data faults.** ≥ 5,000 generated table histories against an independent oracle | Routine rebuilds give `data_wrong`, unreviewed | 0 unreviewed `data_wrong` from benign operations. Investigation delay never changes the finding. The named table is the origin, not a decoy. |
| **9** | **Checker faults.** 1% to 30% planted checker errors over 10,000 right answers | 18% unreviewed false "AI wrong" in the constant-factor family | Unreviewed false `ai_wrong` ≤ 0.5%. |
| **10** | **Statistical claims.** 10,000 simulated worlds each, exact error rates | Useless fix called "helped" 59% to 98%; useless fix passes proof up to 43%; random ratings called a team split up to 63% | Useless fix "helped" ≤ 5%, harmful fix ≤ 1%, silence is always "inconclusive". Useless fix passes proof ≤ 5%. Random split ≤ 5%. False table alerts ≤ 10% of all alerts. Flaky answers blamed on a table ≤ 5%. Interval coverage ≥ 93%. Power is published for each. |
| **11** | **Labels.** ≥ 5,000 random orders of confirm, overturn, helped, second look, close without action | An overturned verdict stays "true"; a dismissal counts as "no fault" | The latest human ruling always wins. Dismissals teach nothing. No fix result alone confirms a cause. |
| **12** | **Decision integrity.** All interleavings of two approvers and one worker, plus every field changed after approval | Rejected fix sent; swapped text sent | One decision per fix. Rejected is never sent. At most one automatic send per fix. Text that differs from what was approved is never sent. |
| **13** | **Separation of duties and audit.** Generated matrix of history × action × role, compared with a separately written table. ≥ 5,000 random log tamperings through raw SQL | One person can do everything; tampering unnoticed | No single person can complete the chain. Every edit, deletion, insertion or reorder after sealing is found and located. 0 false alarms. |
| **14** | **Privacy.** Canary strings in every input field, SQL literal and staff text box; joining and differencing attacks over all endpoints on ≥ 2,000 random small organisations | Name reached a model prompt; floor of five bypassed | 0 canaries in findings, messages, prompts, logs, exports or outbound. No "you were mistaken" verdict maps to fewer than five people, except for the reviewer working that case. |
| **15** | **Failure sweep.** Every write position fails once, before and after it is applied, in all 13 seeded scenarios | 29% of 1,694 trials ended differently | Final state equals the clean run (retry log rows excluded). 0 agent strikes caused by the store. 0 stuck cases that health does not report. |
| **16** | **Outages.** 5 minutes to 12 hours, one or all dependencies, flapping | 45 minutes sets aside all 46 cases | 0 cases set aside. One alert per outage. Work resumes by itself and matches the clean run. |
| **17** | **Restore.** Copy at random points of a played month, continue, restore, replay | Fix sent twice; no procedure | 0 repeat sends without a person. Every later complaint has a case again. Every migration path reaches the same schema. |
| **18** | **True sentences.** Every sentence shown or sent, over all states, compared with independently written checks | 84 of 141 replies untrue in the verifier's played history | 0 false claims and 0 blanks. ≥ 95% of a planted list of false sentences caught. |
| **19** | **Test honesty** | 77 behaviours in 8,000 runs; 9 of 11 meaningful planted faults survive | ≥ 20,000 **distinct input signatures** passing, with distinct behaviours and the growth curve published beside them. Mutation kill rate ≥ 95%, with a written reason for each survivor. Hidden families run once per release and reported even when poor. Each new agent passes its ablation test. |
| **20** | **Usable and affordable** | Desk silently cuts at 500; no keyboard path; about 260 statements per case | Every waiting fix is reachable by paging in 10,000 generated queues. Approve and review work by keyboard alone. 0 serious accessibility violations on every route, role and theme. ≤ 260 statements and ≤ 8.0 cost units per case. Change-gate tests under 5 minutes on 4 cores; nightly under 20. |

## 1.2 What only a real workspace can settle

1. Trace and annotation table shapes, and whether the SQL is in the trace at all (U1, U2).
2. Whether real Genie SQL falls inside what the reader calls `exact`. Measure the unreadable rate on the first few hundred statements (U22).
3. The ontology and metric view reply shape behind the certified route (U24).
4. Whether the checker honours a stated date and returns its period and unit (U5).
5. Whether a draft in a rerun request changes Genie's answer. Every "proved" depends on it (U7).
6. Real variation from run to run, which sets how many reruns a proof needs.
7. Whether the identities may read lineage, table history, row filter and mask metadata, and how fresh lineage is.
8. Delta commit speed and conflicts at 500 responses an hour (U25, U26, U30).
9. Rate-limit behaviour and real prices (U18).
10. Redaction recall on real questions, judged by the privacy owner (U38).
11. Whether the app proxy blocks cross-site requests and forged identity headers.
12. Whether an owner can switch off append-only protection, and who holds that right.
13. Real confidence calibration, fault mix and reviewer agreement.
14. The compliance gate (B1 to B3), which only the compliance owner can clear.

---

# PART 2. STEP 0: SHARED CONTRACTS (one person, merged before any stream starts)

After Step 0, every file in this part is **frozen** unless a stream is named as its later owner. Changes go through a one-line contract request to the integrator. Step 0 must keep all 269 tests green: stubs return "unknown", and new agents post `skipped: not_built`.

## 2.1 Finding field types (`board/findings.py`)

Keep `num int bool id ids enum`. Add:

| Type | Accepts |
|---|---|
| `name` / `names` | `^(agent:)?[A-Za-z0-9_$\-]+(\.[A-Za-z0-9_$\-]+){0,3}$`, up to 160 characters, no spaces |
| `token` | `^[a-z0-9_]{1,64}$` |
| `date` | `YYYY-MM-DD` |

**Rule:** a SQL literal never enters a finding. A segment is echoed only when it equals the certified one; otherwise the value is `other_value`. A period is shown as dates.

## 2.2 Claims

`+` means fields added to an existing claim.

```python
# Context Keeper
"resolved_request":  {"metric":"token","window":"token","window_start":"date","window_end":"date","grain":"token",
                      "has_segment":"bool","turns_used":"int","changed":"bool"},
"context_lost":      {"slot":SLOT},                    # Genie dropped something the person had set
"context_overcarried":{"slot":SLOT},                   # Genie kept something the person had changed
"ambiguous_slot":    {"slot":SLOT,"candidates":"int"}, # SLOT = enum:metric|window|segment|unit|grain

# Access Steward (policy metadata only)
"visibility_full":   {"assets":"names"},
"visibility_scoped": {"asset":"name","mechanism":"enum:row_filter|column_mask|dynamic_view","affects_measure":"enum:yes|no|unknown"},
"visibility_unknown":{"assets":"names"},

# Forensic
"sql_diff": + {"kind":"enum:source|measure|aggregate|window|segment|extra_filter|missing_filter|fan_out|grain|partial_rows|agent|none|unclear",
               "quality":"enum:exact|partial|unreadable","differences":"int",
               "expected_start":"date","expected_end":"date","found_start":"date","found_end":"date"},
"sql_part": {"part":"enum:source|measure|aggregate|window|filter|join|grain|rows|agent",
             "outcome":"enum:same|different|cannot_tell",
             "relation":"enum:other|missing|extra|negated|shifted|wider|narrower|off_by_one_day|unbounded|fan_out|fan_out_possible|none",
             "expected":"name","found":"name","expected_start":"date","expected_end":"date","found_start":"date","found_end":"date"},
"sql_unavailable.reason": + unknown_syntax|bound_parameter|dynamic_table|not_a_query|too_large,

# Verifier
"answer_correct" / "answer_incorrect": + {"unit":"token","period_start":"date","period_end":"date","routes_agree":"int"},
"answer_unverifiable.reason": + ambiguous_number|shape|scale|period_mismatch|segment_mismatch,
"unit_or_scale_mismatch": {"factor":"num","unit":"token","stated":"enum:wrong|missing"},

# Reconciler
"reconciles":         {"identity":IDENTITY,"gap":"num"},
"does_not_reconcile": {"identity":IDENTITY,"side":"enum:answer|verified|unknown","gap":"num"},
     # IDENTITY = enum:sum_of_parts|numerator_over_denominator|roll_forward|sub_periods
"definition_match":   {"definition":"name","value":"num","matches":"bool","is_default":"bool"},   # one per definition
"check_conflict":     {"between":"enum:sql_matches_route|second_route|reconciliation","gap":"num"},

# Lineage (takes source health over from the Diagnoser)
"source_unhealthy": + {"check": + schema_change|partial_load|null_spike|duplicate_keys, "depth":"int","cited":"name",
                       "material":"enum:yes|no|unknown","at_turn":"bool"},
"source_healthy":   + {"depth":"int","complete":"bool"},
"source_changed":   {"asset":"name","operation":"enum:data_load|schema_change|metadata|restore|unknown","hours_before":"num"},  # a lead only
"source_unknown":   {"asset":"name","reason":"enum:no_history|no_access|not_a_table|unreachable"},

# Diagnoser
"context_cause":    + {"basis":"enum:experiment|coincidence|elimination","derived_from":"enum:none|sql_forensics|status|lineage"},
"no_context_cause": + {"observation":"enum:none|filter|join|aggregate|rows|unit|unclear_sql"},
"intermittent":     {"passes":"int","runs":"int","low":"num","high":"num"},
"experiment.name":  + clause_repair|value_as_of|rate_comparison,

# Repairer
"minimal_repair":   {"clause":"enum:window|filter|measure|aggregate|join|source","matches":"bool","value":"num","target":"num","alternatives":"int"},
"no_single_repair": {"tried":"int"},
"gap_part":         {"part":"enum:window|filter|measure|aggregate|join|source|unexplained","share":"num","value":"num"},

# Sceptic
"sceptic_test": {"against":"token","test":"enum:clause_repair|second_route|value_as_of|repeat_baseline|definition","outcome":"enum:survived|broke|could_not_test"},

# Reader, Tracer, Steward
"stated_expectation": + {"about":"enum:value|period|breakdown|source|format"},
"rating_split":       + {"strength":"enum:clear|unclear|none","p_value":"num"},
"fix_conflict":       {"asset":"name","with_definition":"name"},
"blast_radius":       {"questions":"int","at_risk":"int","covered":"int"},

# Any agent
"could_not_check":    {"what":"enum:model|ontology|history|lineage|visibility|route|quality","reason":"enum:unreachable|no_access|not_configured|malformed"},
"skipped.reason":     + not_built
```

## 2.3 Sub-causes (taxonomy)

Add to the schema: `wrong_join_grain`, `wrong_filter`, `wrong_aggregation`, `presentation_error`, `lost_context`.

- `board/schema.py`: `CORE_SUB_CAUSES` (today's eight), `PROPOSED_SUB_CAUSES`, and `SUB_CAUSES` as both together.
- `active_sub_causes(store)` returns the eight plus any an admin has approved through the rule set.
- Until approved, the Diagnoser posts `no_context_cause` with an `observation`, and the case goes to a person.
- Belief may always hold the new causes, because it never issues a verdict.
- Fix types: `wrong_join_grain`, `wrong_filter`, `wrong_aggregation` and `lost_context` use `agent_instruction`. `presentation_error` uses `agent_instruction` with a unit rule.

## 2.4 Belief variables (Step 0 adds them; then stream C owns `core/reasoning.py`)

New hypotheses are the five sub-causes plus `unmodelled`, which maps to `unresolved`. Priors: 13 sub-causes at 0.04 each, `data_wrong` 0.13, `belief_wrong` 0.09, `org_disagrees` 0.08, `no_fault` 0.13, `unmodelled` 0.05. Numbers below are **design-time estimates**, labelled so in code.

`WRONG_NUMBER` gains `wrong_join_grain`, `wrong_filter`, `wrong_aggregation` and `lost_context`.

| Variable | Outcomes and main likelihoods (default in brackets) | Settled by |
|---|---|---|
| `forensic` (extended) | + `aggregate` [.01] wrong_aggregation .8; `filter` [.01] wrong_filter .8; `join` [.01] wrong_join_grain .7; `unclear` [.15] | Forensic |
| `context` | `lost` [.02] lost_context .5; `overcarried` [.02] lost_context .4; `ambiguous` [.04] should_have_asked .6; `clear` the rest | Context Keeper |
| `visibility` | `scoped` [.05] no_fault .3; `full` [.65]; `unknown` [.30] | Access Steward |
| `units` | `scale` [.02] presentation_error .85; `none` the rest | Verifier |
| `reconcile` | `answer_side` [.05] wrong-number causes .4; `check_side` [.03] no_fault .2, unmodelled .2; `holds` [.45]; `untested` the rest | Reconciler |
| `definition` | `other` [.02] org_disagrees .5; `default_or_none` the rest | Reconciler |
| `repair` | `supports:<clause>` [.02], matching cause .6; `none_match` [.2] unmodelled .6, wrong_source .4; `untested` the rest | Repairer |
| `variation` | `intermittent` [.10] unmodelled .4, no_fault .3; `steady` the rest | Diagnoser |

Rules for belief:
- `cause` is not updated when `derived_from != none`. `region` and `deep` recomputes that reuse the checker's figure are treated the same way. `sceptic_test` is never a variable.
- `source` is now settled by Lineage, and `definitions` by the Reconciler.
- `unmodelled` has near-uniform likelihoods, so improbable evidence raises it.

`EXPERIMENTS` order and rough cost: context_keeper 0; access_steward 0; forensic 0 (after context_keeper); reader 0; tracer 0; verifier 0.1 (after context_keeper); lineage 0; reconciler 0.4 (after verifier, forensic); diagnoser 0.6 (after verifier, forensic, lineage); repairer 0.6 (after diagnoser, access_steward); sceptic 0.3 (after repairer); analyst 1.2 (after diagnoser); hunter 3.5 (after diagnoser). Since 2 January 2027 the hunter runs after the verdict, for at most 2 units (docs/agents.md).

## 2.5 Charters (`config/charters.yaml`)

| Agent | Claims (plus `skipped`, `could_not_check`) | Cost cap | Reruns | Model | Identity |
|---|---|---|---|---|---|
| **context_keeper** (new) | resolved_request, context_lost, context_overcarried, ambiguous_slot | 0.05 | no | yes (closed list) | app |
| **access_steward** (new) | visibility_full, visibility_scoped, visibility_unknown | 0 | no | no | app |
| **lineage** (new) | source_unhealthy, source_healthy, source_changed, source_unknown, experiment | 0.3 | no | no | verifier |
| **reconciler** (new) | reconciles, does_not_reconcile, definition_match, dual_definition, check_conflict | 0.8 | no | no | verifier |
| **repairer** (new) | minimal_repair, no_single_repair, gap_part, experiment | 1.0 | no | no | verifier |
| **sceptic** (new) | sceptic_test | 0.5 | yes | no | hunter |
| forensic | + sql_part | 0 | no | no | app |
| verifier | + unit_or_scale_mismatch | 0.5 | no | no | verifier |
| diagnoser | **remove** source_*, dual_definition; + intermittent | 3.0 | yes | no | hunter |
| steward | fix_conflict, blast_radius (new charter entry) | 0.2 | no | no | app |

Others are unchanged. Create the six agent folders with `agent.py` (stub), `prompt.md` and `test_agent.py`, and register them in `ROSTER`. All six join `SETTLED_SKIPS`.

## 2.6 Hold reasons (closed list, FRIDAY; no verdict changes)

`compound_cause`, `cause_by_elimination`, `cause_by_coincidence`, `check_conflict`, `ambiguous_number`, `source_material_unknown`, `visibility_scoped`, `intermittent`, `unmodelled_evidence`, `answer_matches_other_definition`, `sceptic_broke_it`, `unverified_split`.

`visibility_unknown` alone does **not** hold, because in a workspace without metadata access it would hold everything. It only removes figures from replies.

## 2.7 Rule set v2 (`rules/challenger.yaml`, live only after admin approval)

```yaml
version: "2027.01-4"
order: [ai_wrong_failed_turn, org_other_definition, ai_wrong, ai_wrong_presentation, ai_wrong_unchecked, data_wrong, org_disagrees, belief_wrong]
rules:
  org_other_definition:  {verdict: org_disagrees, needs: [definition_match.other]}
  ai_wrong:              {verdict: ai_wrong, needs: [answer_incorrect, context_cause], not: [visibility_scoped.limits]}
  ai_wrong_presentation: {verdict: ai_wrong, sub_cause: presentation_error, needs: [unit_or_scale_mismatch.shown]}
  ai_wrong_unchecked:    {verdict: ai_wrong, needs: [context_cause.unchecked], not: [answer_correct, answer_incorrect, visibility_scoped.limits]}
  data_wrong:            {verdict: data_wrong, needs: [answer_correct, source_unhealthy.suspect]}
  belief_wrong:          {verdict: belief_wrong, needs: [answer_correct, source_healthy, stated_expectation], not: [source_unhealthy, visibility_scoped.affects]}
  # ai_wrong_failed_turn and org_disagrees unchanged
review_if: [context_cause.elimination, context_cause.coincidence, source_unhealthy.untested, check_conflict, visibility_scoped.open, intermittent, answer_unverifiable+rating_split.team_lines]
```

As the file stands now: it has changed since the plan was written, and the file counts. It explains every derived name at its head.

## 2.8 Tables and columns (`board/schema.py`, `SCHEMA_VERSION = 4`)

**New tables**

| Table | Tier | Columns |
|---|---|---|
| `intents` | analytics | intent_id, kind, subject, target_state, effects json, done json, state, created_at, updated_at |
| `breakers` | analytics | dependency (key), state (closed, open, half_open), failures int, open_until ts, changed_at, reason |
| `spans` | restricted | span_id, trace_id, case_id, work_id, attempt int, step, agent, dependency, outcome, error_type, frames json, error_ref, duration_ms, started_at |
| `metrics` | analytics | metric_id, name, value float, at ts |
| `change_requests` | analytics | request_id, action, subject, change json, before_digest, requested_by, reason, state, decided_by, decision_reason, created_at, expires_at, decided_at |
| `seals` | analytics, append-only | seal_id, table_name, first_id, last_id, row_count int, root, previous_root, signature, sealed_at |
| `staff_notes` | restricted | note_id, subject, author, text, digest, erased bool, created_at |
| `audit_samples` | analytics | sample_id, verdict_id, case_id, stratum, probability float, drawn_at, outcome, decided_at |
| `assignments` | analytics | assignment_id, item_type, item_id, assignee, assigned_by, due_at, state, updated_at |
| `delegations` | analytics | delegation_id, person, delegate, role, starts_at, ends_at, granted_by, state |
| `intake_shares` | analytics | share_id, turn_id, kind, at ts |
| `migrations` | analytics | migration_id, checksum, applied_at, rows int |

**Changed tables**

| Table | Change |
|---|---|
| `cases` | + `reopened_at` ts, `reopened_by_fix` str, `metric` str |
| `verdicts` | + `contributing` json `[{cause, asset, basis, confidence}]`, `basis` str, `skipped_review` bool, `review_reasons` json |
| `fixes` | + `digest` str, `patch` json, `decision_token` str, `cause` str. New state `check_at_target` |
| `approvals` | + `digest` str, `opened` json. **`append_only: True`**. New decision `sent_back` |
| `recalls` | + `reason` str (corrected, source_was_stale, unknown) |
| `precedents` | + `scope` str (pattern, metric), `metric` str, `effective_from` ts, `expires_at` ts |
| `work` | + `waiting_on` str, `error_ref` str. New kind `sentinel_check` |
| `work_runs` | + `trace_id` str, `error_ref` str |
| `settings` | + `version` int |
| `eval_set` | + `strength` str (blind, reviewer, answer_key, fix_effect), `causes` json |

`board/grants.py`: add an `arbiter-seal` identity (writes `seals`, reads the log) and make every new restricted table explicit.

## 2.9 Platform calls (`core/platform.py`; the base class returns "unknown")

```python
@dataclass Verified:        + unit, period_start, period_end, segment, source, definition   # all None by default
@dataclass Asked:           question:str; metric; window; window_start; window_end; segment; grain; turns_used:int=1; changed:bool=False
@dataclass Interval:        start:date; end:date                                             # half-open
@dataclass CertifiedRoute:  source; measure; aggregate; window:Interval|None; filters:dict; segment; agent; joins:list; unique_keys:dict; provenance; unknown:list[str]
@dataclass Definition:      id; source; measure; aggregate; owner; is_default:bool
@dataclass RecomputeSpec:   source; measure; aggregate; window:Interval; filters:dict; join:dict|None
@dataclass HistoryEvent:    at; operation:enum(data_load|schema_change|metadata|restore|unknown); rows:int|None; version:int|None
@dataclass Edge:            upstream; downstream; columns:list|None
@dataclass Visibility:      asset; mechanism:enum|None; affects_measure:enum; known:bool

verify(question, at=None, asked:Asked|None=None) -> Verified
resolve(turns:list[dict]) -> Asked                       # earlier turns of the same person, oldest first
certified_route(question, at=None) -> CertifiedRoute|None
definitions(question) -> list[Definition]
recompute(spec, at=None) -> Verified                     # Arbiter-built read-only query on allow-listed certified sources
value_as_of(spec, version_at) -> Verified                # table time travel
history(asset, until) -> list[HistoryEvent]|None
lineage(asset, depth=3) -> list[Edge]|None
visibility(assets) -> list[Visibility]
join_max_rows(table, keys) -> int|None
asset_health(asset, at)                                  # must be as of `at`, never "now", when `at` is given
```

- `Ctx.asked()` calls `resolve` once per case. For a standalone question it returns the original text unchanged. All callers of `verify`, `rerun` and `prove` use it.
- `Unavailable` is always re-raised, never turned into "nothing found".

## 2.10 Shared functions

| Signature | Later owner | Step 0 delivers |
|---|---|---|
| `sqlshape.read(sql, at, tz="UTC", fiscal=None) -> QueryShape` (quality, reasons, tables, value lineage, aggregates, window:Interval, filters, joins, flags) | A | stub: `unreadable` |
| `sqldiff.compare(shape, route) -> list[Part]`, `sqldiff.headline(parts)` | A | stub: `cannot_tell` |
| `periods.interval_of(predicates, at, tz, fiscal) -> Interval|None`, `periods.window(token, at, fiscal)` | A | stub: None |
| `answer.read(text, metric=None, unit=None) -> AnswerFrame` (kind, value, unit, scale, candidates, ambiguous, items) | A | wraps `extract_number` |
| `stats.binom_interval`, `difference(a, b)`, `split_test(ratings)`, `benjamini_hochberg`. **Standard library only** | C | signatures; defaults mean "inconclusive" |
| `effect.fix_effect(...) -> {verdict: helped|harmed|inconclusive, low, high}` | C | stub: inconclusive |
| `store.claim(table, where, values, token_column) -> bool` (compare and set) | D | **full** |
| `store.update_setting(key, fn, by)` (versioned) | D | **full** |
| `store.StoreUnavailable(maybe_applied)`, included in `TRANSIENT` | D | **full class**, raised by D |
| `intents.begin(store, kind, subject, target, effects)`, `apply`, `replay` | D | runs effects directly |
| `breaker.allow(dependency)`, `record(dependency, ok)`, `status(store)` | D | always closed |
| `obs.span(...)`, `obs.failure(exc) -> error_ref` | D | no-op |
| `duties.conflict(store, action, subject, person) -> str|None` | E | None |
| `duties.request(store, action, subject, change, by, reason)` | E | applies directly |
| `approvals.digest(fix) -> str` over id, type, title, target, draft, patch, proof | E | **full** |
| `privacy.staff_text(store, subject, author, text) -> note_id`, `privacy.project(row, viewer, cohort)` | E | pass-through |
| `log.read(store, viewer, ...)` | E | as today |
| `truth.check(claim, facts) -> bool`, `truth.sentence(outcome, facts) -> str` | F | None (falls back to today's text) |
| `engine.active_rules(store)`, `engine.decide(...)` returning + `contributing`, `basis`, `review_reasons` | C | empty values |
| `precedents.record_ruling(store, metric, domain, decision, by, reason, effective_from, expires_at)` | C | today's behaviour |

## 2.11 Refactors, configuration and dependency

- Move `review` and `second_look` from `core/pipeline.py` to a new `core/review.py`, and re-export them. `second_look` gains `verdict` and `sub_cause`, required when the person disagrees.
- Add `app/backend/product.py`, an empty router included by `main.py`, so F never edits `main.py`. Add `GET /api/meta` (sub-causes, claim names, states).
- `_supervise`: raise the step limit. `_write_verdict` stores the new columns.
- `config/arbiter.yaml`: `features.sql_parser: true`; `calendar: {timezone, fiscal_year_start_month}`; `duties: {two_person: true}` (**not** runtime-editable); `slo.decide_hours`, `slo.review_hours`; `queue.run_seconds: 600`, `queue.max_wait_hours`; `breaker.*`; `verify.metric_identities: {}`; `lineage.max_depth: 3`; `stats: {min_effect, alpha: 0.05}`. Remove `statistical_layer`, which nothing reads.
- New alert kinds: `dependency_down`, `invariant_broken`, `audit_chain_broken`, `approval_text_changed`, `restricted_read_volume`, `human_target_missed`, `one_person_mode`.
- **SQL parser.** Recommended: pinned `sqlglot` behind `sqlshape.read`. From general knowledge it is MIT-licensed pure Python with a Databricks dialect, but it is not installed here and I did not verify this. Step 0 runs a short spike with this pass test: licence and hash confirmed, no required extra packages, ≥ 90 of the 105 corpus statements parsed without an unknown node. If it fails, A writes a scoped parser behind the same signature. Pin it in both `requirements.txt` and the job dependency lists in `databricks.yml`.
  - **Spike result (Step 0): passed.** `sqlglot==30.41.0` is pinned in both places. Measured on Python 3.13 in a sandbox, not in a workspace:

    | Check | Measured |
    |---|---|
    | Licence | MIT, in the package metadata and in its LICENSE file |
    | Hash | The downloaded wheel matches the one PyPI lists: sha256 `fe974bf4560d68a748c2defe14eba2873af6308a16fb43aa482d7539d86ae502` |
    | Required packages | None. The optional extras (`c`, `rs`, `dev`) are not used |
    | Dialect | `databricks` is included |
    | Corpus | All 105 of 105 statements parsed with no error. 99 have no unknown node (pass mark 90). The other 6 use a function the parser does not know by name: `MEASURE` (2), `try_sum` (2), `IDENTIFIER`, `range` |
    | Speed | Import 0.33 s. One statement: median 0.24 ms, slowest 44 ms |

  - The corpus is invented SQL. Nothing here was run on SQL that Genie wrote. "Parsed" means a tree came back, not that the shape read from it is right: criterion 3 measures that. The pins carry a version, not a hash, so an install does not check the hash.

## 2.12 What the streams should know first (measured at the end of Step 0)

On the 46 seeded cases, reruns off and on. Verdicts, confidence and holds are the same as before Step 0.

| For | Point |
|---|---|
| A | A SQL literal no longer reaches a finding: a period outside a few fixed forms is `other_value`. The forms are in `agents/forensic/agent.py`; replace them with dates from `periods`. |
| B | The Diagnoser does not set `basis`, `derived_from` or `observation` yet, so a cause it reads off the Forensic finding is still counted twice in belief. |
| B | Lineage and the Reconciler are working agents, not stubs. They do the checks the Diagnoser used to do. |
| B, C | An agent that posts `could_not_check`, or a `skipped` other than `not_applicable`, settles no variable by its silence. What it did find still counts. |
| C | With eighteen causes belief is more spread out: the Analyst runs on 7 cases, against 3 before. With hosted models on, that is more paid calls. Tune `deep_dive_below` and `deep_dive_entropy`. |
| C, D | Store statements per case, for the investigation and the benchmark harvest, without intake: about 175 with reruns off and 250 with them on (158 and 233 before Step 0). Criterion 20 allows 260, and four agents are not built yet. |
| D | `resolve` runs once per `Ctx`, and a case has several. If it ever costs something, keep its result. |
| D, E | `staff_notes` has no time to live. Decide it with the legal hold before anything writes to it. `spans` are removed after `privacy.retention_days`. |

---

# PART 3. SEVEN PARALLEL WORKSTREAMS

```
Step 0 ──► A Reading ─────────┐
       ├─► B Investigators ───┤
       ├─► C Decision ────────┤
       ├─► D Platform & flow ─┼─► Integration ─► hidden families ─► release bar
       ├─► E Control ─────────┤
       ├─► F What people see ─┤
       └─► G Scenario foundry ┘
```

**Rules for every stream**
- Edit only files you own. New tests go in your own test folder.
- If your change makes an existing shared test wrong, edit only that function and list it in the hand-back.
- Do not edit README, `docs/handback.md` or `docs/untested.md`. Send text to the integrator.
- Turn the relevant review script into a failing test **before** fixing.

**Early deliveries, in this order, so others can use them**
1. G: `ScenarioPlatform` with the clean control and ten fault layers.
2. A: `answer.read` and `periods`.
3. C: `stats`.
4. D: `StoreUnavailable` handling.

---

## A. Reading: SQL, periods, numbers and remarks

**Goal.** Never state a difference that is not proven. This closes the root cause of the false SQL causes and the "it said 3" replies.

**Owns:** `core/sqlshape.py`, `core/sqldiff.py`, `core/periods.py`, `core/answer.py`, `core/sqlscan.py` (kept only as a refusal fallback), `core/util.py`, `intake/signals.py`, `agents/forensic/`, `agents/reader/`, `tests/reading/`.

**Build**
1. `QueryShape`: per output value, the base tables and columns that feed it (through CTEs, aliases and subqueries), aggregate tree, conditions with AND/OR/NOT kept, joins with keys, and flags for DISTINCT, LIMIT, sample and set operations. Any unrecognised node makes that **field** unknown, not the whole statement.
2. `periods`: turn date conditions into `[start, end)` at the turn's own time, including fiscal calendars, `BETWEEN` on dates versus timestamps, and month ends.
3. `compare`: every part as same, different or cannot_tell. Report **all** differences. Fan-out is `fan_out` only when the join key is known not to be unique, otherwise `fan_out_possible`.
4. `answer.read`: choose the figure tied to the metric or its unit. If candidates remain, mark it ambiguous. `extract_number` becomes a wrapper returning `None` when ambiguous, which also protects reruns, recalls and the benchmark.
5. Reader: typed remarks with negation, last statement wins, and questions ignored. "By region, not total" becomes `about: breakdown`, not a stated value.

**Relies on:** `CertifiedRoute`, `Asked`. **Must not touch:** Diagnoser, Verifier, platform files.

**Proof**
- Golden set ≥ 400 statements. The 105 corpus gives 0 false clears and 0 false accusations at `exact`.
- Generator that builds a query plan first, then renders ≥ 12 equivalent styles and ≥ 20 meaning-changing mutations, 10,000+ pairs. It must not import the reader.
- An executed subset: G's small SQLite database confirms equivalent forms give equal results and mutations change them.
- Period predicates compared day by day by brute force.
- Fuzzing: random token insertion never raises and never yields a confident field.
- Literal canaries: none appear in any finding.

---

## B. Investigators: thirteen specialists that gather evidence

**Goal.** Real investigative depth, each specialist with its own evidence and its own proof of usefulness.

**Owns:** `agents/base.py`; `agents/{verifier,diagnoser,hunter,tracer,analyst,context_keeper,access_steward,lineage,reconciler,repairer,sceptic}/`; `tests/investigators/`.

It can be split between two people with no shared files:
- **B1:** `base.py`, verifier, reconciler, context_keeper, access_steward, tracer.
- **B2:** diagnoser, lineage, repairer, sceptic, hunter, analyst.

**Build**

| Agent | New depth |
|---|---|
| Context Keeper | Builds the full question from earlier turns. Detects a dropped or wrongly kept filter. A topic switch must reset. |
| Verifier | Passes the turn's date; rejects a check whose returned period or segment differs from the question; compares lists and rankings by kind; separates unit errors from wrong numbers. |
| Reconciler | Tests *both* figures against arithmetic declared for the metric (never for distinct counts). Recomputes under each certified definition. Posts `check_conflict` when the SQL matches the route exactly but the checker disagrees. |
| Access Steward | Reports row filters, masks and dynamic views on cited tables. Policy metadata only. |
| Lineage | Health **as of the turn**, up to three levels up. Separates routine loads from schema changes. Marks materiality by comparing the value at two table versions where possible, otherwise `unknown`. |
| Diagnoser | A cause needs a proven SQL difference *and* a wrong figure. A window or metric match alone is `coincidence`. "Nothing else fits" is `elimination`. Access tests compare two rates with a correction for the number of suspects, and post `intermittent` when identity makes no difference. |
| Repairer | Undoes one part at a time through `recompute` and splits the gap. Two repairs that both match means `alternatives: 2`, never a cause. Reports the unexplained share. |
| Sceptic | Picks the cheapest test that would overturn the current explanation, and runs it. |
| Tracer | Uses `stats.split_test`, with at least 3 ratings in each of two teams. |
| Analyst | Gains probes over the new evidence; receives no SQL literals. |

**Relies on:** 2.2, 2.9, A's `answer.read`, C's `stats`. Unit tests use small fakes until G's platform lands. **Must not touch:** `agents/friday`, rules, `core/`, `fixtures/`.

**Proof**
- Each agent: right, wrong, unknown, unreachable and over-budget cases; charter respected.
- **Ablation:** removing each new agent lowers accuracy or raises escapes on its own family.
- Lineage: generated graphs with decoy unhealthy tables that do not feed the figure.
- Access test: 10,000 simulations over flip rates 0 to 0.9 and 1 to 5 suspects.
- Repairer: gap parts sum to the gap; coincidental-match traps never name a cause.
- Sceptic: equal numbers of seeded right and wrong explanations, blind; report wrong ones caught per rerun.

---

## C. Decision, belief, learning and proof statistics

**Goal.** Verdicts that carry all causes and admit ignorance, and learning that rests only on trustworthy labels.

**Owns:** `rules/` (all), `core/reasoning.py`, `agents/friday/`, `core/learning.py`, `core/evals.py`, `core/judge.py`, `core/stats.py`, `core/effect.py`, `core/fixes.py`, `core/ledger.py`, `agents/auditor/`, `agents/librarian/`, `tests/decision/`.

**Build**
1. Engine: `_board` holds lists; `decide` returns the primary verdict plus `contributing`, `basis` and `review_reasons`; rules are cached by version.
2. FRIDAY: apply the holds in 2.6. The existing challenge step uses the Sceptic's result. A paid agent is skipped when no outcome it can produce would change the verdict, the hold or the fix.
3. Belief: no double counting; `unmodelled`; priors blended from design table to workspace to domain, so one local case cannot erase shared experience.
4. Rule set v2 as a proposal of kind `rule_set`, scored case by case and activated by an admin. Rollback uses the same path.
5. Labels: an overturned verdict is never truth. Dismissals are `undetermined`. A helpful fix confirms the fix, not the cause. Rebuild memory on upgrade.
6. `watch`: compare failures (not the 0.72 default score) with unfixed regions, excluding the complaints that opened the case. Return helped, harmed or inconclusive. Reopen the case **before** confirming the fix. Guard each fix separately.
7. `prove`: use raw votes, extra runs only when unclear, and an `inconclusive` result.
8. Evaluation: exact intervals; the gate uses the upper bound and says "needs N more labels" instead of passing. Add an **evidence replay** that reruns the free agents on stored turns.
9. Auditor: random second looks with a recorded probability. Count escapes from `skipped_review` only. Threshold proposals may lower as well as raise.
10. Ledger: "the subject area fell" and "this table fell relative to its area" as separate outputs, with false-alarm control.
11. Precedents by metric. Delete the unused `rules/statistical.py`.

**Relies on:** claims in 2.2, `store.claim`. **Exposes:** `engine.active_rules`, `effect.fix_effect`, `stats.*`, `precedents.record_ruling`. **Must not touch:** `core/approvals.py`, `core/pipeline.py`, evidence agents.

**Proof**
- Every meaningful board against a **second, separately written** policy table, with exact confidence and shuffled order.
- Adding a derived finding leaves belief unchanged.
- Belief holds ≥ 80% of the cases the rules get wrong, and < 10% of clean ones, on held-out families.
- 10,000-world simulations for watch, proof, split and ledger (criterion 10).
- Random label sequences (criterion 11).
- One local case moves a prior by < 5 points.
- A planted agent regression turns the evidence replay red.

---

## D. Platform adapter and reliable flow

**Goal.** An outage delays work. It never changes an answer, loses a case or blames an agent.

**Owns:** `core/store.py`, `core/queue.py`, `core/pipeline.py`, `board/cases.py`, `core/intents.py`, `core/reconcile.py`, `core/breaker.py`, `core/obs.py`, `core/backup.py`, `migrations/`, `core/databricks_platform.py`, `core/llm.py`, `core/recalls.py`, `core/benchmark.py`, `agents/sentinel/`, `core/health.py`, `core/incidents.py`, `intake/pipeline.py`, `intake/extract.py`, `jobs/run.py`, `databricks.yml`, `app.yaml`, `docs/runbook.md`, `docs/scale.md`, `docs/genie-code-task.md`, `tests/reliability/`.

**Build**
1. `StoreUnavailable` everywhere a connection is lost. The queue waits and retries. No strikes.
2. Breakers per dependency: outages do not use up attempts; one test case probes recovery; one alert per outage.
3. Intents for every multi-write step. An hourly reconciler with declared invariants and safe repairs, all reported.
4. `cases.reopened_at` written in the same update as the state. `current_fixes` reads it, not the log.
5. Adapter: `history`, `asset_health` as of the turn, `lineage`, `visibility`, `certified_route`, `definitions`, `recompute` (closed-form read-only query with row, time and cost caps), `value_as_of`. Run-now with an idempotency token, cancel at the deadline. The checker prompt also returns period, unit, segment and source. **`certified_route` ships behind a flag that is off** until integration confirms bar criterion 3.
6. Every checker or model outage re-raises. Optional context posts `could_not_check`.
7. Sentinel: a durable `sentinel_check` queue, no silent cut at ten, and the stored figure re-verified first so a normal refresh opens no case.
8. Workers in their own job, a time budget per run, and priority that rises with waiting.
9. Logs: one structured line per failure with an `error_ref`, stack frames as file and line, exception text withheld.
10. Backup, restore into recovery mode (outbound held, uncertain sends to `check_at_target`), numbered migrations.
11. `_verdict` and `_act` use `contributing` and pass every cause to the Steward.

**Must not touch:** approvals, rules, agents other than Sentinel, the app. Offers `intents` to E.

**Proof**
- The full write-failure sweep, kept as a permanent test, single and double faults.
- Random store faults at 0.2%, 1% and 5% over many seeds.
- A local fake HTTP server with scripted 429, 503, hang, cut stream, bad JSON and late delivery: the verdict is either the clean one or postponed.
- One adapter contract suite run on both the simulator and `DatabricksPlatform` with invented replies. It fails if any field an agent reads is never set.
- Restore property test; 7-day flood at 1x, 2x, 5x and 20x.
- Blocked, then unblocked Sentinel runs all 19 owed checks once.

---

## E. Control and accountability

**Goal.** An auditor can prove who approved exactly what, and no single person controls everything.

**Owns:** `core/approvals.py`, `core/review.py`, `core/duties.py`, `core/seal.py`, `core/erasure.py`, `core/log.py`, `core/privacy.py`, `core/gate.py`, `core/controls.py`, `core/config.py`, `app/backend/main.py`, `app/backend/auth.py`, `app/backend/enterprise.py`, `docs/security.md`, `tests/control/`.

**Build**
1. `decide`, `review` and proposal decisions through `store.claim`. The loser is told who decided.
2. The approver's client sends the digest it saw. It is refused if the draft changed, and checked again just before sending.
3. Delivery timeouts go to `check_at_target`, not to an automatic resend.
4. Duties: no judging your own complaint; no approving a fix after overturning its verdict; a second look by a different person on a sampled case. Turning on outbound or auto mode, unlocking, lowering thresholds, clearing the gate and releasing the stop switch need a second admin. **Turning anything off is immediate, and any staff role may press stop.** One-person mode is possible but logged and shown as an incident.
5. Strict yes/no values everywhere. The text `"false"` can never enable anything.
6. `second_look` with a corrected verdict: reopens the case and retires its precedent.
7. Seals: batch hash chain signed with a key the app cannot read, a `verify_audit` job function, refusals logged in summary, old and new setting digests.
8. Staff text redacted and kept in `staff_notes`, with only its id in the log. Erasure by person hash, with legal hold.
9. One privacy gate for the floor of five; one log reader for all screens.
10. HTTP: verified identity from the token, same-origin check, security headers, body, rate and page limits, and a volume alarm on raw reads.
11. `sent_back` with a closed reason list. "Claim is true now" becomes a precondition for sending any reply.

**Relies on:** `truth.check` from F, `intents` from D. **Must not touch:** `views.py`, frontend, `pipeline.py`, agents. D registers the `seal` and `verify_audit` job names against E's functions.

**Proof**
- Exhaustive interleavings of two deciders and a worker.
- Authorisation matrix generated from the live route list against a hand-written policy table. A new unguarded route fails it. Planted holes must all be caught.
- About 40 wrong values for every switch and check.
- Random log tampering through raw SQL.
- Canary scan of all tables, exports and simulated sends, before and after erasure.
- Privacy attack suite on random small organisations.

---

## F. What people read and do

**Goal.** Every sentence is true, and daily work is quick for approvers, reviewers, governance and the person who complained.

**Owns:** `agents/steward/`, `core/truth.py`, `core/dossier.py`, `core/living.py`, `app/backend/views.py`, `app/backend/product.py`, `app/backend/agents_view.py`, `app/frontend/` (all), `dashboards/`, `docs/agents.md`, `tests/product/`.

It can be split into Python and TypeScript with no shared files.

**Build**
1. `truth.py`: a closed table of claims ("fixed", "checked", "owner told", "corrected figure is X"), each tied to facts in the store.
2. Steward: reply wording chosen from facts; one draft per cause; a typed `patch` beside the text; `fix_conflict` and `blast_radius`. **No verified figure in a reply unless visibility is `full`.**
3. My feedback: a plain status for each outcome, no blank figures, no links that end in a refusal, and "still wrong" with typed fields.
4. Approval desk: a paged list and one open item; order computed in the store; the full draft, proof range and unmet claims beside the decision; due times, assignment and delegation; the address `/desk/:fix_id`. Bulk decisions only for identical type, verdict, asset and proof status, **one approval row per fix**, never for recalls.
5. Case page: "what happens next"; every cause; the SQL comparison with `not read` marked; the split of the gap; the shortest change that would alter the verdict, computed by replaying the rules.
6. Governance: one item per metric with definitions side by side. State the real scope of a ruling.
7. Overview: correct labels, windows and order.
8. Accessibility: native dialog, labels, focus, keyboard path, page titles, text kept when a dialog closes.

**Relies on:** `/api/meta`, `definition_match`, `gap_part`, `store.claim`. **Must not touch:** `main.py`, `approvals.py`, evidence agents.

**Proof**
- Every verdict × cause × fix state × proof × membership combination, with predicates written separately from the drafting code. Same check over the whole played history.
- 10,000 generated desk queues: nothing unreachable, counts equal the store.
- Every displayed figure recomputed independently over random stores.
- A test that every claim, state, cause and fix type has a display sentence.
- Browser tests for each route × role × theme × width, with an accessibility checker and keyboard-only approval. These need new dev-only packages, so confirm they can be installed. If not, record criterion 20's accessibility line as **not met**.

---

## G. Scenario foundry and honest measurement

**Goal.** Evidence that would convince a sceptic: truth fixed at the moment a fault is planted, never obtained by asking the system.

**Owns:** `fixtures/` (all), `tests/scenarios/`, `tests/mutants.yaml`, `jobs/mutate.py`, `jobs/loadtest.py`, `conftest.py`, `.github/workflows/`, `requirements-dev.txt`.

**Build**
1. An executable world: small SQLite tables with keys, many-to-one joins, nulls, currencies, a fiscal calendar, row filters and upstream tables. An invented Genie builds SQL from a query plan, and a fault mutates that plan. Truth is the certified query's executed result.
2. `spec.py` (frozen scenario), `render.py`, `platform.py` (all calls in 2.9, never by parsing the question), `oracle.py` (allowed verdicts, the full cause set, must-review, must-not-claim).
3. Independent layers: answer wording, SQL style, source, definition, checker, ontology, access, conversation, rater, rerun noise, platform failure at the k-th call.
4. The simulator **applies the typed patch**: a right patch fixes, an empty one does nothing, a harmful or over-broad one breaks neighbours.
5. Signature counting and the growth curve. A scenario is kept only if its input signature is new. Company names and amounts never count.
6. Random operation sequences with a separate small model of the case, checked after every step.
7. About 60 curated code mutants, seeded with the reviews' 12.
8. A failure shrinker and a permanent regression library.
9. Hidden families and seeds, held by the integrator and kept out of the repository until release.
10. Relabel the shipped "paid claims for ppo" cases with both causes. Update the played history to use different people for each duty.
11. Load test: `passed` also requires zero escapes.

**Must not touch** product code. **Import guard:** `spec.py` and `oracle.py` may not import `rules`, `agents`, `core.reasoning`, `core.util`, `core.sqlshape` or `fixtures.world`.

**Proof**
- Flipping one fault changes the oracle's answer as stated.
- Renaming companies adds zero to the signature count.
- Run against **today's** code, the foundry reproduces the reviews' failures. A harness that cannot find known defects is not accepted.
- The same 200 seeds give the same verdicts with one and four processes.

---

# PART 4. OWNERSHIP CHECK, INTEGRATION AND REFUSALS

## 4.1 Files most likely to collide

| File | Only owner | How others get what they need |
|---|---|---|
| `core/pipeline.py` | D | C: verdict fields. E: `core/review.py`. |
| `core/approvals.py` | E | D: `intents`. C: `effect` result. F: `truth.check`. |
| `core/fixes.py` | C | F: `patch`. D: `breaker`. |
| `agents/friday/agent.py` | C | B: roster already registered in Step 0. |
| `core/databricks_platform.py` | D | B, C: signatures in 2.9. |
| `core/util.py` | A | Others use `answer.read`; `extract_number` stays. |
| `app/backend/main.py` | E | F: `product.py`. |
| `fixtures/*`, `conftest.py` | G | Others use small local fakes. |
| `board/*`, `config/*`, `core/platform.py`, `requirements.txt` | Frozen after Step 0 | Contract request. Exception: `board/cases.py` belongs to D. |
| `intake/cluster.py`, `agents/hunter/prompt.md` | Unchanged | Not in scope. |

## 4.2 Integration order and stop conditions

1. **A**, then turn on the new reader. *Stop if* any false difference appears at `exact`.
2. **D** and **E**. *Stop if* the failure sweep or interleaving tests fail.
3. **B**, then **C**. *Stop if* criterion 1 or 2 fails. Tune on visible families only.
4. **F**. *Stop if* any sentence is false.
5. Switch on the simulated certified route end to end. Submit rule set v2 as a proposal and score it under both rule sets.
6. Run each ablation. Delete agents that do not earn their place.
7. Run the hidden families **once**. If they fail, fix the cause, move those families to the visible set, and draw new hidden ones.
8. Fresh reviewers who built none of it attack the result. Repeat from the failing criterion.

"Mature enough" means all 20 criteria pass in the same commit, the hidden families pass on their first run, and a fresh review finds no blocker. That still approves only what the current sign-off allows: a supervised pilot on synthetic or de-identified data. Production needs section 1.2.

## 4.3 Decisions for the owner

| Question | Recommended default |
|---|---|
| Approve five new sub-causes and rule set v2? | Yes, after both scorecards are shown. Until then those cases go to a person. |
| When a table has a row filter and the figure differs, what verdict? | `unresolved` with review. Not "you were mistaken", which would be unfair to the person. |
| Two-person rule on by default? | Yes. It needs at least two admins. |
| Is a higher review rate acceptable? | Yes, up to the 10% limit in criterion 2. |
| In-app notification bell? | Not built. It is close to the deferred routing decision. |
| Approve the SQL parser dependency? | Yes, if the Step 0 spike passes. |

## 4.4 Refused or postponed, with reasons

| Idea | Decision |
|---|---|
| Statistician, Reliability and Warden *agents* | Refused as agents. The useful parts are code: `stats.py`, the reconciler and breakers, and fixed alert rules. Calling them agents would pad the roster. |
| Historian (plausibility against past periods) | Postponed. It needs many paid checks per case and real seasonal history to set thresholds. Reconsider after the first real data. |
| Cause graph across cases | Postponed. Lineage already names the shared origin. Merging cases risks hiding separate faults. |
| Randomised agent order, so a better plan can be learned | Refused for now. It spends money on live cases for little benefit at current volume. |
| Automatic review threshold set by the system | Refused as automatic. It ships as a proposal only (C9). |
| Lakebase as the live store | Postponed until U25 is measured. `store.claim` keeps the option open. |
| OpenTelemetry export, fault-drill screen, shadow company per customer, weekly brief | Postponed. Useful, but none closes a criterion above. |
| Reading a person's effective permissions | Not possible with the hash only, and not worth weakening privacy for. |
| Raising the seed count to reach a headline number | Refused. Only distinct signatures are reported. |

## 4.5 New open points for `docs/untested.md` (added there; its list is the current one)

- **U41** lineage tables and rights
- **U42** row filter and mask metadata
- **U43** table time travel for the verifier identity
- **U44** metric view definition format
- **U45** checker returning period, unit and segment
- **U46** run-now idempotency token
- **U47** seal key in a scope the app cannot read
- **U48** clone-based backup and restore
- **U49** token-based identity check in the app
- **U50** parser coverage on real SQL

U51 (compare and set) and U52 (append-only on an existing table) come from Step 0 and are already in the file.

**Correct U24 and U5** to say "not built" until D's adapter code is merged. **Correct U22**, whose claim "never guessed" is false today.