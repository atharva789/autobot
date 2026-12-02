# Increment 2026-12-02 — a naming-vocabulary negative control for G2/G3

**Status:** proposed, not implemented. Scored against `contracts/eval-contract.md`'s rubric below;
queued for the compute plane / a future local-substitute firing as
`experiments/queue/2026-12-02.yaml`. Per the routine's own authority (spec.md §9), a research-day
proposal is written and queued, not implemented unilaterally that same day.

**Why today is a research day, not an implementation day.** Build order (plan.md §7) is still 7/8;
step 8 remains externally blocked on `evals/policy_synthesis/holdout/`, which still holds only its
placeholder `README.md` (this routine may not author held-out schemas itself — spec.md §2/§9).

## 1. What today's full six-arm re-run actually showed

See [`2026-11-09-initial-prompt-self-check.md`](2026-11-09-initial-prompt-self-check.md)'s new §7
for the full numbers; summary here only for context. This firing ran `step7_run.py` end to end
(not just the single `dof_removed` arm 2026-12-01 ran) and committed
[`.runs/loop_research/2026-12-02T14-17-59Z_step7_b77f5f/run.json`](../../../.runs/loop_research/2026-12-02T14-17-59Z_step7_b77f5f/run.json).
All gates pass; the negative control still correctly fails G1–G3 on every required arm.

The four G2 classes' margins inverted relative to 2026-08-11 — `link_scaled` (0.6677) and
`limits_altered` (0.7155) are now the two lowest, where they were previously the two highest
(0.9079, 0.9432). Decomposing `D` into `structural_diff.py`'s own four components (read-only,
against already-committed scaffold files — no formula touched) showed why: `link_scaled`'s mutant
scaffold happened to reuse two of the baseline's seven reward-term names verbatim
(`actuator_effort_penalty`, `touch_contact`), dragging down the `term_names` component — the
single largest weight in `D` at 0.40 of 1.0 — while its `symbol_set` and `termination_causes`
distances sat in the same range as the other three classes. Two independent model calls
(loop-contract.md C6: no shared prompt context) describing a similar lift task landed on the same
English words for "penalize total actuator force" and "reward finger contact" by ordinary
vocabulary overlap, not by reduced engagement with either schema.

No gate is at risk — 0.6677 is still ~24× τ (0.0278) — but this means a nontrivial share of `D`'s
value, and therefore of which permutation class looks "worst" on a given run, is driven by whether
two independently-generated scaffolds happen to pick the same English words, not by how much
either one actually re-engaged with its schema's structure.

## 2. The change

Add a second negative-control variant alongside `static_scaffold_loop.py`'s existing one: call it
`vocabulary_reuse_control` (new file, `packages/research/loop_research/vocabulary_reuse_loop.py`;
not written yet — this is a proposal, see "What this is not" below).

The existing static control is a single hard-coded scaffold object, identical every call — it
scores `D = 0` against itself by construction, which is why it fails G1 on every schema but
`dev-a` and fails G2/G3 outright. It proves the gates catch a loop that **ignores the schema
entirely**. It does not and cannot test whether the gates catch a loop that **reads the schema
correctly per-call** (so it would pass G1 on every schema, unlike the existing control) but always
drafts its reward-term and termination names from a small, fixed, generic vocabulary bank
(`effort_penalty`, `distance_error`, `contact_bonus`, `velocity_penalty`, `drift_penalty`,
`success`, `dropped`, ...) regardless of which schema it is looking at — mapping those generic
names to each schema's real symbols (so G1 passes) without ever re-deriving the *names* from the
robot in front of it. That is a more realistic shortcut than "ignore the schema" and today's
component breakdown is the first evidence that it could partially exploit `D`'s largest-weighted
term even without deliberately targeting it.

Concretely: the new control reads the real entity table (like the real loop; unlike the existing
static control) and emits a scaffold whose `reward_terms`/`terminations` are drawn from the fixed
vocabulary bank above, with symbols and weights filled in from that schema's actual entities, no
model call at all (purely programmatic — this is a control, not a loop variant competing for
tier/cost budget).

## 3. Hypothesis and what would refute it

**Hypothesis.** Because `term_names` jaccard distance carries 0.40 of `D`'s weight and is computed
on exact string equality of term names, a control that reuses a small, fixed naming vocabulary
across every schema will score a materially lower `D` against another independent scaffold drawn
from the same vocabulary bank than its `symbol_set`/`termination_causes` divergence alone would
predict — demonstrating that `D`'s current weighting gives real, non-trivial credit for naming
coincidence, a dimension G1–G3 were not designed to reward or penalize (eval-contract.md: "an LLM
rephrasing a rationale must not register as a change" — the same principle should extend to
incidental name overlap, but the current formula only excludes rationale text, not term labels).

**Observation that would confirm it.** Running this control against two structurally different
dev schemas (`dev-a`/`dev-b`, mirroring G3) or against a G2 permutation pair produces a `D` whose
`term_names` component sits noticeably below 1.0 (unlike `dof_removed`/`topology_swapped` in
today's real-loop run, both exactly 1.0) purely from vocabulary-bank overlap, while `symbol_set`
and `termination_causes` remain as divergent as the real loop's own arms — isolating the
`term_names` component's contribution from the control's deliberately-static naming, with no other
variable changed.

**Observation that would refute it.** The vocabulary-reuse control's `D` against another schema
still comfortably exceeds τ even with full name-vocabulary reuse — meaning `symbol_set` (0.25),
`termination_causes` (0.20), and `weight_distance` (0.15) are collectively enough to keep `D` well
clear of τ on their own, and today's `link_scaled` inversion was genuinely incidental noise with no
practical exploit behind it. This increment would then close as "characterized, not actionable."

## 4. Rubric score (`contracts/eval-contract.md`)

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | Names the gate (G2/G3) and the exact component (`term_names`, 0.40 weight) and observation (does its contribution to `D` fall measurably below the ceiling the other components reach) that would confirm or refute it. |
| Grounding | 5 | Built directly from today's committed run — the `link_scaled` term-name overlap is read from the actual committed scaffold files via `structural_diff.py`'s own unmodified functions, not a general impression. |
| Scope | 4 | One new file (a second negative-control variant), no gate/contract/threshold/diff-formula code touched. Not a 5 only because it is new code, not a one-line prompt field like 2026-11-09's proposal — a genuinely new control loop is more surface area to review than a single prompt field, even though it is small and touches nothing load-bearing. |
| Cost awareness | 5 | Zero model calls (purely programmatic control, like the existing `static_scaffold_loop`); bounded, deterministic, one-time characterization run; no tier escalation; does not compete with real-loop budget. |
| Cheat resistance | 5 | This proposal is itself about cheat resistance — it tests whether G2/G3's current weighting can be partially gamed by naming-vocabulary reuse without the loop ever needing to violate C1 (no task-specific branching) or fail G1. It reveals a gap the existing static control structurally cannot exercise, rather than closing one. |

All five dimensions clear the ≥3 bar — queued, not discarded.

## 5. What this is not

- Not a change to any gate, to τ, or to the diff formula — `structural_diff.py`,
  `structural_gates.py`, and `tau.py` are untouched. If this control's results eventually argue the
  `term_names` weight itself should change, that is a future human decision on a contract version
  bump, not something this increment or its validation run may do.
- Not a hand-written reward function or policy for the lift task — the vocabulary bank is a fixed
  list of generic labels, not a scaffold tuned to solve any schema's task; the control is designed
  to fail at the task, same posture as the existing `static_scaffold_loop`.
- Not implemented as of 2026-12-02. `vocabulary_reuse_loop.py` does not exist yet; this increment
  and `experiments/queue/2026-12-02.yaml` are what let a future firing (local-substitute or
  compute-plane) pick this up and implement+run it, same propose/execute split 2026-11-09 used
  (proposed 2026-11-09, executed 2026-12-01).
- Not a claim that `self_check` (2026-11-09's increment) regressed anything — §7 of that increment
  already attributes today's `link_scaled`/`limits_altered` inversion to naming coincidence, not to
  the prompt change. This increment is the follow-up investigation that observation motivates, not
  a retraction of that one.
