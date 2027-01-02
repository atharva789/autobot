# Increment 2027-01-01 — do the three confirmed feedback mechanisms still hold up together?

**Status:** proposed and implemented 2027-01-01 (§4 implemented as a recheck script, no change to
`scaffold_loop.py`; live recheck run — outcome in §7).

## 1. Observation (grounded, read-only before any edit)

Build order (plan.md §7) is 7/8; step 8 remains externally blocked (spec.md §2/§9 — one-shot
held-out evaluation, not this firing's call to unblock). Today is a research day.

Reading the last nine increments in the "what feedback it sees" sub-chain
(2026-12-16 through 2026-12-31), grep-verified against each file's own `## 7`/`## 4` section:

| Increment | Mechanism | Outcome |
| --- | --- | --- |
| 2026-12-16 | `show_uncovered_entities` (ground-truth coverage) | **confirms_if** |
| 2026-12-18 | `stagnation_feedback` (self structural-diff) | **confirms_if** |
| 2026-12-20 | `stagnation_component_feedback` (4-component breakdown) | inconclusive |
| 2026-12-22 | `stagnation_uncovered_nudge` | inconclusive |
| 2026-12-24 | `stagnation_uncovered_nudge_prioritize_saturated` | inconclusive (named a scope limit: too many stacked preconditions to ever be non-inconclusive at `max_revisions=3`) |
| 2026-12-26 | `show_reward_feedback` (raw reward + breakdown) | **confirms_if** |
| 2026-12-27 | `reward_feedback_flag_smallest_term` | refutes_if |
| 2026-12-28 | `reward_feedback_show_trend` | inconclusive |
| 2026-12-31 | `reward_feedback_show_term_trend` | refutes_if |

Three independent **base** mechanisms confirmed (surfacing already-computed ground truth the loop
was throwing away: coverage, self-diff, reward). Every **derived nudge** stacked on top of one of
them since has come back inconclusive or refuted — 2026-12-24's own §5 names the mechanical reason
for several of these: stacking three or four preconditions (stagnant AND `symbol_set`-flat AND
coverage-incomplete AND saturated) on a shared `max_revisions=3` budget leaves too few interior
transitions for an eligible event to ever appear.

That pattern answers one question (more narrowly-gated nudges on top of a confirmed signal are not
paying off) but leaves a different one completely untouched: **every recheck to date, across all
twelve prior increments, enables at most one mechanism at a time, every other flag held at its
default (False).** Grep-verified (`grep -n "_SHARED_CONFIG_KWARGS\|ScaffoldLoopConfig(" packages/research/loop_research/increment_2026_12_*_recheck.py`)
— no recheck script in this repository has ever constructed a `ScaffoldLoopConfig` with more than
one of `show_uncovered_entities`/`stagnation_feedback`/`show_reward_feedback` set `True`
simultaneously. The three confirmed mechanisms are documented as independent and freely composable
(`scaffold_loop.py`'s own validation in `run_scaffold_loop` raises on several *nonsensical*
combinations — a nudge without its parent flag — but raises on none of these three together). Three
things individually confirmed to help could still cancel each other out when active together (e.g.
a longer combined prompt diluting each individual signal), or could keep each of their own,
separately-pre-registered effects intact. Nobody has looked.

## 2. The change

Not a new `ScaffoldLoopConfig` flag and not an edit to `scaffold_loop.py`. The "one change" here is
to the **experimental condition**: a recheck that runs the three already-confirmed mechanisms
*together* against a baseline with all three off, and re-applies each mechanism's own original,
already-pre-registered confirms/refutes criterion (2026-12-16's uncovered-count delta, 2026-12-18's
post-stagnation structural-diff-with-component-breakdown check, 2026-12-26's diagnosis-numeral
match) to this one pair of runs — not a new check invented for today, three already-reviewed ones
reused verbatim and applied to a condition nobody has exercised them under before.

**New file:** `packages/research/loop_research/increment_2027_01_01_recheck.py`. Two arms, same
`max_revisions=3`/`episodes_per_batch=4`/`step_budget=60`/`seed=23` shape every prior recheck in
this project has used, for direct comparability:

- **combined:** `show_uncovered_entities=True, stagnation_feedback=True, stagnation_tau=0.0278,
  show_reward_feedback=True`.
- **baseline:** all four of those `False`/`None` — today's equivalent of "every other flag at its
  default" from every prior single-flag recheck, except here *no* flag in this trio is at its
  non-default value on either arm except the combined arm's three.

`stagnation_tau=0.0278` is not a new literal: it is the same value every increment since 2026-12-14
has cited from the same committed calibration run
(`.runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json`).

## 3. What this is NOT

- **Not** a change to `scaffold_loop.py`, `structural_diff.py`, `tau.py`, G1–G4, or any existing
  flag's rendered text. Every mechanism exercised here already exists, already defaults to `False`,
  and already shipped through its own increment's rubric.
- **Not** a hand-written reward function (C1) and not a new nudge: nothing here adds a new
  conditional clause to `_REVISION_PROMPT`. It only changes which of the *existing* clauses are
  active simultaneously for one pair of runs.
- **Not** a claim that three confirmed mechanisms *should* ship together by default — `False`
  stays the default for all three after this increment, whatever the result. This is a diagnostic
  run, not a configuration change.
- **Not** a re-run of any prior increment's own recheck looking for a cleaner result at a
  different seed — the seed, schema, task, and per-mechanism criteria are copied verbatim from the
  increments that confirmed them.

## 4. Confirms / refutes (pre-registered)

Three independently-evaluated sub-checks, each reusing its own increment's original criterion
verbatim, applied to the **combined** arm (and, where the original criterion needs a matched
counterpart, the **baseline** arm stands in for it):

**(a) Coverage (2026-12-16's criterion).** Compare `_uncovered_entities` total count at revision 0
vs. revision 1 for both arms. Confirms (for this sub-check) if the combined arm's count strictly
shrinks and the baseline arm's does not shrink by the same amount, **and** G1 does not regress on
the combined arm's revision-1 scaffold. Inconclusive if revision 0 in the combined arm leaves no
entity uncovered (nothing to shrink).

**(b) Stagnation self-diff (2026-12-18's criterion).** At every position `j` in the combined arm's
own `consecutive_structural_diffs` where `diffs[j] < 0.0278` and `diffs[j+1]` exists, compare
`diffs[j+1]` against the baseline arm's `diffs[j+1]` at the same index. Confirms (for this
sub-check) if the combined arm's post-stagnation diff exceeds τ more, or by a larger margin, than
the baseline's at the same index, **and** the increase is not concentrated entirely in
`term_names`/`normalized_weight_distance` (the two components 2026-12-18's own §4 flags as cheap to
move without real behavioral change). Inconclusive if the combined arm never produces a stagnant
position.

**(c) Reward-feedback diagnosis (2026-12-26's criterion).** For every revision call in the combined
arm, format that revision's `mean_reward`/`mean_reward_breakdown` exactly as `reward_feedback_line`
renders them and check whether the combined arm's own captured `diagnosis` text contains one of
those exact numerals while the baseline arm's corresponding diagnosis does not. Confirms (for this
sub-check) if at least one revision shows this, **and** G1 does not regress. Inconclusive if no
revision call produces a usable diagnosis in either arm.

**Overall confirms_if (compounds cleanly):** every sub-check whose precondition is met in this run
reaches its own `confirms_if` shape — none of the three degrade to `refutes_if` because the other
two mechanisms are simultaneously active.

**Overall refutes_if (interferes):** at least one sub-check whose precondition is met in this run
reaches `refutes_if` by its own original criterion — evidence that stacking the other two
mechanisms measurably degrades a signal that, alone, was shown to help.

**Overall inconclusive:** none of the three sub-checks' preconditions are met in this particular
pair of runs (reported per-mechanism either way — a mechanism with no precondition this run is not
the same as a mechanism that failed).

## 5. Honest caveat

A 3-revision run gives each sub-check at most one or two observable transitions, same ceiling
every increment in this project has run into since 2026-12-20. A clean "compounds" result from one
small run is not a durable claim any more than 2026-12-26's own single-run `confirms_if` was; it
is one data point about whether interference is *detectable* at this budget, not a power analysis.
Combining three mechanisms also triples the rendered prompt's evidence load in one call, which by
itself could matter (a longer prompt diluting attention) independent of whether the three specific
signals conflict — this script cannot separate "more text" from "three specific signals" as the
cause of any effect it finds; that distinction, if this result invites pursuing it, is the natural
next residual. Not rerun at a different seed looking for a cleaner result, per this project's own
anti-cheat ethic (routines/registry.md, 2026-12-25 entry).

## 6. Rubric (`contracts/eval-contract.md`, "Rubric — proposed loop changes")

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | Three already-reviewed, already-pre-registered criteria, reused verbatim; a clear confirms/refutes/inconclusive split defined before the run. |
| Grounding | 5 | Grep-verified that no prior recheck has combined these three flags; every threshold (τ=0.0278) and criterion cited from its own already-merged increment, not invented here. |
| Scope | 4 | Zero lines changed in `scaffold_loop.py` or any gate/contract file — strictly an experimental condition, not a code change. Scored below 5, not 5, because it is not "one isolated flag" the way every prior increment's own change was; it deliberately activates three at once, which is the whole point of the question but is a larger simultaneous surface than this rubric's "one change" ideal describes. |
| Cost awareness | 5 | Same two-arm, `max_revisions=3` budget every prior recheck has used; zero new model-call paths; no new infrastructure. |
| Cheat resistance | 5 | Cannot move any gate, τ, or rubric number; purely diagnostic; a `refutes_if` here is exactly as publishable as a `confirms_if`, and is pre-registered as such. |

All five dimensions ≥ 3 — queued and executed, not discarded.

## 7. Live recheck result (executed 2027-01-02)

Run: [`.runs/loop_research/2027-01-02T14-28-41Z_increment-2027-01-01-recheck_49d696/run.json`](../../../.runs/loop_research/2027-01-02T14-28-41Z_increment-2027-01-01-recheck_49d696/run.json).
Both arms completed all 3 revisions (combined: 4 cheap-tier calls, 0 frontier; baseline: 4
cheap-tier calls, 0 frontier — no escalation on either side, ordinary variation).

**(a) Coverage — `refutes_if`.** Combined arm's uncovered-entity count: 12 (rev 0) → 11 (rev 1),
delta 1. Baseline arm's: 9 → 8, delta 1 — the **same** delta, not a larger one, so
`combined_delta > 0 and combined_delta != baseline_delta` is false. (`g1_combined_rev1_passed:
true`, not the deciding factor here.)

**(b) Stagnation self-diff — `confirms_if`.** `consecutive_structural_diffs`: combined
`[0.1168, 0.0037, 0.0601]`, baseline `[0.0798, 0.0558, 0.006]`. One stagnant position in the
combined arm (`j=1`, diff `0.0037 < τ=0.0278`): the following diff was `0.0601` (combined) vs.
`0.006` (baseline) — combined both exceeds τ and exceeds the baseline's value at the same index,
and the component breakdown driving it was not confined to the two cheap components
(`term_names: 0.1111`, `symbol_set: 0.0625`, `termination_causes: 0.0`,
`normalized_weight_distance: 0.0` — `symbol_set` moving is real, not cosmetic).

**(c) Reward-feedback diagnosis — `refutes_if`.** All 3 combined-arm revision diagnoses were read
directly from the captured replies. None contained any of that revision's own rendered
`mean_reward`/`mean_reward_breakdown` numerals verbatim (`combined_hits: []` at every revision;
`confirmed_at_this_revision: false` every time) — the model's free-text diagnoses discussed the
*substance* of the reward terms (e.g. "the wrist-velocity penalty is the largest negative term
(mean -0.536, weight 0.01)" at revision 1) without citing the exact decimal figures
`reward_feedback_line` renders, unlike 2026-12-26's own isolated recheck where exact-numeral
citation is what the criterion was built to detect. `g1_final_passed: true` on the combined arm's
final scaffold (no regression).

**Overall: `refutes_if`.** Two of the three sub-checks (coverage, reward-feedback) did not
reproduce their own individually-confirmed shape once active together with the other two
mechanisms; the third (stagnation self-diff) did. Per §4's pre-registered rollup, any sub-check
landing on `refutes_if` makes the overall outcome `refutes_if` — this is a real, honestly-reported
negative result, not a partial confirmation. It does not mean any of the three mechanisms is
individually wrong (each still stands on its own increment's own evidence); it means that, in this
one 3-revision run, two of the three stopped reproducing their own confirmed effect once the
prompt carried all three signals at once. Per §5's own caveat, this run cannot distinguish "three
specific signals interfering" from "a longer combined prompt diluting attention generally" as the
cause — that distinction is the natural next residual, not resolved here. Not rerun at a different
seed looking for a cleaner pair (this project's anti-cheat ethic, routines/registry.md 2026-12-25
entry). No gate threshold, τ, diff formula, or rubric criterion touched. No `holdout-*` path read.
