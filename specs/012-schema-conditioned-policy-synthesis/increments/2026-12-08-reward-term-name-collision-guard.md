# Increment 2026-12-08 — guard against within-scaffold reward-term name collisions

**Status:** proposed, not implemented. Scored against `contracts/eval-contract.md`'s rubric
below; queued as `experiments/queue/2026-12-08.yaml` for a future firing to implement and run, the
same propose/execute split `2026-11-09`, `2026-12-02`, `2026-12-04`, and `2026-12-06`'s manifests
used.

**Why today is a research day.** Step 0 run first (`git fetch origin routine/experiments`,
`gh api repos/atharva789/autobot/pulls/6`): `routine/experiments` is 137 commits ahead of
`master` with PR #6 open (draft, `mergeable_state: clean`, 0 human reviews, `updated_at`
unchanged since 2026-12-07T14:31:49Z) — treated as the repo's true state per step 0, not
`master`. Build order (`plan.md` §7) is still 7/8; step 8 remains externally blocked on
`evals/policy_synthesis/holdout/`, which still holds only its placeholder `README.md` (checked by
listing, not reading, its contents — this routine may not author held-out schemas itself, spec.md
§2/§9). `experiments/queue/` has no unexecuted item waiting — 2026-08-08, 2026-11-09, 2026-12-02,
2026-12-04, and 2026-12-06's manifests are all already executed (`2026-12-06.yaml`'s `executed:
2026-12-07`, confirmed by `routines/registry.md` and the README `ROUTINE` block) — so today
proposes a new one rather than executing an old one.

## 1. Where this picks up

[`2026-12-06`'s increment](2026-12-06-closed-vocabulary-reward-term-naming.md) §3 named a risk its
own change introduced without resolving it: "within-scaffold collisions" — two reward terms whose
`symbols[0]` share the same leaf entity could legitimately receive the same role token from
`_REWARD_TERM_ROLE_TOKENS`, producing identical `name` strings (`f"{role}__{leaf}"`) on two
structurally distinct terms. Its §8 recheck measured this at "0 repairs across 5 calls" and was
explicit that this is "not resolved or stress-tested," naming it "an open operational watch item"
for whoever picks it up next — not decided or implemented there.

This increment reads that risk through to its actual effect on `D`, which the prior increment did
not do. `structural_diff.py` as committed today:

```python
def term_names(scaffold: TrainingScaffold) -> frozenset[str]:
    return frozenset(t.name for t in scaffold.reward_terms)
```

```python
def normalized_weight_distance(a: TrainingScaffold, b: TrainingScaffold) -> float:
    weights_a = {t.name: t.weight for t in a.reward_terms}
    weights_b = {t.name: t.weight for t in b.reward_terms}
    ...
```

Both read directly from `packages/research/loop_research/structural_diff.py` as committed on
`routine/experiments` today, not paraphrased. A name collision inside a single scaffold silently
shrinks both: `term_names()`'s `frozenset(...)` collapses two distinct reward terms to one set
element, and `normalized_weight_distance()`'s dict comprehension drops one term's `weight`
entirely (Python dict construction keeps only the last value written for a repeated key). This is
two distinct, confirmed corruption channels in `D`'s two highest-weighted components (`term_names`
at 0.40, `normalized_weight_distance` at 0.15 — 0.55 of `D`'s total weight), not a hypothetical
one: whenever a collision occurs, the gate measures a scaffold with fewer apparent reward terms
and less apparent weight-divergence than it actually has, in either direction depending on which
side of a G2/G3 comparison the collision lands on.

## 2. The change

Add one validation check to `scaffold_loop.py`, a direct sibling of `_check_name_anchoring` (same
file, same section, same exception type `NamingConstraintError`, same
`_SCAFFOLD_COMPILE_ERRORS`/generic `_REPAIR_PROMPT` retry path every other naming-format and
compile failure already uses):

```python
def _check_name_uniqueness(candidate: TrainingScaffold) -> None:
    names = [t.name for t in candidate.reward_terms]
    seen: set[str] = set()
    for name in names:
        if name in seen:
            raise NamingConstraintError(
                f"reward term name {name!r} is used by more than one reward term in this "
                f"scaffold — every reward term's name must be unique within the scaffold "
                f"(increment 2026-12-08)"
            )
        seen.add(name)
```

Called from `_produce_compiling_candidate` immediately after `_check_name_anchoring(candidate)`
and before `_dry_run_compile`, so a colliding candidate never reaches the compile step and never
reaches `structural_diff.py` — the existing generic repair prompt (`_REPAIR_PROMPT`, already
formatted with whatever `_SCAFFOLD_COMPILE_ERRORS` message was raised) handles it with **no new
prompt text and no new repair-prompt branch**, exactly as it already does for a naming-format
violation or an unresolvable symbol.

Scoped deliberately to **loop-level validation, not the data model or the gate**:
`TrainingScaffold.__post_init__` (`scaffold.py`) is not touched — collisions among hand-written
test fixtures or the negative control are out of scope, since those are not produced through this
repair-retry path and a plain dataclass should not grow a rule only the real loop's candidates need
to obey. `structural_diff.py`'s `term_names()`/`normalized_weight_distance()` are **not** touched
either, even though §1 shows they are what actually gets corrupted — fixing the symptom there would
mean editing gate-computation code that `routines/registry.md`'s review checklist holds to a
higher bar ("diff the code against the contract, not the previous commit"), for a problem that is
fully preventable upstream. Preventing the collision from ever being accepted is strictly narrower
than changing how `D` is computed, and leaves `structural_diff.py` exactly as every prior increment
left it.

## 3. Hypothesis and what would refute it

**Hypothesis.** This is a correctness fix, not a result-moving one: on every run committed so far
(`2026-12-06`'s own recheck measured 0 repair rounds across 5 calls), the collision this guards
against has not actually occurred, so this change is not expected to move `D` on any already-run
permutation class. Its value is in closing a measurement-integrity gap before it silently
corrupts a future run's `term_names`/`normalized_weight_distance`, not in moving today's numbers.

**Observation that would confirm the gap is real and the fix engages.** Re-run
`step7_run.py`-style G2/G3 arms (same harness, same `_CONFIG_G2`) with a schema or task text that
elicits more reward terms per scaffold than the current four-to-five-term runs typically produce
(a wider lift-task description, or a schema with more same-role-plausible leaf entities), and
confirm: (a) if a genuine collision occurs, `_check_name_uniqueness` raises and the existing
repair-retry path recovers within `max_compile_retries` — logged the same way `2026-12-06`'s
recheck logged repair-round counts; (b) the collision, if any, is never silently absorbed into a
smaller `term_names`/`normalized_weight_distance` the way §1's code reading shows it would be
today.

**Observation that would refute the need for this guard.** If, across a meaningfully larger
sample of real loop calls than the 5 any recheck in this chain has used so far, a collision never
occurs even under conditions designed to provoke one (many same-leaf reward terms), that is
evidence the risk is real only in theory for this task class — worth recording plainly, but not
grounds to revert the guard, since §1's code reading already proves the corruption mechanism exists
independent of how often it fires (the same reasoning G1 is kept even though a well-behaved loop
rarely fabricates entities).

## 4. Rubric score (`contracts/eval-contract.md`)

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 4 | Names the exact corruption mechanism in two specific, quoted lines of committed code and the exact conditions (repair-retry log, a collision-provoking rerun) that would show the fix engaging or not. Not a 5: because the current evidence (0 collisions in 5 calls) means no committed run can yet confirm the fix *changes* a measured `D` value — only that it prevents a specific, demonstrated-by-reading-code corruption path if one occurs. |
| Grounding | 5 | Directly extends `2026-12-06` §3/§8's own named, unresolved risk, and grounds it one level deeper by reading `structural_diff.py` as committed today rather than restating the risk abstractly — the two quoted functions are copied verbatim from the file on `routine/experiments`, not paraphrased or estimated. |
| Scope | 5 | One function, one call site, one existing exception type, one existing generic repair path. No new field, no new prompt text, no gate/data-model/contract file touched — narrower than `2026-12-04`'s three-prompt change and `2026-12-06`'s rule rewrite. |
| Cost awareness | 5 | Adds zero new model-call shapes and zero new repair-prompt variants — reuses `_REPAIR_PROMPT` exactly as-is. On every run observed so far (0 collisions) this check costs nothing beyond one extra Python loop per candidate (no model call at all). Only a genuine collision adds a bounded repair round, under the existing `max_compile_retries` ceiling. |
| Cheat resistance | 5 | Protects measurement integrity directly: without this guard, a scaffold that happens to produce a name collision looks structurally smaller/less divergent to G2/G3 than it actually is, in either direction — closing that gap makes `D` a more faithful measure of the scaffold the loop actually produced, the same direction as both `2026-12-04` and `2026-12-06`. |

All dimensions ≥ 3 — queued, not discarded.

## 5. What this is not

- Not a change to `structural_diff.py`, `g1.py`/`entity_table.py`, `tau.py`, or any contract
  threshold, coefficient, or weighting. `term_names()` and `normalized_weight_distance()` are
  read in §1 to establish the risk is real, not edited.
- Not a change to `_REWARD_TERM_ROLE_TOKENS`, the `f"{role}__{leaf}"` naming format itself, or
  termination naming — orthogonal to `2026-12-04`/`2026-12-06`'s naming-format iterations, closing
  a gap those left open rather than extending the format a third time.
- Not a change to `TrainingScaffold`'s data model (`scaffold.py`) — scoped to the loop's own
  validate step, matching where `_check_name_anchoring` already lives, not to the four canonical
  records (data-model.md invariant 6).
- Not a hand-written reward function or policy for the lift task.
- Not implemented as of 2026-12-08. `_check_name_uniqueness` does not exist yet; this increment
  and `experiments/queue/2026-12-08.yaml` are what let a future firing implement and run it.
