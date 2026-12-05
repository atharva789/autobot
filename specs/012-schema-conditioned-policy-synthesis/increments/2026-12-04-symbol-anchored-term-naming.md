# Increment 2026-12-04 — anchor reward/termination names to their primary symbol

**Status:** implemented and rechecked 2026-12-05 — **inconclusive** against both pre-registered
criteria below (§6). Scored against `contracts/eval-contract.md`'s rubric below; queued for a
future firing (local-substitute or compute-plane) as `experiments/queue/2026-12-04.yaml`. Per the
routine's own authority (spec.md §9), a research-day proposal is written and queued, not
implemented unilaterally the same day — 2026-12-05 was that future firing.

**Why today is a research day, not an implementation day.** Build order (plan.md §7) is still
7/8; step 8 remains externally blocked on `evals/policy_synthesis/holdout/`, which still holds
only its placeholder `README.md` (this routine may not author held-out schemas itself — spec.md
§2/§9). No new unexecuted proposal was sitting in `experiments/queue/` (2026-08-08, 2026-11-09, and
2026-12-02's manifests are all already executed, per `routines/registry.md` and the increments they
point at), so today proposes a new one rather than executing an old one.

## 1. What today's read of the most recent run showed

Re-derived, read-only, from already-committed scaffolds in
[`.runs/loop_research/2026-12-02T14-17-59Z_step7_b77f5f/`](../../../.runs/loop_research/2026-12-02T14-17-59Z_step7_b77f5f/run.json)
— no gate/diff-formula code touched, no new model call, no `.runs/` history modified. The run's
`gates.json` records `original_scaffold_id: sc_fc675b25e03c` for all four G2 arms; decomposing
`structural_diff.py`'s own four weighted components for `sc_fc675b25e03c` against each of its four
permutation mutants (`sc_f2c6c86c63fc`/`sc_da66deae329a`/`sc_653563c2c7a7`/`sc_9c79e1ab2edc`)
reproduces the committed `D` values exactly and breaks them down as:

| Permutation | `D` | `term_names` (×0.40) | `symbol_set` (×0.25) | `termination_causes` (×0.20) | `weight_dist` (×0.15) |
| --- | --- | --- | --- | --- | --- |
| `link_scaled` | 0.6677 | 0.8182 (0.3273) | 0.6923 (0.1731) | 0.8333 (0.1667) | 0.0045 (0.0007) |
| `limits_altered` | 0.7155 | 0.9375 (0.3750) | 0.6765 (0.1691) | 0.8571 (0.1714) | 0.0000 (0.0000) |
| `dof_removed` | 0.8758 | 1.0000 (0.4000) | 0.6364 (0.1591) | 0.8333 (0.1667) | 1.0000 (0.1500) |
| `topology_swapped` | 0.8900 | 1.0000 (0.4000) | 0.5600 (0.1400) | 1.0000 (0.2000) | 1.0000 (0.1500) |

Two things follow directly from this table, both already partly flagged by prior increments but
not stated together before:

**(a) `term_names` supplies 82–100% of its own ceiling in every class, more than any other
component supplies of its ceiling.** This is the gate's single largest weight (0.40 of 1.0) and it
is already near-saturated everywhere — including `link_scaled`/`limits_altered`, the two classes
that change no entity name at all. `2026-12-02-g2-naming-vocabulary-control.md` §1 already showed
this component is noisy in the *opposite* direction: two independent calls can coincidentally reuse
the same English words for a term (`actuator_effort_penalty`, `touch_contact`) and *depress*
`term_names`, which is why `link_scaled`/`limits_altered` were briefly the two lowest-margin classes
on 2026-12-02 after being the two highest on 2026-08-11. Today's table shows the same component
sitting at or near its ceiling on this run instead — i.e. `term_names` swings by incidental wording
luck in *either* direction, independent of how much the scaffold actually re-engaged with the
schema. A component this volatile should not be the one doing the most work in the gate's largest
weight class.

**(b) `symbol_set` — the component that most directly measures schema engagement — never saturates,
even on `dof_removed`/`topology_swapped` where entities are actually removed or reparented (0.56–0.69
throughout).** The real loop's `symbol_set` moves on every class, including `link_scaled`/
`limits_altered` where the entity *names* available are identical before and after — unlike
`vocabulary_reuse_loop.py` (`2026-12-02` increment §6), whose `symbol_set` is exactly `0.0` on those
same two classes by construction. That contrast is itself evidence the real loop is choosing
different combinations of real entities across independent calls, not just reusing a fixed mapping
— but it also means `symbol_set`, the component best anchored to the schema, is consistently the
*smaller* contributor next to a component (`term_names`) that is not anchored to the schema at all.

## 2. The change

Add one constraint to `scaffold_loop.py`'s three prompts (`_INITIAL_PROMPT`, `_REVISION_PROMPT`,
`_REPAIR_PROMPT`) governing the `"name"` field of `reward_terms`/`terminations`: the name must be
built from a short, free-chosen role token (e.g. `penalty`, `bonus`, `progress`, `fault`) joined to
the **leaf name of the term's first-listed symbol** (e.g. `symbols[0]` = `"site.shelf_target"` →
leaf `shelf_target` → name `progress__shelf_target`). This is a formatting constraint on an
already-required field, not a new field, and not a change to `expression`/`predicate` semantics —
`structural_diff.py`, `g1.py`/`entity_table.py`, and every contract threshold are untouched.

Mechanically: `scaffold_loop.py` already parses and validates the model's JSON reply
(`_parse_reward_terms` et al., referenced near line 75); this change adds one post-parse check
there — reject (same path as today's existing compile-repair retry, `_REPAIR_PROMPT`) a reply whose
`name` does not end in the leaf of its own `symbols[0]`, rather than trusting free-form naming.

## 3. Hypothesis and what would refute it

**Hypothesis.** Anchoring `name` to `symbols[0]`'s leaf makes `term_names` divergence track
`symbol_set` divergence (both now functions of *which entity the term is about*, not independently
of it also encoding *how the model happened to phrase it*), which removes the wording-luck noise
`2026-12-02`'s increment identified without reducing the real loop's genuine margin — because the
real loop's `symbol_set` component already shows the schema-driven variation (§1(b)) that `D` needs;
this change only stops a second, unanchored component from adding noise on top of it.

**Observation that would confirm it.** Re-run `step7_run.py`'s four G2 arms with this constraint
active. `term_names` jaccard distance should move to track `symbol_set` jaccard distance closely
(e.g. within ~0.1 of each other) on every class, instead of today's pattern where `term_names` sits
near its ceiling regardless of `symbol_set`'s value (e.g. `topology_swapped`: `term_names`=1.0,
`symbol_set`=0.56 — a 0.44 gap). Aggregate `D` may fall on some classes (if `symbol_set` and
`term_names` were previously both high by independent luck) — that is an expected, acceptable
consequence stated here in advance, not a failure, provided `D` still clears `τ` (0.0278) on every
class by the same wide margin order it does today (`D` values here are 24–32× `τ`; `symbol_set`
alone, at 0.25 weight and a 0.56–0.69 range, already contributes 0.14–0.17 on its own, ~5–6× `τ`).

**Observation that would refute it.** If, after the constraint, `D` on any class drops to within a
small multiple of `τ` (say, under 3×) rather than comfortably above it, that means `symbol_set` plus
`termination_causes`/`weight_distance` alone are *not* sufficient margin and `term_names`'
independence was load-bearing for G2's current pass — in which case this change should be reverted,
written up as a refutation here, and `2026-12-02`'s open question (whether `D`'s weighting needs a
human-reviewed contract revision, not something this routine may decide) becomes more urgent, not
less.

## 4. Rubric score (`contracts/eval-contract.md`)

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | Names the gate (G2), predicts a specific, checkable convergence (`term_names` within ~0.1 of `symbol_set` on every class) and a precise refutation condition (`D` falling under ~3×`τ` on any class). |
| Grounding | 5 | Built directly from this firing's own read-only decomposition of an already-committed run (§1), itself extending `2026-12-02`'s increment §1/§6 rather than restating it. |
| Scope | 4 | One constraint on one field's format, enforced at one post-parse validation point, in prompts that already exist. Not a 5 only because it touches three prompt strings (`_INITIAL_PROMPT`/`_REVISION_PROMPT`/`_REPAIR_PROMPT`) rather than one. |
| Cost awareness | 4 | Reuses the existing `step7_run.py` harness and call pattern exactly — no new call type, no new tier. Not a 5 because re-validating/retrying a name that violates the new constraint could add one `_REPAIR_PROMPT` round-trip per offending term on early runs; bounded (existing repair-retry ceiling applies) but not zero. |
| Cheat resistance | 5 | Removes a channel (free-form naming) through which a scaffold's apparent divergence can inflate or deflate independent of real schema engagement — directly responsive to `2026-12-02`'s finding that this channel can be exploited (deliberately, by `vocabulary_reuse_loop.py`) or simply land by chance (as it did for the real loop on `link_scaled`/`limits_altered`). |

All dimensions ≥ 3 — queued, not discarded.

## 5. What this is not

- Not a change to `structural_diff.py`, `g1.py`/`entity_table.py`, `tau.py`, or any contract
  threshold. `term_names` is still computed the same way (set of `t.name for t in reward_terms`);
  only what the model is allowed to put *in* `name` changes.
- Not a hand-written reward function or policy for the lift task — the constraint is purely about
  the `name` field's string shape, not `expression`/`predicate` semantics, weights, or which
  symbols a term may reference.
- Not implemented as of 2026-12-04. The post-parse check does not exist yet; this increment and
  `experiments/queue/2026-12-04.yaml` are what let a future firing pick this up and implement + run
  it, the same propose/execute split `2026-11-09` and `2026-12-02` used.
- Not a claim that today's `term_names` values (0.82–1.0) are wrong or that the real loop is
  cheating — §1(b)'s `symbol_set` contrast against `vocabulary_reuse_loop.py` is evidence the real
  loop *is* engaging with the schema. This increment's claim is narrower: that a second, unanchored
  component is adding volatility on top of that genuine signal, in a direction that has already
  swung from "inflates margin" (2026-08-11→2026-12-02 link_scaled inversion) to "near ceiling
  regardless" (today), and anchoring it removes the volatility without removing the signal.

## 6. Outcome (2026-12-05 recheck)

**Implemented** 2026-12-05 in `scaffold_loop.py`: `NamingConstraintError`, `_check_name_anchoring`
(checked in `_produce_compiling_candidate` before `_dry_run_compile`, same repair-retry path as
every other `_SCAFFOLD_COMPILE_ERRORS` member), and one added paragraph to the shared
`_SYMBOL_GRAMMAR` block (so `_INITIAL_PROMPT`/`_REVISION_PROMPT`/`_REPAIR_PROMPT` all carry the new
rule, per §2's plan). `tests/test_loop_research_step7.py` gained three new tests for the check
itself plus name fixes to five existing stubs whose `symbols[0]` the test mutates (so each test
still isolates its own intended failure path rather than tripping the new check first).

**Re-run**: `packages/research/loop_research/increment_2026_12_04_recheck.py`, exactly the method
§2/the manifest specified — the real loop's four G2 arms (dev-a baseline vs each permutation
mutant), same `_CONFIG_G2` `step7_run.py` uses. Committed run:
[`.runs/loop_research/2026-12-05T14-31-07Z_increment-2026-12-04-recheck_e3956a/run.json`](../../../.runs/loop_research/2026-12-05T14-31-07Z_increment-2026-12-04-recheck_e3956a/run.json).

| Permutation | `D` | `term_names` | `symbol_set` | `\|gap\|` | `D / tau` |
| --- | --- | --- | --- | --- | --- |
| `link_scaled` | 0.5615 | 0.7778 | 0.4615 | 0.3163 | 20.2× |
| `limits_altered` | 0.7033 | 0.8889 | 0.6111 | 0.2778 | 25.3× |
| `dof_removed` | 0.6111 | 0.9231 | 0.4286 | 0.4945 | 22.0× |
| `topology_swapped` | 0.6857 | 0.9091 | 0.6818 | 0.2273 | 24.7× |

**Neither pre-registered condition fired — outcome is `inconclusive`, not `confirms_if` or
`refutes_if`:**

- **Confirmation condition** (§3: `term_names` within ~0.1 of `symbol_set` on every class) did
  **not** hold. The gap is 0.23–0.49, essentially the same range the constraint was meant to close
  (the motivating table in §1 showed gaps of 0.13–0.44) — on `dof_removed` the gap is *wider* than
  before (0.44 → 0.49). `term_names` still sits at 0.78–0.92, barely below its prior 0.82–1.0 range.
- **Refutation condition** (§3: any class's `D` falling under ~3× τ) also did **not** hold — every
  class still clears τ by 20–25×, essentially unchanged from the run this increment was built from.

**Why the hypothesis's mechanism didn't fire.** The constraint only fixes the *suffix* of `name`
(the leaf of `symbols[0]`); it leaves the prefix (`lift`, `progress`, `grip_contact`, whatever
free-form role token the model picks) completely unconstrained, and `term_names` is computed over
the *whole* string. Two terms anchored to the same symbol but with different prefixes still count
as different names under `term_names`'s set-membership jaccard distance — which is exactly what
keeps happening, since the model has no reason to reuse the same prefix vocabulary call to call.
Anchoring the suffix did not anchor the set membership the gate actually measures.

**Disposition:** this is a real negative result, not a bug in the recheck. The change is **kept in
place** (it is a harmless, if ineffective, constraint — the prompts are slightly more specific, the
`_check_name_anchoring` gate adds no false rejections observed in this run) but **does not solve
the problem §1 identified**. `term_names`'s volatility from free-form wording remains a live
concern for whoever reviews `eval-contract.md`'s weighting (§3's own fallback: "flag
`eval-contract.md`'s weighting as needing human-reviewed revision rather than resolving it here").
Suggested next angle for a future proposal (not decided here — a human reviews `eval-contract.md`
changes): anchoring the *whole* `name` string deterministically to its symbols (e.g. requiring
`name == f"{role}__{leaf}"` from a small closed vocabulary of role tokens, not free-form prefixes)
rather than only constraining the suffix — but that is a larger, more opinionated constraint than
today's, and deserves its own rubric scoring rather than being folded into this already-closed
increment.
