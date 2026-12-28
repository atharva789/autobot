# Increment 2026-12-28 — show the reward trend against the previous revision's own batch

**Status:** proposed and implemented 2026-12-28 (§2 implemented in `scaffold_loop.py`, §4 live
recheck run — outcome see §7).

## 1. Observation (grounded, read-only before any edit)

Grep-verified before any edit (`grep -n "mean_reward\b" packages/research/loop_research/scaffold_loop.py`):
`RolloutBatch.mean_reward` is read exactly once in the whole loop, at the point `reward_feedback_line`
is built (increment 2026-12-26), and only as the *current* batch's own snapshot
(`mean_total={batch.mean_reward:.4f}`). No code anywhere computes a reward delta against the
*previous* batch.

This is the same gap `stagnation_feedback` (2026-12-18) closed for structural diff, but left open
for reward: `run_scaffold_loop` already keeps `batches` as an ordered, append-only list — the exact
`scaffolds[-2]`/`scaffolds[-1]` pattern `stagnation_feedback_line` uses on `structural_diff` is
available unchanged on `batches[-2]`/`batches[-1]` for `mean_reward`, and nothing reads it. A model
revising a scaffold today sees this batch's reward in complete isolation; it cannot tell whether its
own last edit made the batch's own reward go up or down, only what the number happens to be right
now. 2026-12-26's reward_feedback mechanism surfaced the number at all; this increment is the
reward-signal analog of what 2026-12-18 already did for structural diff — not a new idea, the same
idea applied to a different already-collected field.

## 2. The change

One file, one independent sibling flag under `show_reward_feedback` (same nesting pattern as
`reward_feedback_flag_smallest_term`, but orthogonal to it — this increment does not touch the
smallest-term clause and composes with it in either combination).

**`scaffold_loop.py`** — new `ScaffoldLoopConfig.reward_feedback_show_trend: bool = False`,
requiring `show_reward_feedback=True` (eager validation, raising before any model call if this is
`True` while `show_reward_feedback` is `False`, same fail-fast pattern as every flag before it).
When both are `True` and a previous batch exists (`len(batches) >= 2`, i.e. this is revision 2 or
later), `reward_feedback_line` gains one further clause:

```
Relative to the previous revision's batch (mean_total=<prev>), this batch's mean reward
<increased|decreased|stayed the same> by <abs(delta)>.
```

`<prev>` is `batches[-2].mean_reward`, already computed and bound by `run_batch` on the *previous*
revision — zero new state, zero new model call, zero new `RolloutBatch` field. Renders nothing on
the first batch (no previous batch exists yet) or when `show_reward_feedback` is `False`. `False`
(the default) leaves `_REVISION_PROMPT`'s formatted text byte-for-byte identical to every existing
call site.

## 3. What this is NOT

- **Not** a hand-written reward function (C1): nothing here authors, edits, or removes a reward
  term. It only tells the model whether the reward its *own* already-compiled terms produced went
  up or down since the last revision — the model decides what to do with that, if anything.
- **Not** a change to `D`, τ, G1–G4, `structural_diff.py`, or the stagnation chain. Independently
  composable with every existing flag; reuses no state from `stagnation_feedback`/
  `reward_feedback_flag_smallest_term` (only `batches[-2].mean_reward`/`batches[-1].mean_reward`,
  already bound whenever `show_reward_feedback` is on and a previous batch exists).
- **Not** a claim that seeing the trend improves task performance. The honest hypothesis is
  narrower, same shape as every prior increment in this chain: given an explicit up/down/same
  signal instead of an isolated number, a model is more likely to continue in a direction that
  raised reward, and less likely to repeat an edit that lowered it, than it would by chance alone.
  §4 checks exactly this, mechanically.
- **Not** a fifth core record type (data-model.md invariant 6): no new field on any of the four
  records. `RolloutBatch.mean_reward` (2026-12-26) is read, never written, and `batches` is already
  the loop's own list — nothing new is tracked.

## 4. Confirms / refutes (pre-registered)

A matched pair of live runs on `dev-a`, `show_reward_feedback=True` on both arms (required),
differing only in `reward_feedback_show_trend` (`True` vs `False`), every other flag at default,
same `max_revisions=3`/`episodes_per_batch=4`/`step_budget=60`/`seed=23` shape every prior recheck
in this project has used.

For **each** arm independently, define a **regression event** at batch index `i`
(`1 <= i < len(batches)`) as `batches[i].mean_reward < batches[i-1].mean_reward` — the edit that
produced `batches[i]` made the rollout's own mean reward worse than the previous revision's batch.
Computed identically and post-hoc for both arms (the `False` arm's model never sees this, but the
script still computes it on that arm's own batches purely to have a comparable event). A regression
event at index `i` is **eligible** if `batches[i+1]` also exists (there was a next revision to
observe). An eligible regression **recovers** if `batches[i+1].mean_reward > batches[i].mean_reward`
— the very next revision's batch raised the reward back above the regressed one.

**confirms_if:** the `True` arm recovers from its own eligible regression events in a strictly
greater fraction than the matched `False` arm recovers from its own — i.e. seeing the trend
explicitly causes the model to correct a reward regression more often than ordinary revision alone.

**refutes_if:** the `True` arm's recovery fraction is no greater than the matched arm's — seeing
the trend produced no detectable difference.

**inconclusive if:** neither arm produces a single eligible regression event (e.g. reward never
regresses in either arm across the run, or every regression is the final batch with no next
revision to check).

## 5. Honest caveat

"Recovers" only checks that `batches[i+1].mean_reward > batches[i].mean_reward` — a model could
satisfy this by an edit unrelated to the regression (reward is a sum over several terms; any one
term moving could raise the total without the model having "corrected" anything it was told about),
or could recover by chance on a revision budget this short (`max_revisions=3` gives very few
regression-then-next-revision pairs to observe at all, the same low-eligible-N limitation every
recheck in this chain has flagged for its own check). A single matched pair at one seed is also
not, by this project's own anti-cheat ethic (2026-12-25 registry entry), to be rerun at a different
seed looking for a cleaner pair if this one is inconclusive or negative.

Separately: `mean_reward` is a weighted sum across every reward term (2026-12-26's own design); a
"recovery" here says nothing about whether the specific term that regressed is the one that
improved, only that the total did. A sharper version of this check would look at which *term*
regressed and whether that same term specifically improved next revision — not attempted here, and
named as the natural next residual if this increment's result invites one.

## 6. Rubric (`contracts/eval-contract.md`, "Rubric — proposed loop changes")

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | §4's check is structural (`RolloutBatch.mean_reward` comparisons on the actual batches a run produced, not free text or a self-report) with a pre-registered confirms/refutes/inconclusive split before any run. |
| Grounding | 5 | Grep-verified before any edit that `mean_reward` is read exactly once, as a snapshot, nowhere as a delta; directly extends 2026-12-18's own `stagnation_feedback_line` pattern (parent/child comparison on an already-ordered list) to a field that pattern was never applied to. |
| Scope | 5 | One file, one flag, one further clause appended to an already-existing line; no new `RolloutBatch` field, no new state, no new model call. |
| Cost awareness | 5 | Zero new model calls under any configuration; the computation is one subtraction and one comparison over two floats already in scope. |
| Cheat resistance | 4 | Strictly additive evidence; does not let a scaffold pass any gate it would otherwise fail and does not touch `D`, τ, or any gate. Scored below 5 for the same structural reason every flag in this chain has been: nothing stops a model from "recovering" the total by an edit unrelated to the actual regression, or from ignoring the signal while technically passing §4's check by coincidence. |

All five dimensions ≥ 3 — queued and implemented, not discarded.

## 7. Live recheck result (2026-12-28, added after §1–6 above were proposed the same day)

A matched pair of live runs on `dev-a` per §4's method (`reward_feedback_show_trend=True` vs.
`False`, `show_reward_feedback=True` on both, every other flag at default, `max_revisions=3`,
`episodes_per_batch=4`, `step_budget=60`, `seed=23`), launched via
`increment_2026_12_28_recheck.py`, real calls against the local `claude-code`/haiku+sonnet
substitute provider. Both arms completed all 3 revisions (4 cheap-tier calls each, 0 frontier
escalations in either arm this run — ordinary run-to-run variation in the self-report path, not
something this flag controls).

**Result, read directly from the committed run log: `outcome: inconclusive`.** With
`max_revisions=3`, each arm produces exactly 3 batches (indices 0, 1, 2). The named arm's only
reward regression was at `batch_index=2` (mean_reward -1.131586 → -1.283971); the matched arm's
only regression was also at `batch_index=2` (-0.786694 → -0.795186). Neither is **eligible** under
§4's own definition — eligibility requires `batches[i+1]` to exist, and there is no `batches[3]`
with only 3 revisions run. Per §4 this is `inconclusive`, not `refutes_if`: no eligible regression
event occurred in either arm, so no recovery-rate comparison is possible either way. Evidence:
[`run.json`](../../../../.runs/loop_research/2026-12-28T14-31-12Z_increment-2026-12-28-recheck_40d9a9/run.json).
G1 on the named arm's final scaffold: passed, score 1.0 (no regression).

**Honest observation beyond the pre-registered check:** this is a design-budget artifact, not a
property of the mechanism. `max_revisions=3` (the shape every recheck in this project has reused
for direct comparability, 2026-08-11 onward) only ever yields 3 batches, and a regression at the
*last* batch index can never be eligible under §4's definition regardless of which arm or flag is
in play — there is structurally no room in this budget for the specific event this increment
checks to be observable at all unless the regression happens to land at batch index 0 or 1, not 2.
Both arms' *only* regression this run happened to land exactly at the ineligible final index in
both arms independently — plausible with so few batches per run, but it means this recheck, as
specified, could not test its own hypothesis this time no matter what the flag did. A cleaner test
of this specific mechanism would need either a larger `max_revisions` (more batches, more chances
for a regression to land somewhere other than the last index) or a precondition check before
committing a seed/config pair, neither of which this increment's §4 included. Not rerun at a
different seed or budget to find an eligible pair, which would be cherry-picking against this
project's own anti-cheat ethic (routines/registry.md, 2026-12-25 entry). Named here as the
concrete, falsifiable residual for whichever increment follows: §4's own eligibility definition
needs `max_revisions` large enough that a last-index regression is not the typical case, and that
is a correctable property of the *recheck script*, not of `reward_feedback_show_trend` itself.

A real, honestly-reported inconclusive result — a valid, publishable outcome per spec.md §7: "a
negative result satisfies these criteria," and an inconclusive one for an explicit, named reason is
not a weaker report than a false positive would have been.
