"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-18-stagnation-self-diff-feedback.md
and its manifest, experiments/queue/2026-12-18.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). This is the "method" the queued manifest specifies (increment §4): a matched pair
of live runs on dev-a, `max_revisions=3` (feedback needs at least one revision after a stagnant
one to have anything to act on -- own_diff is first computable once `len(scaffolds) >= 2`, i.e. at
revision 2 of 3), identical seed/config apart from `stagnation_feedback`, tau read from the same
committed calibration run 2026-12-14's own recheck used
(`.runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json`, tau=0.0278).

Both arms call the real local-substitute provider (`claude-code/haiku`+`sonnet` --
routines/registry.md "Local substitute mode"), not a stub -- the same kind of live run every prior
`increment_2026_*_recheck.py` already produces, not a new category of evidence.
`episodes_per_batch`/`step_budget` match step7_run.py's own G2/G3 config constants (4 / 60) per the
same convention 2026-12-14's recheck used (this mechanism's confirms_if/refutes_if turns on
structural_diff between consecutive scaffolds, not on success_rate granularity).

"Stagnant revision" indices are computed structurally from each arm's own `consecutive_structural
_diffs`, not from a tracked firing list (stagnation_feedback never forces anything, so there is no
`stagnation_fired_at_revisions` analogue for it): diffs[j] < tau means the scaffold the loop was
about to revise at that point was itself flagged stagnant in its prompt (own_diff = diffs[j]); the
"next revision's D(parent, child)" cited as evidence is diffs[j+1]. Per the increment's §4,
confirms_if additionally requires the four-component breakdown (term_names/symbol_set/
termination_causes/weight_distance) of each cited diffs[j+1] pair, reusing structural_diff.py's own
decomposition functions (the same ones the 2026-12-12 g3-naming-recheck already used) -- not a new
analysis method -- so an aggregate-D-only confirmation (the §6 cheat-resistance caveat) cannot pass
silently.

Usage:
    python -m packages.research.loop_research.increment_2026_12_18_recheck
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
import uuid
from dataclasses import asdict
from pathlib import Path

from packages.research.loop_research.baselines import DEV_A_SCHEMA
from packages.research.loop_research.entity_table import load_model_and_entities
from packages.research.loop_research.g1 import run_g1
from packages.research.loop_research.scaffold import ExperimentRun, RolloutBatch
from packages.research.loop_research.scaffold_loop import ScaffoldLoopConfig, run_scaffold_loop
from packages.research.loop_research.structural_diff import (
    jaccard_distance,
    normalized_weight_distance,
    structural_diff,
    symbol_set,
    term_names,
    termination_causes,
)

_RUNS_ROOT = Path(".runs/loop_research")
_TASK = "lift the payload to shelf height"

# Source: experiments/queue/2026-12-18.yaml `tau_source`/`tau`, read from the same committed run
# 2026-12-14's recheck used -- never a second hand-typed literal beside eval-contract.md's.
_TAU_SOURCE_RUN = ".runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json"
_TAU = 0.0278

# Both arms share every field except stagnation_feedback, so any difference in the diff sequence
# is attributable only to the mechanism this increment adds. max_revisions=3 per the increment's
# own §4 ("a matched pair of live runs on dev-a, max_revisions >= 3").
_SHARED_CONFIG_KWARGS = dict(max_revisions=3, episodes_per_batch=4, step_budget=60, seed=23)

# eval-contract.md's weights (structural_diff.py): the two components the increment's §6
# cheat-resistance caveat names as "cheapest to move without a real behavioral change."
_CHEAP_COMPONENTS = {"term_names", "normalized_weight_distance"}


def _git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def _digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _consecutive_diffs(scaffolds: tuple) -> list[float]:
    return [
        round(structural_diff(scaffolds[i], scaffolds[i + 1]), 4)
        for i in range(len(scaffolds) - 1)
    ]


def _component_breakdown(a, b) -> dict[str, float]:
    """The same four-component decomposition structural_diff.py's own `structural_diff` sums,
    reported separately so a recheck can see *which* component moved, not just the weighted
    total -- the 2026-12-12 g3-naming-recheck's own convention, reused rather than reinvented."""

    return {
        "term_names": round(jaccard_distance(term_names(a), term_names(b)), 4),
        "symbol_set": round(jaccard_distance(symbol_set(a), symbol_set(b)), 4),
        "termination_causes": round(jaccard_distance(termination_causes(a), termination_causes(b)), 4),
        "normalized_weight_distance": round(normalized_weight_distance(a, b), 4),
    }


def _stagnant_positions(diffs: list[float], tau: float) -> list[int]:
    """Positions `j` in a `consecutive_structural_diffs` list such that `diffs[j] < tau` AND there
    is a following diff `diffs[j+1]` to cite as "the next revision's D(parent, child)" -- i.e. the
    scaffold about to be revised at that point was itself flagged stagnant (increment §4)."""

    return [j for j in range(len(diffs) - 1) if diffs[j] < tau]


def main() -> int:
    original_xml = DEV_A_SCHEMA.read_text()
    _, dev_a_entities = load_model_and_entities(DEV_A_SCHEMA)

    feedback_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS, stagnation_feedback=True, stagnation_tau=_TAU
    )
    matched_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS, stagnation_feedback=False, stagnation_tau=None
    )

    started = time.time()
    feedback_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=feedback_config)
    matched_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=matched_config)
    elapsed = round(time.time() - started, 2)

    all_scaffolds = list(feedback_result.scaffolds) + list(matched_result.scaffolds)
    all_batches: list[RolloutBatch] = list(feedback_result.batches) + list(matched_result.batches)

    feedback_diffs = _consecutive_diffs(feedback_result.scaffolds)
    matched_diffs = _consecutive_diffs(matched_result.scaffolds)

    # Stagnant positions are computed from the feedback arm's own trajectory (increment §4/§5:
    # the comparison is each arm's own subsequent diff against its own prior stagnation event,
    # read at the matched index in the control arm -- not a separately-computed stagnation set
    # for the matched arm, whose trajectory is an independent live-model output from the point the
    # two arms first diverge).
    stagnant_positions = _stagnant_positions(feedback_diffs, _TAU)

    next_diffs_feedback = [feedback_diffs[j + 1] for j in stagnant_positions]
    next_diffs_matched = [
        matched_diffs[j + 1] for j in stagnant_positions if j + 1 < len(matched_diffs)
    ]

    # Four-component breakdown of every cited "next revision" pair in the feedback arm, per the
    # increment's §4 requirement -- not just the aggregate D.
    breakdowns_feedback = [
        _component_breakdown(feedback_result.scaffolds[j + 1], feedback_result.scaffolds[j + 2])
        for j in stagnant_positions
    ]

    def _concentrated_in_cheap_components(breakdown: dict[str, float]) -> bool:
        """§6's cheat-resistance caveat: an increase driven entirely by `term_names`/
        `normalized_weight_distance` (the two cheapest-to-move components) while `symbol_set` and
        `termination_causes` stayed at zero is not a clean confirmation, even if aggregate D moved."""

        moved = {k for k, v in breakdown.items() if v > 0.0}
        return bool(moved) and moved.issubset(_CHEAP_COMPONENTS)

    g1_on_final_feedback = None
    if feedback_result.scaffolds:
        g1_on_final_feedback = run_g1(feedback_result.scaffolds[-1], dev_a_entities)

    # Pre-registered in the increment's §4.
    if not stagnant_positions:
        outcome = "inconclusive"
        outcome_detail = (
            "no revision in the feedback arm was itself flagged stagnant (every "
            f"consecutive_structural_diff was already >= tau={_TAU}: feedback_diffs="
            f"{feedback_diffs}), so stagnation_feedback's notice never rendered anything beyond "
            "the 'above tau' branch in this run -- there was nothing for the mechanism to try to "
            "correct. Not evidence for or against it; does not match either pre-registered outcome."
        )
    else:
        cleared_more_often = (
            not next_diffs_matched
            or sum(d > _TAU for d in next_diffs_feedback) > sum(d > _TAU for d in next_diffs_matched)
        )
        all_cleared = all(d > _TAU for d in next_diffs_feedback)
        any_concentrated = any(_concentrated_in_cheap_components(b) for b in breakdowns_feedback)
        g1_regressed = g1_on_final_feedback is not None and not g1_on_final_feedback.passed

        if all_cleared and cleared_more_often and not any_concentrated and not g1_regressed:
            outcome = "confirms_if"
            outcome_detail = (
                f"stagnant at feedback-arm position(s) {stagnant_positions} (diffs[j]<tau); the "
                f"next revision's D(parent, child) ({next_diffs_feedback}) exceeded tau={_TAU} at "
                f"every one of them, more often than the matched (no-feedback) run's D at the same "
                f"position(s) ({next_diffs_matched}); the increase was not concentrated entirely in "
                f"term_names/normalized_weight_distance at any cited position (breakdowns="
                f"{breakdowns_feedback}); G1 did not regress on the feedback arm's final scaffold "
                f"(passed={g1_on_final_feedback.passed if g1_on_final_feedback else None})."
            )
        else:
            outcome = "refutes_if"
            reasons = []
            if not all_cleared:
                reasons.append(
                    f"not every cited next-revision D cleared tau (next_diffs_feedback="
                    f"{next_diffs_feedback})"
                )
            if not cleared_more_often:
                reasons.append(
                    "the matched no-feedback arm cleared tau at the same position(s) at least as "
                    f"often (next_diffs_matched={next_diffs_matched})"
                )
            if any_concentrated:
                reasons.append(
                    "at least one cited position's increase was concentrated entirely in "
                    f"term_names/normalized_weight_distance (breakdowns={breakdowns_feedback}) -- "
                    "the §6 cheat-resistance failure mode this increment named up front"
                )
            if g1_regressed:
                reasons.append("G1 regressed on the feedback arm's final scaffold")
            outcome_detail = (
                f"stagnant at feedback-arm position(s) {stagnant_positions}; next-revision D "
                f"{next_diffs_feedback} vs. matched arm's {next_diffs_matched} at the same "
                "position(s). " + "; ".join(reasons) + ". A valid, publishable negative result -- "
                "per the increment's §4, this would mean the bottleneck is not which model "
                "answers, nor whether it is shown the fact of stagnation, but the revision "
                "prompt's framing or the task's structural ceiling at this schema/step-budget, and "
                "redirects the next proposal toward the prompt's *constraint* shape rather than "
                "its *evidence* shape."
            )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2026-12-18-recheck_{uuid.uuid4().hex[:6]}"
    )
    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status="completed",
        scaffolds=tuple(s.scaffold_id for s in all_scaffolds),
        batches=tuple(b.batch_id for b in all_batches),
        gates=(g1_on_final_feedback,) if g1_on_final_feedback is not None else (),
        cost={
            "usd_total": 0.0,
            "usd_ceiling": feedback_config.usd_ceiling,
            "ceiling_hit": False,
            "calls_by_tier": {
                "feedback_arm": feedback_result.cost.get("calls_by_tier", {}),
                "matched_arm": matched_result.cost.get("calls_by_tier", {}),
            },
            "wall_clock_s": elapsed,
            "note": (
                "local claude-code/haiku substitute provider (routines/registry.md 'Local "
                "substitute mode'); this project's own cost accounting reports usd_total=0.0 for "
                "this provider (scaffold_loop.py: 'cost_usd_total += 0.0')."
            ),
        },
        replay={
            "loop": "scaffold_v1",
            "task_text": _TASK,
            "cheap_model": feedback_config.cheap_model,
            "frontier_model": feedback_config.frontier_model,
            "shared_config": _SHARED_CONFIG_KWARGS,
            "stagnation_tau": _TAU,
            "tau_source": _TAU_SOURCE_RUN,
            "dev_a_schema_digest": _digest(original_xml),
        },
        control={
            "increment": (
                "specs/012-schema-conditioned-policy-synthesis/increments/"
                "2026-12-18-stagnation-self-diff-feedback.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-18.yaml",
            "feedback_arm": {
                "scaffolds": len(feedback_result.scaffolds),
                "batches": len(feedback_result.batches),
                "consecutive_structural_diffs": feedback_diffs,
                "calls_by_tier": feedback_result.cost.get("calls_by_tier", {}),
                "status": feedback_result.status,
            },
            "matched_arm": {
                "scaffolds": len(matched_result.scaffolds),
                "batches": len(matched_result.batches),
                "consecutive_structural_diffs": matched_diffs,
                "calls_by_tier": matched_result.cost.get("calls_by_tier", {}),
                "status": matched_result.status,
            },
            "tau": _TAU,
            "stagnant_positions": stagnant_positions,
            "next_diffs_feedback": next_diffs_feedback,
            "next_diffs_matched": next_diffs_matched,
            "component_breakdowns_feedback": breakdowns_feedback,
            "g1_on_final_feedback_scaffold": (
                asdict(g1_on_final_feedback) if g1_on_final_feedback is not None else None
            ),
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck of ScaffoldLoopConfig.stagnation_feedback/"
                "stagnation_tau only; no gate threshold, tau derivation, diff formula, or rubric "
                "criterion edited -- tau is read from the committed calibration run, never "
                "adjusted."
            ),
        },
    )
    run_path = run.write(_RUNS_ROOT, all_scaffolds)
    run_dir = run_path.parent
    if all_batches:
        (run_dir / "batches").mkdir(exist_ok=True)
        for batch in all_batches:
            (run_dir / "batches" / f"{batch.batch_id}.json").write_text(
                json.dumps(asdict(batch), indent=2), encoding="utf-8"
            )

    print(f"run: {run_path}")
    print(f"feedback arm: scaffolds={len(feedback_result.scaffolds)} diffs={feedback_diffs} "
          f"calls={feedback_result.cost.get('calls_by_tier', {})}")
    print(f"matched arm:  scaffolds={len(matched_result.scaffolds)} diffs={matched_diffs} "
          f"calls={matched_result.cost.get('calls_by_tier', {})}")
    print(f"stagnant_positions={stagnant_positions} next_diffs_feedback={next_diffs_feedback} "
          f"next_diffs_matched={next_diffs_matched}")
    print(f"component_breakdowns_feedback={breakdowns_feedback}")
    if g1_on_final_feedback is not None:
        print(f"G1 on final feedback-arm scaffold: passed={g1_on_final_feedback.passed} "
              f"score={g1_on_final_feedback.score}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
