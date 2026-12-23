# Increment 2026-12-22 — uncovered-entity-targeted nudge on a flat `symbol_set`

**Status:** implemented 2026-12-23 (`ScaffoldLoopConfig.stagnation_uncovered_nudge`,
`packages/research/loop_research/scaffold_loop.py`, 7 new tests in `tests/test_loop_research_
step7.py`, 153/153 `loop_research` tests passing) and live-rechecked the same day via
`packages.research.loop_research.increment_2026_12_22_recheck` — **outcome: inconclusive** (see
[`run.json`](../../../.runs/loop_research/2026-12-23T14-32-20Z_increment-2026-12-22-recheck_d05024/run.json)).
Propose/execute split 2026-11-09/2026-12-02/2026-12-04/2026-12-06/2026-12-08/2026-12-10/
2026-12-12/2026-12-14/2026-12-16/2026-12-18/2026-12-20 used; this is the "execute" side of that
pair for this increment.

## 7. Live recheck result (2026-12-23, added after §1-6 above were proposed 2026-12-22)

Matched pair of live runs on `dev-a` per §4's method exactly (`stagnation_feedback=True`,
`stagnation_component_feedback=True`, `show_uncovered_entities=True` on both arms, differing only
in `stagnation_uncovered_nudge`; `max_revisions=3`, `episodes_per_batch=4`, `step_budget=60`,
`seed=23`, tau=0.0278 read from the committed `2026-08-06T13-35-51Z_step5_e3a5ab` calibration run).
Both arms completed, 4 cheap-tier calls each, 0 frontier escalations, $0 spend (local substitute
provider), G1 passed 1.0 on the nudge arm's final scaffold.

Result, read directly from the committed run log: the nudge arm's own trajectory had exactly one
stagnant-and-`symbol_set`-flat position (`diffs=[0.064, 0.0263, 0.0795]`, position 1 at
`diffs[1]=0.0263 < tau`); the matched arm's own trajectory had **zero** such positions
(`diffs=[0.1315, 0.109, 0.0535]`, every diff above tau). §4's confirms_if/refutes_if both require a
position common to *both* arms' own trajectories — with the matched arm never landing in the
below-tau-and-`symbol_set`-flat band at all, there is no common position to evaluate either
pre-registered outcome against. This is **inconclusive**, not a negative result: the two arms'
trajectories diverged (different stagnation/flatness patterns) before the nudge's own precondition
could even be checked against a matched baseline, mirroring 2026-12-20's own recheck's "zero
stagnant positions" inconclusive outcome and the risk §5 above named explicitly ("three conditions
stacked... harder to hit live than 2026-12-20's own single precondition").

No gate/τ/rubric/diff-formula code touched by this recheck; `_uncovered_entities`,
`structural_diff.py`'s component functions, and `symbols.parse_symbol` were all called read-only
with their existing signatures. A future firing may need more than one seed/live run to land a
common qualifying position in both arms — not solved here, reported as a real scope limit per §5's
own honest caveat.
**Targets:** loop structure — "what feedback it sees" (routine prompt §"Decide what today is";
loop-contract.md C3). Closes, without fully resolving, the residual risk
[2026-12-20's increment](2026-12-20-component-targeted-stagnation-feedback.md) named on **itself**
(its own §5, the reason its cheat-resistance score stopped at 4/5): naming `symbol_set` as a flat
component tells the model *that* it must change which entities it references, but not *which*
entities are available to reference — leaving room for a model to satisfy the instruction by
swapping between two entities the scaffold already references, which moves `symbol_set` (jaccard
distance over the referenced-symbol set) without adding any new schema engagement at all.

## 1. Observation (grounded, read-only, no model calls)

Reading `scaffold_loop.py` fresh today against this branch's current `HEAD` (line numbers
re-verified, not copied from an older increment):

- `_uncovered_entities` (lines 166–194, added 2026-12-16) computes, purely from the schema and the
  candidate scaffold's own referenced symbols, which joint/site/actuator/sensor names exist in the
  schema but are referenced by no reward term or termination. It is called unconditionally at
  revision time (line 730, `uncovered = _uncovered_entities(current, entities)`) whether or not
  `show_uncovered_entities` is set — the value already exists in scope every revision, win or lose.
- `stagnation_component_feedback`'s flat-component branch (lines 762–789, added 2026-12-20) computes
  `flat = [name for name, value in components.items() if value == 0.0]` and, when `"symbol_set"` is
  among them, tells the model only: *"change which schema entities or termination causes this
  scaffold references"* — a direction with no concrete target.
- These two already-computed values — `uncovered` (line 730) and `flat` (line 777) — are never read
  together. The component-feedback branch has no access to `uncovered` in its current form; it is a
  local only to the revision-prompt-construction block, computed earlier in the same scope, so
  wiring them together needs no new state and no new function.

2026-12-20's own §5, verbatim: *"a model could satisfy 'change which entities you reference' by
swapping one schema-grounded symbol for a different, equally-superficial one... `symbol_set` moving
is necessary for this mechanism's confirmation but is not, by itself, proof that the new reference
is task-meaningful."* That caveat is about a model picking among entities it has no information
differentiates. Pointing the model at specifically the entities the schema defines but the scaffold
has never once referenced is the most direct structural answer available using only mechanisms
already in this codebase — it does not resolve whether the pick is *task-meaningful* (G1 only
requires schema-real, never task-useful, and that gap is explicitly not what this increment claims
to close — see §5 below), but it does rule out the narrower failure mode of relabeling an
already-referenced entity under a different symbol path to the same joint/site/actuator/sensor.

## 2. The change

One new, **opt-in** field that extends `stagnation_component_feedback` rather than acting as an
independent fourth mechanism (same relationship `stagnation_component_feedback` itself has to
`stagnation_feedback`):

```python
stagnation_uncovered_nudge: bool = False   # False preserves exact current behavior
```

Eager validation (line 640's block) widens once more: raise if `stagnation_uncovered_nudge` is
`True` while `stagnation_component_feedback` is `False` **or** `show_uncovered_entities` is `False`
— this flag has nothing to attach to without both of its parents' already-computed values
(`flat` and `uncovered` respectively), and the project's own established convention (every prior
`*_required` eager-validation check in this file) is to fail fast on a nonsensical flag combination
rather than let it silently render as a no-op.

Inside the existing `component_feedback_line` construction (lines 762–789), after `flat` is
computed and only when `component_feedback_line` is non-empty (i.e. we are already inside the
below-τ branch with `stagnation_component_feedback=True`):

```python
uncovered_nudge = ""
if (
    config.stagnation_uncovered_nudge
    and "symbol_set" in flat
    and any(uncovered.values())
):
    uncovered_nudge = (
        " These schema entities are not yet referenced by any reward term or termination: "
        f"{json.dumps(uncovered)}. Prefer referencing one of these over swapping between entities "
        "this scaffold already references -- that would move symbol_set without adding any new "
        "schema engagement."
    )
component_feedback_line = (
    " Component breakdown of that D: "
    f"{json.dumps({k: round(v, 4) for k, v in components.items()})}. "
    + (
        f"{' and '.join(flat)} did not move at all -- a weight nudge or a renamed "
        "term is not enough; change which schema entities or termination causes "
        "this scaffold references."
        if flat
        else "Every component moved at least slightly, but not enough in "
        "aggregate to clear tau."
    )
    + uncovered_nudge
)
```

`uncovered` is already computed, unconditionally, at line 730 — this reuses that value exactly, not
a second call to `_uncovered_entities`. No new state, no new model call, no new metric: the nudge
fires only when (a) the flag is on, (b) `symbol_set` is one of the flat components this run's own
`own_diff < tau` branch already identified, and (c) at least one entity kind has an uncovered name
— all three conditions computed by code that exists today for other reasons.

## 3. What this is NOT

- Not a change to `D`, τ, G1–G4, or `structural_diff.py`'s formula or weights. `_uncovered_entities`
  and the four component functions are called read-only, on already-materialized objects, never
  with different logic.
- Not an independent fourth mechanism: requiring both `stagnation_component_feedback=True` and
  `show_uncovered_entities=True` is part of the scope, not an oversight.
- Not a hand-written reward function or a task-text branch (C1): purely a function of the schema's
  entity table and the scaffold's own referenced-symbol set, both already contracted.
- Not a claim that this closes the cheat-resistance gap outright — see §5's honest caveat, carried
  forward from 2026-12-20's own.

## 4. Confirms / refutes (pre-registered, for whoever executes this)

Mirrors 2026-12-20's own method, extended by one more measurement. A matched pair of live runs on
`dev-a`, with `stagnation_feedback=True` and `stagnation_component_feedback=True` on **both** arms
(this increment's mechanism has nothing to show otherwise), differing only in
`stagnation_uncovered_nudge`; same `max_revisions >= 3`, `episodes_per_batch`, `step_budget`, and
seed shape as 2026-12-20's own recheck for comparability; τ read from the same committed calibration
run, `.runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json` (τ=0.0278) — never a second
hand-typed literal.

**Confirms if:** at a revision index where `symbol_set` is flagged flat in **both** arms' own
trajectories (a precondition, not guaranteed — see §5), the nudge-on arm's next-revision
`symbol_set` includes at least one entity name drawn from that revision's own `uncovered` set that
the matched (nudge-off) arm's corresponding revision does not reference. This is a question about
*which* entities get referenced, not whether the aggregate `D` or `symbol_set` component clears any
threshold — that question belongs to 2026-12-20's increment, already answered once (inconclusive),
not to this one.

**Refutes if:** both arms' next-revision `symbol_set` draws from the same mix of already-referenced
and newly-referenced entities regardless of the nudge — i.e. naming the specific uncovered entities
produces no different pattern of reference than the generic "change which entities you reference"
instruction alone. That would mean the model was never short of a concrete target in the first
place, and the real bottleneck (if one exists) is elsewhere — most plausibly that the model already
knows which entities are uncovered from the scaffold it is holding and the entity table in the
prompt, and the missing piece is permission or motivation to use one, not information about which
ones exist.

## 5. Honest caveat

Same precondition problem 2026-12-20's own recheck hit: this increment only has anything to say when
a revision is (a) flagged stagnant (`own_diff < tau`), (b) `symbol_set` specifically is among the
flat components, **and** (c) at least one entity kind has an uncovered name at that point — three
conditions stacked on top of 2026-12-20's own single precondition, so a live recheck is less likely
to land in the narrow band this increment can speak to, not more. 2026-12-20's own recheck found
zero stagnant positions in one live run; even a stagnant position is not guaranteed to have
`symbol_set` specifically flat (2026-12-19's single stagnant observation was led by `symbol_set`
moving, not flat) or any uncovered entity left (a scaffold with full coverage already has nothing
for this nudge to point at, and the nudge correctly renders nothing in that case). A future
executor may need more than one live run, or a schema/seed combination more likely to produce a
stagnant, `symbol_set`-flat, coverage-incomplete position, to get a non-`inconclusive` result at
all — reported here as a real scope limit, not solved by this proposal.

A further residual risk, carried forward from 2026-12-20's own §5 and **not** closed by this
increment: naming an uncovered entity does not make referencing it task-meaningful. A model could
satisfy the nudge by adding a trivial reward term or termination against an uncovered but
task-irrelevant sensor (e.g. one unrelated to the task's success criterion) purely to clear the
notice. G1 only requires the new reference to be schema-real; nothing in this mechanism, or any
mechanism on this branch so far, constrains it to be task-useful. This is exactly why the
cheat-resistance score below stays at 4, not 5 — this increment narrows which uncovered entity gets
picked (a concrete, enumerable list instead of an unconstrained "change something") without closing
the deeper gap that picking *any* schema-real entity, relevant or not, currently satisfies every
check the loop runs.

## 6. Rubric (`contracts/eval-contract.md`, "Rubric — proposed loop changes")

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | §4 names the exact observation (whether the nudge-on arm's new symbol references come from that revision's own uncovered set, vs. the matched arm) and distinguishes it from 2026-12-20's already-answered aggregate-`D`/component-movement question. |
| Grounding | 5 | Built directly on 2026-12-20's own §5 cheat-resistance caveat and reuses `_uncovered_entities` (2026-12-16) exactly as already computed at line 730 — no new function, no new call; line numbers re-verified today (`scaffold_loop.py:166–194,640,730,762–789`). |
| Scope | 5 | One new optional boolean, gated to require both parent flags, one new conditional clause built from two already-computed, already-contracted values (`uncovered`, `flat`). Touches no gate/τ/contract file; `structural_diff.py` is read-only; `_uncovered_entities` is called with its existing signature, not modified. |
| Cost awareness | 5 | Zero new model calls under any configuration — pure composition of two values the existing revision loop already materializes every revision, flag on or off. |
| Cheat resistance | **4** | Narrows, rather than closes, the exact gap 2026-12-20 named on itself: pointing at a concrete uncovered entity rules out relabeling an already-referenced one, but a model can still pick a schema-real, task-irrelevant uncovered entity to satisfy the nudge without any task-meaningful change — G1 does not and cannot (by its own contracted scope) distinguish schema-real from task-useful. Scored honestly below 5 for this named, uncorrected residual, not papered over as a full fix. |

All five dimensions ≥ 3 (four at 5, one honestly at 4) — queued, not discarded.
