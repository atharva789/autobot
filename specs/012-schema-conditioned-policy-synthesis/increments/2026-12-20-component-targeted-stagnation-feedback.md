# Increment 2026-12-20 — component-targeted stagnation feedback

**Status:** proposed, not implemented (research day; propose/execute split 2026-11-09/2026-12-02/
2026-12-04/2026-12-06/2026-12-08/2026-12-10/2026-12-12/2026-12-14/2026-12-16/2026-12-18 used).
**Targets:** loop structure — "what feedback it sees" (routine prompt §"Decide what today is";
loop-contract.md C3). Closes the cheat-resistance gap
[2026-12-18's increment](2026-12-18-stagnation-self-diff-feedback.md) flagged on **itself**
(its own §6, scored 3/5): asking a model for "a structurally larger change" when its own diff
falls below τ names only the aggregate `D`, not which of the four weighted components actually
moved — leaving room for an edit that clears the notice by inflating `term_names` (0.40 weight) or
`normalized_weight_distance` (0.15 weight) without touching `symbol_set` (0.25) or
`termination_causes` (0.20), the two components that actually reflect new schema-grounded content.

## 1. Observation (grounded, read-only, no model calls)

`stagnation_feedback` (2026-12-18) is implemented and executed. Reading `scaffold_loop.py` fresh
today against this branch's current `HEAD` (line numbers re-verified, not copied from the
2026-12-18 increment, which cited different ones before this branch moved on again):

- `ScaffoldLoopConfig.stagnation_feedback: bool = False` — line 290.
- The eager validation `(config.stagnation_escalation or config.stagnation_feedback) and
  config.stagnation_tau is None` — line 640.
- The feedback-line construction — lines 713–729: `own_diff = structural_diff(scaffolds[-2],
  scaffolds[-1])`, then a single sentence naming the aggregate `D` and, when `own_diff < tau`,
  the instruction *"Make a larger change this revision: a different reward term, a different
  termination cause, a removed or added curriculum stage — not a weight or wording tweak."*
- The module imports `structural_diff` (line 51) but **not** `term_names`, `symbol_set`,
  `termination_causes`, or `normalized_weight_distance` — all four already public and in
  `structural_diff.py`'s own `__all__` (verified today: `structural_diff.py:93–100`).

2026-12-19's recheck (`confirms_if`, `.runs/loop_research/2026-12-19T14-20-04Z_increment-2026-12-18-recheck_9b5f15/run.json`)
measured, after the fact, in a one-off hand-written recheck script
(`increment_2026_12_18_recheck.py`) — not inside the loop itself — that the one stagnant
position's resulting increase happened to be led by `symbol_set` (0.35) over `term_names` (0.25),
with `termination_causes`/`weight_distance` both flat at `0.0`. That is a favorable single
observation (`n=1`), and 2026-12-18's own §6 named this exact risk before the result was in:
nothing in the feedback line *steers* the model toward the components that matter; it asks for
"bigger" and, this once, got lucky about where bigger landed. The loop itself has never computed
or shown this breakdown — only a post-hoc recheck script has, and only after the run already
happened.

What has never been tried: computing the same four-component breakdown *during* the loop, at the
same point `own_diff` is already computed, and naming the specific component(s) that did not move
at all — not just the aggregate — when a stagnant edit is diagnosed.

## 2. The change

One new, **opt-in** field that extends `stagnation_feedback` rather than acting as an independent
third mechanism (unlike `stagnation_feedback`'s own relationship to `stagnation_escalation`, which
are independent of each other):

```python
stagnation_component_feedback: bool = False   # False preserves exact current behavior
```

Eager validation (line 640) widens once more: raise if `stagnation_component_feedback` is `True`
while `stagnation_feedback` is `False` — this flag has nothing to attach to otherwise, and the
project's own convention (the existing `tau`-required check) is to fail fast on a nonsensical flag
combination rather than let it render as a silent no-op.

Inside the existing "below τ" branch of the `stagnation_feedback_line` construction (the
`if own_diff < config.stagnation_tau` arm, line 724), when `config.stagnation_component_feedback`
is also `True`, compute the four named components directly from the same `scaffolds[-2]`/
`scaffolds[-1]` pair `own_diff` already came from — zero new state:

```python
from packages.research.loop_research.structural_diff import (
    jaccard_distance, normalized_weight_distance, structural_diff,
    symbol_set, term_names, termination_causes,
)

components = {
    "term_names": jaccard_distance(term_names(scaffolds[-2]), term_names(scaffolds[-1])),
    "symbol_set": jaccard_distance(symbol_set(scaffolds[-2]), symbol_set(scaffolds[-1])),
    "termination_causes": jaccard_distance(
        termination_causes(scaffolds[-2]), termination_causes(scaffolds[-1])
    ),
    "weight_distance": normalized_weight_distance(scaffolds[-2], scaffolds[-1]),
}
flat = [name for name, value in components.items() if value == 0.0]
component_feedback_line = (
    f" Component breakdown of that D: {json.dumps({k: round(v, 4) for k, v in components.items()})}. "
    + (
        f"{' and '.join(flat)} did not move at all -- a weight nudge or a renamed term is not "
        "enough; change which schema entities or termination causes this scaffold references."
        if flat
        else "Every component moved at least slightly, but not enough in aggregate to clear tau."
    )
    if config.stagnation_component_feedback and own_diff < config.stagnation_tau
    else ""
)
```

Only rendered in the below-τ branch: the above-τ branch already says the edit worked, so a
component breakdown has nothing actionable to add there. `_REVISION_PROMPT`'s evidence bullet
(line 388) gains one more placeholder directly after the existing one:
`{success_rate}{uncovered_entities_line}{stagnation_feedback_line}{component_feedback_line}`, and
the `.format(...)` call (around line 743) gains the matching keyword. At the default (`False`),
`component_feedback_line` is always `""` — every existing call site's formatted prompt stays
byte-for-byte identical, verified the same way every prior increment in this chain has verified it
(diffing the formatted string, not eyeballing the template).

## 3. What this is NOT

- Not a change to `D`, τ, G1–G4, or `structural_diff.py`'s formula or weights. The four component
  functions are read-only, called on the already-materialized `scaffolds[-2]`/`scaffolds[-1]` pair,
  never recomputed with different logic.
- Not an independent third mechanism: requiring `stagnation_feedback=True` whenever this flag is
  set is part of the scope, not an oversight — this is an extension of one existing mechanism, not
  a parallel one (contrast `stagnation_feedback`'s own independence from `stagnation_escalation`).
- Not a hand-written reward function or a task-text branch (C1): purely a function of the scaffold
  objects and `structural_diff.py`'s own existing, already-contracted component functions.
- Not a claim that naming the flat component fixes cheat resistance outright — see §6's honest
  score on this dimension for the residual risk this increment does not close.

## 4. Confirms / refutes (pre-registered, for whoever executes this)

Mirrors 2026-12-18's own method, extended by one more measurement. A matched pair of live runs on
`dev-a`, `stagnation_feedback=True` on **both** arms (this increment's mechanism has nothing to
show otherwise), differing only in `stagnation_component_feedback`; same `max_revisions >= 3`,
`episodes_per_batch`, `step_budget`, and seed shape as 2026-12-18's own recheck for comparability;
τ read from the same committed calibration run,
`.runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json` (τ=0.0278) — never a second
hand-typed literal.

**Confirms if:** at a revision index flagged stagnant in the component-feedback arm's own
trajectory, its next-revision component breakdown shows `symbol_set` and/or `termination_causes`
moving by at least as much, in absolute jaccard-distance terms, as the matched
(`stagnation_component_feedback=False`) arm at the same index in its own trajectory — **and** the
ratio of `(symbol_set + termination_causes)` movement to `(term_names + weight_distance)` movement
is higher in the component-feedback arm than in the matched arm. This is a question about *which*
components move, not whether the aggregate `D` clears τ — that question belongs to 2026-12-18's
increment, already answered once, not to this one.

**Refutes if:** the component breakdown line does not change the distribution of which components
move, relative to the matched arm — i.e., naming the flat component(s) explicitly produces no
different mix of change than 2026-12-18's generic "make it bigger" instruction alone. That would
mean the model is already moving whatever components it is going to move regardless of which ones
are named, and the real bottleneck is elsewhere — most likely that the revision prompt never
explains *how* to change a termination cause or a symbol set (e.g. permission to remove/replace a
term outright) rather than *that* it should.

## 5. Honest caveat

This increment only has anything to say inside the "below τ" branch `stagnation_feedback` already
gates — a recheck needs at least one stagnant position to occur at all (not guaranteed by seed or
config alone, as 2026-12-18's own §5 already noted about its parent mechanism). It is also, by
construction, a bet that 2026-12-18's single `n=1` favorable observation was not itself luck:
if the matched arm (component feedback off) *also* happens to move `symbol_set`/
`termination_causes` by a comparable amount at its own stagnant position, this would show the
component breakdown adds nothing beyond what the aggregate notice already achieved — a real,
useful negative result, not a failure of this increment to be worth trying.

A further residual risk this increment does **not** close, named rather than hidden: a model could
satisfy "change which entities you reference" by swapping one schema-grounded symbol for a
different, equally-superficial one (e.g. switching a termination's body reference from one site to
an adjacent one without any change to the task-relevant behavior). `symbol_set` moving is necessary
for this mechanism's confirmation but is not, by itself, proof that the new reference is
*task-meaningful* — G1 constrains it to be schema-real, nothing here constrains it to be
task-useful. This is exactly why the cheat-resistance score below is not a 5.

## 6. Rubric (`contracts/eval-contract.md`, "Rubric — proposed loop changes")

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | §4 names the exact observation (per-component movement ratio, feedback arm vs. matched arm, at a stagnant-flagged index) and distinguishes it from 2026-12-18's already-settled aggregate-`D` question. |
| Grounding | 5 | Built directly on 2026-12-18's own §6 cheat-resistance caveat and 2026-12-19's executed recheck; cites current line numbers re-verified today (`scaffold_loop.py:51,290,388,640,713–729,743`), not copied from an older increment. |
| Scope | 5 | One new optional boolean, gated to require its parent flag, one new conditional sentence computed from four already-existing, already-contracted functions. Touches no gate/τ/contract file; `structural_diff.py` is read-only. |
| Cost awareness | 5 | Zero new model calls under any configuration — pure arithmetic on scaffolds already materialized by the existing revision loop, exactly as `stagnation_feedback`/`show_uncovered_entities` fatten an existing call's prompt rather than adding one (C6). |
| Cheat resistance | **4** | Explicitly a cheat-resistance-*improving* change to its parent mechanism, not a neutral or weakening one — but scored honestly below 5 for the residual risk named in §5: a model could move `symbol_set` by swapping one real-but-irrelevant symbol for another, which this mechanism cannot distinguish from a task-meaningful change. G1 only requires the new symbol to be schema-real, not task-useful, so this increment narrows the cheat surface `stagnation_feedback` left open without closing it outright. |

All five dimensions ≥ 3 (four at 5, one honestly at 4) — queued, not discarded.

## 7. Execution

Not yet executed. Per this chain's established convention, implementation (the code change in §2)
and the live matched-arm recheck (§4) happen together on a future firing, not today.
