# Increment 2026-12-24 — saturation-prioritized uncovered-entity nudge

**Status:** proposed 2026-12-24; implemented and executed 2026-12-25 (§2 implemented in
`scaffold_loop.py`, §4 live recheck run — outcome **inconclusive**, see §7).

## 7. Live recheck result (2026-12-25, added after §1-6 above were proposed 2026-12-24)

Matched pair of live runs on `dev-a` per §4's method (`stagnation_feedback=True`,
`stagnation_component_feedback=True`, `show_uncovered_entities=True`, `stagnation_uncovered_nudge=True`
on **both** arms, differing only in `stagnation_uncovered_nudge_prioritize_saturated`;
`max_revisions=3`, `episodes_per_batch=4`, `step_budget=60`, `seed=23`, tau=0.0278 read from the
committed `2026-08-06T13-35-51Z_step5_e3a5ab` calibration run). Run log:
[`.runs/loop_research/2026-12-25T14-31-06Z_increment-2026-12-24-recheck_7abe06/run.json`](../../../../.runs/loop_research/2026-12-25T14-31-06Z_increment-2026-12-24-recheck_7abe06/run.json).

The prioritized arm **aborted** (`status: aborted_error`) after one completed revision — 2
scaffolds, `consecutive_structural_diffs=[0.0829]` (above tau), 2 cheap-tier calls, 0 frontier.
This recheck script did not capture the underlying error text in any committed field — a real gap
in `increment_2026_12_24_recheck.py`, named here rather than guessed at; a future recheck of this
or a sibling mechanism should log `result.cost.get("error")` into the committed run record. The
matched arm completed all 3 revisions — 4 scaffolds, `consecutive_structural_diffs=[0.222, 0.201,
0.15]` (every value above tau), 4 cheap-tier calls, 1 frontier escalation.

Neither arm's own trajectory had a single stagnant-and-`symbol_set`-flat position
(`prioritized_positions=[]`, `matched_positions=[]`, `common=[]`). §4's `confirms_if`/`refutes_if`
both require a position common to *both* arms meeting all four stacked preconditions (stagnant,
`symbol_set`-flat, an uncovered entity exists, that entity's joint is also saturated in the same
batch) — this run landed zero positions meeting even the first two, on either arm, so the fourth
precondition was never reachable. This is **inconclusive**, exactly the category §5 above
pre-registered as the likely outcome: 2026-12-22's own recheck already found zero common positions
on its three preconditions; stacking a fourth, independent one can only narrow that window further,
never widen it, and this run confirms that prediction rather than refuting it.

`run_g1` on the prioritized arm's final scaffold: `passed=True, score=1.0` — no regression.
`wall_clock_s: 287.29` against `usd_ceiling: 5.0`, `usd_total: 0.0` (local substitute provider).

A real, honestly-reported non-result. The prioritized arm's early abort makes this run weaker
evidence than 2026-12-22's own live recheck (which at least completed both arms) — named plainly
rather than re-run with a different seed to try for a cleaner pair, which would be cherry-picking
against this project's own anti-cheat ethic (increment §4/§5's own standard). No gate/τ/rubric/
diff-formula code touched by this recheck; `_uncovered_entities`, `structural_diff.py`'s component
functions, and `symbols.parse_symbol` were all called read-only with their existing signatures.

**Targets:** loop structure — "what feedback it sees" (routine prompt §"Decide what today is";
loop-contract.md C3). Does not close, and on this run's evidence cannot yet speak to, the residual
2026-12-22's own increment named on itself (§5): whether naming the *specific* rollout-observed
joint, rather than the whole unordered uncovered set, changes which entity a model references. A
cleaner pair of completed live arms, or several seeds, would be needed before this mechanism's own
confirms_if/refutes_if can be evaluated at all — not attempted here, named as the honest scope limit
this result leaves for whoever picks this thread up next.

## 1. Observation (grounded, read-only, no model calls)

Read `scaffold_loop.py` fresh today against this branch's current `HEAD` (`ceededaf`, line numbers
re-verified, not copied from an older increment):

- `_uncovered_entities` (lines 166–194) returns every joint/site/actuator/sensor name the schema
  defines that no reward term or termination currently references. 2026-12-22's
  `stagnation_uncovered_nudge` (lines 811–819) surfaces this whole set, unordered, to the model —
  closing the narrower "swap between two already-referenced entities" failure mode its own
  increment named, but leaving open the gap both 2026-12-20's §5 and 2026-12-22's §5 name
  explicitly and neither closes: **G1 only requires a referenced symbol to be schema-real, never
  task-useful.** A model satisfying the nudge by picking any uncovered entity — including one with
  no bearing on lift-and-place-to-height — passes every check this loop runs today.
- `batch = batches[-1]` (line 757) is already in scope at the exact point `uncovered` is computed
  (line 760), three lines later. `RolloutBatch.joint_saturation` (`scaffold.py:138`,
  `Mapping[str, float]`, "fraction of steps each limited joint spent at its limit") is already
  rendered into every revision prompt (`scaffold_loop.py:424/846`) as part of C3's structured
  rollout evidence — it is not a new field, just one the uncovered-entity nudge has never looked
  at.
- Unlike `contact_events`'s keys (compound body-pair names such as `"gripper_payload"`, ambiguous
  to split back into individual body names when a body name itself contains an underscore, e.g.
  `upper_arm`), `joint_saturation`'s keys are exactly the schema's own joint names — no parsing, no
  ambiguity, a direct set-intersection against `uncovered["joint"]`.

A joint the rollout itself drove to its limit is observed behavioral evidence that the joint was
doing something during the attempt — a strictly stronger signal of relevance than "this name exists
somewhere in the schema," which is all the current nudge has. It does not prove the joint matters
to the *task's success criterion* (a joint can saturate for reasons unrelated to lift-and-place,
e.g. a random-probe policy driving an unrelated joint to its range limit — see §5), but it is more
than zero evidence, and it is evidence already flowing through the loop under R3/C3, not a new
signal invented for this increment.

## 2. The change

One new, **opt-in** field, gated on its parent exactly as `stagnation_uncovered_nudge` itself is
gated on `stagnation_component_feedback`/`show_uncovered_entities`:

```python
stagnation_uncovered_nudge_prioritize_saturated: bool = False   # False is byte-for-byte inert
```

Eager validation (extending the existing block at line 695): raise if this flag is `True` while
`stagnation_uncovered_nudge` is `False` — it has nothing to attach to without the parent's own
`uncovered_nudge` text already being built, the same fail-fast convention every flag in this file
already follows.

Inside the existing `uncovered_nudge` construction (lines 811–819), once its three existing
preconditions already hold (`stagnation_uncovered_nudge`, `"symbol_set" in flat`,
`any(uncovered.values())`):

```python
saturated_uncovered_joints = sorted(set(uncovered.get("joint", [])) & set(batch.joint_saturation))
if config.stagnation_uncovered_nudge_prioritize_saturated and saturated_uncovered_joints:
    uncovered_nudge += (
        " Of those, this rollout's own joint_saturation already flagged "
        f"{saturated_uncovered_joints} as spending part of the batch at their limit -- that is "
        "observed behavior from this attempt, not a name picked blind; prefer one of these over "
        "the rest of the uncovered set."
    )
```

`batch` is already bound at line 757, three lines above `uncovered`; `joint_saturation` is already
rendered elsewhere in the same prompt. No new state, no new model call, no new `RolloutBatch`
field, no change to `_uncovered_entities` or `structural_diff.py`. When
`saturated_uncovered_joints` is empty (no uncovered joint happens to be saturated this revision),
the clause renders nothing and `uncovered_nudge` is identical to 2026-12-22's own text — the flag
degrades to a no-op rather than inventing a signal where none exists.

## 3. What this is NOT

- Not a change to `D`, τ, G1–G4, `structural_diff.py`, `tau.py`, or `_uncovered_entities`'s own
  logic — `joint_saturation` is read, never written, with its existing contracted shape
  (`scaffold.py:138`).
- Not a hand-written reward function or a task-text branch (C1): the clause is a pure function of
  `uncovered` (schema minus referenced symbols) and `batch.joint_saturation` (rollout evidence
  already in every prompt), neither inspecting `task_text`.
- Not a claim that a saturated joint is *correct* for this task, only that it is *observed*, which
  is a narrower and more defensible claim — see §5's honest caveat, which this increment does not
  resolve.
- Not an independent fifth mechanism: it only ever renders inside `stagnation_uncovered_nudge`'s
  own already-gated branch, the same relationship that nudge has to
  `stagnation_component_feedback`, which has to `stagnation_feedback`.

## 4. Confirms / refutes (pre-registered, for whoever executes this)

A matched pair of live runs on `dev-a`, mirroring 2026-12-22's own recheck shape exactly:
`stagnation_feedback=True`, `stagnation_component_feedback=True`, `show_uncovered_entities=True`,
and `stagnation_uncovered_nudge=True` on **both** arms (this increment's own mechanism has nothing
to show otherwise), differing only in `stagnation_uncovered_nudge_prioritize_saturated`; same
`max_revisions>=3`/`episodes_per_batch`/`step_budget`/seed shape as every prior recheck in this
chain for comparability; τ read from the same committed calibration run,
`.runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json` (τ=0.0278) — never a second
hand-typed literal.

**Confirms if:** at a revision where `stagnation_uncovered_nudge` would already fire in both arms
(stagnant, `symbol_set` flat, uncovered entity exists) **and** at least one uncovered joint is also
in that revision's own `batch.joint_saturation`, the prioritized arm's next-revision `symbol_set`
includes that saturated joint's symbol where the matched (non-prioritized) arm's corresponding
revision does not reference it.

**Refutes if:** both arms' next-revision `symbol_set` draws the same mix of uncovered entities
regardless of whether the nudge specifically calls out the saturated joint — i.e. naming the
rollout-observed joint produces no different pattern of reference than the plain, unordered
uncovered-entity list alone.

## 5. Honest caveat

This stacks a **fourth** precondition on top of 2026-12-22's already-inconclusive three (stagnant,
`symbol_set`-flat, coverage-incomplete): at least one uncovered joint must *also* be
saturated in the specific `RolloutBatch` that motivated the revision. 2026-12-22's own live recheck
found zero positions satisfying even its three preconditions in the matched arm; a fourth,
independent condition can only narrow that window further, not widen it. A future executor may
need several live runs, or a schema/seed/policy combination more likely to drive an actuated joint
to its `ctrlrange` limit (the random-probe policy, `_random_probe_policy`, is schema-agnostic
uniform noise per actuator — it has no reason to concentrate saturation on any particular joint),
before a non-`inconclusive` result is possible at all. Reported here as a real scope limit, not
solved by this proposal — consistent with every propose-day increment in this chain naming its own
precondition cost up front rather than discovering it only at execute time.

A second, uncorrected residual carried forward from both 2026-12-20's and 2026-12-22's own §5:
saturation is evidence the joint moved during the attempt, not evidence it is relevant to
*lift-and-place-to-height* specifically. A joint could saturate from friction, an unrelated
exploratory motion, or the random-probe policy's own noise, and this mechanism cannot and does not
try to distinguish those cases from a joint that saturated because it was doing load-bearing work.
Closing that gap would require reading rollout evidence against the task's own success criterion
(`termination_histogram`'s `"success"`/`"drop"` causes, specifically), which is a larger, separate
change this increment does not attempt — named here so it is not mistaken for solved.

## 6. Rubric (`contracts/eval-contract.md`, "Rubric — proposed loop changes")

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | §4 names the exact, narrower observation (whether the prioritized arm's new reference is specifically the saturated joint) and distinguishes it from 2026-12-22's already-answered "does naming any uncovered entity change anything" question. |
| Grounding | 5 | Built directly on 2026-12-20's and 2026-12-22's own named residual ("schema-real, not task-useful"); uses `RolloutBatch.joint_saturation`, a field already contracted (`scaffold.py:138`) and already rendered in every revision prompt (line 846) — no new metric, no new call; line numbers re-verified today against `HEAD ceededaf`. |
| Scope | 5 | One new optional boolean, gated to require its one parent flag, one conditional clause appended to an already-gated branch, built from two already-computed, already-contracted values (`uncovered`, `batch.joint_saturation`). Touches no gate/τ/contract file; `_uncovered_entities`/`structural_diff.py` untouched. |
| Cost awareness | 5 | Zero new model calls under any configuration — a set intersection over two values the revision loop already materializes every revision, flag on or off. |
| Cheat resistance | **4** | Strictly narrows, but does not close, the exact gap 2026-12-20/2026-12-22 named on themselves: a saturated-and-uncovered joint is observed rollout behavior, not an arbitrary schema name, so it is harder to satisfy by picking something irrelevant than the unconstrained full uncovered set was — but §5 names plainly that saturation does not imply task-relevance, and nothing here (or anywhere on this branch) checks a reference against the task's own success criterion. Scored honestly below 5 for this named, uncorrected residual. |

All five dimensions ≥ 3 (four at 5, one honestly at 4) — queued, not discarded.
