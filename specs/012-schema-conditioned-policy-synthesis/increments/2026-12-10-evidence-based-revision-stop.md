# Increment 2026-12-10 — evidence-based revision stop

**Status:** proposed, not implemented (research day; propose/execute split, same convention
2026-11-09/2026-12-02/2026-12-04/2026-12-06/2026-12-08 used — a future firing executes this).
**Targets:** loop structure — "how revision decisions are made" (routine prompt §5 / v2 §"Decide
what today is").

## 1. Observation (grounded, read-only, no model calls)

`run_scaffold_loop` (`scaffold_loop.py:567`) drives revisions with:

```python
for revision in range(config.max_revisions + 1):
    if cost_usd_total >= config.usd_ceiling:
        return _aborted("aborted_cost")
    ...
    if revision == config.max_revisions:
        break
    batch = run_batch(...)
```

The only two things that can stop the loop before `config.max_revisions` are the cost ceiling and
the fixed count itself. Nothing reads the batch it just produced to decide whether another
revision is warranted — continuation is a fixed policy, not an evidence-based decision, even
though plan.md §5 states the adjacent case (tier escalation) explicitly the other way: "Tier
escalation is a decision the loop makes and logs, not a fixed policy." Revision continuation has
never gotten the same treatment.

This is not hypothetical: `grep -rn max_revisions packages/research/loop_research/ tests/
specs/012-schema-conditioned-policy-synthesis/increments/` (run today) shows every committed or
live-run script sets `max_revisions` to **0 or 1** — `step7_run.py`'s `_CONFIG_G2` (0),
`_CONFIG_G3` (1), and every `increment_2026_*_recheck.py` script (0), with no exception found.
`ScaffoldLoopConfig`'s own default (`max_revisions=8`, `scaffold_loop.py:193`) has never been
exercised by any committed run. Reading `calls_by_tier` out of every committed `run.json` under
`.runs/loop_research/` confirms the consequence: frontier-tier escalation (`allow_escalation=
current is not None`, only possible once a revision beyond the first exists) has fired exactly
**once** across the whole chain (`2026-08-11T13-56-25Z_step7_9fc352`: `{"cheap": 10, "frontier":
1, "compile_repairs": 1}`); every other run shows `{"frontier": 0}`. The project's actual point —
"reads structured rollout outcomes... and rewrites the scaffold until the task holds" (README) —
has essentially never run past one revision step in a committed experiment.

## 2. The change

Add one new, **opt-in** field to `ScaffoldLoopConfig`:

```python
success_stop_threshold: float | None = None   # None preserves exact current behavior
```

In `run_scaffold_loop`, immediately after `batches.append(batch)` (`scaffold_loop.py:640`, before
`parent_id`/`motivating_batch_id` are rolled forward for the next prompt), add:

```python
if (
    config.success_stop_threshold is not None
    and batch.success_rate >= config.success_stop_threshold
):
    break
```

That is the entire change. Nothing else in `run_scaffold_loop`, `_produce_compiling_candidate`,
`structural_diff.py`, `g1.py`, `tau.py`, `scaffold.py`'s naming rules, or any contract file is
touched. With the field left at its default (`None`), every existing call site — including every
G1–G4 gate run and every recheck script above — behaves byte-for-byte as it does today, since the
condition can never be true. This is deliberate: the change must not retroactively alter the
meaning of any already-committed gate result.

The decision reads `RolloutBatch.success_rate`, a structured rollout outcome already required by
R3/C3 — not task text, not a hand-written reward function, and not a branch on which schema is
loaded. It satisfies C1 (no task-specific branching) the same way the existing `usd_ceiling` check
does: a schema- and task-agnostic function of the evidence the loop already consumes.

## 3. What this is NOT

- Not a proposal to raise `max_revisions` in any existing gate-governed script. That would be a
  hyperparameter change on top of an unexercised code path, not a structural one, and the routine
  prompt explicitly excludes hyperparameters from what a research day may propose.
- Not a change to `structural_diff.py`, G1–G4, τ, or the rubric. Those stay exactly as
  `contracts/eval-contract.md` defines them.
- Not a claim that early stopping is free. See the honest caveat in §5.

## 4. Confirms / refutes (pre-registered, for whoever executes this)

A recheck must use a **new** config with `max_revisions` raised above 1 for the first time in this
chain (e.g. 4) and `success_stop_threshold` set (e.g. 0.95) on `dev-a`, since the change is inert
at `max_revisions ∈ {0, 1}` and cannot be exercised there.

**Confirms if:** the loop reaches a batch with `success_rate >= success_stop_threshold` and stops
before `max_revisions`, strictly fewer `cheap`/`frontier` calls are logged than an otherwise
identical run with `success_stop_threshold=None`, and re-running G1 on every scaffold produced
(dev-a only, read-only check, no gate code touched) still passes — i.e. stopping early does not
silently ship an unresolved scaffold.

**Refutes if:** the loop never reaches the threshold in a reasonable number of revisions (meaning
the threshold or episode count is miscalibrated, not that the mechanism is wrong), or stopping
early measurably narrows a G2/G3 margin relative to a matched run that keeps revising (meaning
"good enough to stop" and "good enough to diverge under permutation" are different bars, and this
mechanism would need to check more than `success_rate` alone).

## 5. Honest caveat

Every script in this chain that would exercise this change today uses `episodes_per_batch=4`
(`_CONFIG_G2`/`_CONFIG_G3` and every recheck script), so `success_rate` only takes values in
`{0, 0.25, 0.5, 0.75, 1.0}` — a threshold like 0.95 is really asking for `1.0` on 4 episodes, which
is a noisy, low-confidence signal of genuine task success. Whoever executes this should either
raise `episodes_per_batch` for the recheck specifically (a parameter of the recheck script, not of
the structural change itself) or treat a single early stop as weak evidence, not proof the task
"holds."

## 6. Rubric (`contracts/eval-contract.md`, "Rubric — proposed loop changes")

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | §4 names the exact observation (call count, G1 on the stopped scaffold, G2/G3 margin vs. a matched non-stopping run) that would confirm or refute it. |
| Grounding | 5 | Cites the exact code path (`scaffold_loop.py:567-640`), a repo-wide `grep` run today showing `max_revisions` is 0 or 1 everywhere, and every committed `run.json`'s `calls_by_tier` (frontier escalated once, in one run, across the whole chain). |
| Scope | 5 | One new optional config field, one `if`/`break`, no other file touched; inert under every config used today. |
| Cost awareness | 5 | Strictly cost-reducing when enabled (fewer revisions than the fixed count it would otherwise run to); zero cost/risk when left at its default, which every existing script does. |
| Cheat resistance | 5 | Orthogonal to G1–G4; does not touch `structural_diff.py`/τ/naming; §5 states its own weak point (coarse `success_rate` under small `episodes_per_batch`) instead of hiding it. |

All ≥ 3 — queued, not discarded.

## 7. Outcome (2026-12-11)

Implemented exactly as scoped in §2: `ScaffoldLoopConfig.success_stop_threshold: float | None =
None` plus the `if`/`break` immediately after `batches.append(batch)` in `run_scaffold_loop`
(`scaffold_loop.py`). Three tests added to `tests/test_loop_research_step7.py`:
`test_success_stop_threshold_none_preserves_existing_behavior` (regression guard — default and
explicit-`None` runs are compared byte-for-byte, same seed, same stubbed replies, identical
`calls_by_tier`), `test_success_stop_threshold_stops_before_max_revisions` (a stubbed
`run_batch` returning `success_rate=1.0` stops the loop after one batch, well short of
`max_revisions=4`), and `test_success_stop_threshold_uses_strictly_fewer_calls_than_a_matched_non_stopping_run`
(the stopping run logs strictly fewer calls and strictly fewer scaffolds than a matched run with
`success_stop_threshold=None`). 120/120 `tests/test_loop_research_*.py` pass
(117 pre-existing + 3 new).

Ran the live recheck the manifest's `method` specifies:
`packages/research/loop_research/increment_2026_12_10_recheck.py`, against the real local
`claude-code`/haiku substitute provider (no OpenAI spend), `dev-a`, `max_revisions=4` (the first
time this chain has run above 1), `episodes_per_batch=20` (raised from the usual 4, per §5's own
caveat, specifically for this recheck), `success_stop_threshold=0.95` vs. a matched run with the
threshold at `None`.

**Result: `refutes_if`, for the pre-registered, non-mechanism reason §4 names.** Evidence, read
from `.runs/loop_research/2026-12-11T14-33-18Z_increment-2026-12-10-recheck_747085/run.json`:
the stopping arm's `success_rate` per batch was `[0.0, 0.0, 0.0, 0.0]` across all 4 batches — the
threshold was never reached, so the mechanism never had an opportunity to fire in this run, and
both arms ran the full `max_revisions=4` (5 scaffolds, 4 batches each). The cause is the
rollout policy, not the structural change: `run_batch`'s `_random_probe_policy` is uniform
actuator noise (spec.md §2 puts policy quality out of scope for this spec entirely), which does
not complete `dev-a`'s lift-and-place task inside a 60-step budget regardless of how the scaffold
reads — exercising this mechanism's confirms_if branch for real would need a policy actually
capable of reaching the task's success predicate, which spec.md §2 puts out of this spec's scope
("training a policy that is *good*") and is not something this recheck tried to supply.

The mechanism itself is not left unverified by this null result: `test_success_stop_threshold_stops_before_max_revisions`
and the strictly-fewer-calls test directly exercise the break condition with a stubbed
`success_rate=1.0` batch, so the code path this increment adds is known to work; this recheck
only establishes that it does not fire under realistic rollout conditions on `dev-a` at this step
budget with this policy. G1 was re-checked on the stopping arm's final scaffold anyway (it still
ran all 5 revisions, since the threshold never fired) and passed at score 1.0 — not a confirmation
of anything about the early-stop mechanism, just a sanity check that nothing about this change
left an unresolvable scaffold in the record.

**Disposition:** keep the change (zero behavioral effect on any existing gate-governed script,
proven by the regression test above; the mechanism itself is proven correct by unit test). Do not
raise `max_revisions` in any gate-governed config on the strength of this result — that would be
exactly the hyperparameter change §3 already excludes, and this recheck gives no evidence it
would help, since the blocker is rollout policy quality, not revision count. A future proposal
that wants to exercise this mechanism for real would need either a less adversarial task/step
budget for characterization purposes, or a non-random probe policy — both are policy-quality
changes, out of this spec's scope per spec.md §2's "Out of scope: ... training a policy that is
*good*."
