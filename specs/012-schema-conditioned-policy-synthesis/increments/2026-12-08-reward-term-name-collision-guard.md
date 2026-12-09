# Increment 2026-12-08 — guard against within-scaffold reward-term name collisions

**Status:** implemented and rechecked 2026-12-09 — **inconclusive** against this increment's own
pre-registered §3 criteria, for a reason this run surfaces rather than hides. See §6. Scored
against `contracts/eval-contract.md`'s rubric in §4 below (scoring unchanged; written before
implementation).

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

## 6. Outcome (2026-12-09 recheck)

Implemented exactly as scoped in §2: `_check_name_uniqueness` added to `scaffold_loop.py`
immediately after `_check_name_anchoring`, same `NamingConstraintError` type, same
`_SCAFFOLD_COMPILE_ERRORS`/`_REPAIR_PROMPT` retry path, no new prompt text. 3 new tests in
`tests/test_loop_research_step7.py`: a within-scaffold collision that passes anchoring but is
rejected by uniqueness; an all-unique scaffold unaffected; and a regression test built directly
against `structural_diff.py`'s `term_names()`/`normalized_weight_distance()` (independent of the
guard) proving §1's corruption claim on the committed implementation — `term_names()` collapses
two colliding terms to one `frozenset` element, and the weight dict comprehension silently keeps
only the later term's weight. 117/117 `tests/test_loop_research_*.py` pass (114 + 3 new).

Ran `increment_2026_12_08_recheck.py` (new script, mirrors `increment_2026_12_06_recheck.py`'s
structure) against the live local `claude-code`/haiku substitute provider, same `_CONFIG_G2`
(seed 11, 4 episodes/batch, 60-step budget) every prior G2 recheck in this chain has used.
Run: [`2026-12-09T14-28-00Z_increment-2026-12-08-recheck_952692/run.json`](../../../../.runs/loop_research/2026-12-09T14-28-00Z_increment-2026-12-08-recheck_952692/run.json).

`repair_rounds_total = 0` across all five loop calls (the baseline plus four mutants) — no
candidate was rejected by `_check_name_uniqueness`, so this run (like every prior one in this
chain) did not exercise a real collision. The guard added zero model calls and zero behavior
change on this run; all four G2 classes still pass, well clear of τ:

| Class | D today | D 2026-12-07 | delta | D/τ today |
| --- | --- | --- | --- | --- |
| `link_scaled` | 0.4535 | 0.4788 | −0.0253 | 16.3× |
| `limits_altered` | 0.6301 | 0.7069 | −0.0768 | 22.7× |
| `dof_removed` | 0.4540 | 0.6317 | −0.1777 | 16.3× |
| `topology_swapped` | 0.5823 | 0.3945 | +0.1878 | 20.9× |

(τ = 0.0278, from `.runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json`.)

**Result: inconclusive against this increment's own §3 criterion, and the criterion is what's
responsible.** This run's `D/τ` margins are all comfortably clear of the 3× floor (min 16.3×) and
no arm aborted — nothing here resembles the §3 refutation condition. But the pre-registered
"unchanged within noise" check (this run's own stated bar: `_NOISE_TOLERANCE = 0.05`) is met on
only 1/4 classes; three moved by 0.08–0.19. Since `repair_rounds_total = 0`, the guard could not
have caused any of that movement — it never rejected anything. The actual cause is ordinary
call-to-call variance between two independent, non-deterministic model calls on different days,
and this chain already has a committed precedent for swings at this scale: 2026-12-06's own
recheck recorded a day-over-day `D`-component swing (its `term_names`/`symbol_set` gap) as large
as 0.41 on `dof_removed` from a change that, like this one, did not touch `dof_removed`'s outcome
either. `_NOISE_TOLERANCE = 0.05` was set without checking that precedent first; it was too tight
for the noise floor this project's own prior runs had already demonstrated, not evidence against
the guard.

**What this does and does not establish.** Does: the guard compiles cleanly into the existing
retry path, costs nothing when no collision occurs (the only case observed so far, here and in
every prior recheck), and the corruption it prevents is real and reproducible on
`structural_diff.py` as committed (the three new unit tests, independent of any live model call).
Does not: demonstrate the guard catching and repairing a real collision in a live run — across six
recheck firings in this chain (5-call batches each), zero collisions have been observed, so that
path remains proven only by unit test, the same situation G1 is in for a well-behaved loop that
rarely fabricates entities. Not a reason to revert the guard (§1's code reading stands on its own),
but a real limit on what this recheck can claim.

**Scope limit on `_NOISE_TOLERANCE` itself.** This value was this run's own judgment call, not a
contract number — it is not `τ`, and nothing here proposes touching `contracts/eval-contract.md`.
Flagging for whoever next writes a day-over-day `D`-stability check: calibrate the tolerance
against this chain's own documented swings (up to 0.41) before picking a number, rather than
guessing one as this run did.
