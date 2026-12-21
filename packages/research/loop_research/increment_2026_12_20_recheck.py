"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-20-component-targeted-stagnation-feedback.md
and its manifest, experiments/queue/2026-12-20.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). This is the "method" the queued manifest specifies (increment §4): a matched pair
of live runs on dev-a, `stagnation_feedback=True` on BOTH arms (this increment's mechanism has
nothing to show otherwise), differing only in `stagnation_component_feedback`; same
`max_revisions=3`/`episodes_per_batch=4`/`step_budget=60`/`seed=23` shape as 2026-12-18's own
recheck for comparability; tau read from the same committed calibration run 2026-12-14/2026-12-18's
own rechecks used (`.runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json`, tau=0.0278).

Both arms call the real local-substitute provider (`claude-code/haiku`+`sonnet` --
routines/registry.md "Local substitute mode"), not a stub -- the same kind of live run every prior
`increment_2026_*_recheck.py` already produces, not a new category of evidence.

"Stagnant revision" indices are computed from the component-feedback arm's own
`consecutive_structural_diffs` (increment §4: "at a revision index flagged stagnant in the
component-feedback arm's own trajectory"), not from the matched arm's -- the same convention
2026-12-18's recheck used for its own feedback arm. For each such index `j`, the "next revision"
compared is the four-component breakdown of `diffs[j+1]`'s own scaffold pair, computed in BOTH arms
at the same positional index `j` (the matched arm's own live trajectory, not a copy of the
component-feedback arm's).

confirms_if (increment §4, both legs required, at every cited stagnant position):
  1. symbol_set and/or termination_causes move by at least as much (absolute jaccard distance) in
     the component-feedback arm as in the matched arm at the same position, AND
  2. the ratio (symbol_set + termination_causes) / (term_names + weight_distance) is higher in the
     component-feedback arm than in the matched arm at the same position.
refutes_if: the component breakdown line does not change the distribution of which components
move, relative to the matched arm (i.e. condition 1 or 2 above fails at any cited position).
inconclusive: no revision in the component-feedback arm was itself flagged stagnant -- there was
nothing for the mechanism to act on in this particular live run (not evidence either way, mirrors
2026-12-18's recheck's own "inconclusive" branch for the identical situation).

Ratio edge case, decided here and named rather than hidden: when the "cheap" denominator
(term_names + weight_distance) is 0.0, a positive numerator reads as an unboundedly favorable ratio
(every component that moved was a "good" one) and a zero numerator reads as 0.0 (no movement at
all is not evidence of a better mix) -- the same zero-handling convention structural_diff.py itself
uses for jaccard_distance on two empty sets.

Usage:
    python -m packages.research.loop_research.increment_2026_12_20_recheck
"""

from __future__ import annotations

import hashlib
import json
import math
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

# Source: experiments/queue/2026-12-20.yaml `tau_source`/`tau`, the same committed run
# 2026-12-14's and 2026-12-18's rechecks used -- never a second hand-typed literal beside
# eval-contract.md's.
_TAU_SOURCE_RUN = ".runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json"
_TAU = 0.0278

# Both arms share every field except stagnation_component_feedback, so any difference in which
# components move is attributable only to the mechanism this increment adds. Shape matches
# 2026-12-18's own recheck (increment §4: "same max_revisions >= 3 ... seed shape ... for
# comparability").
_SHARED_CONFIG_KWARGS = dict(max_revisions=3, episodes_per_batch=4, step_budget=60, seed=23)

# The two components eval-contract.md's weights make cheapest to move without a real behavioral
# change (§6's cheat-resistance caveat, inherited from 2026-12-18's own).
_CHEAP = ("term_names", "weight_distance")
_REAL = ("symbol_set", "termination_causes")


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
    reused rather than reinvented (2026-12-12 g3-naming-recheck's convention, also used by
    2026-12-18's recheck)."""

    return {
        "term_names": round(jaccard_distance(term_names(a), term_names(b)), 4),
        "symbol_set": round(jaccard_distance(symbol_set(a), symbol_set(b)), 4),
        "termination_causes": round(jaccard_distance(termination_causes(a), termination_causes(b)), 4),
        "weight_distance": round(normalized_weight_distance(a, b), 4),
    }


def _real_to_cheap_ratio(breakdown: dict[str, float]) -> float:
    numerator = sum(breakdown[k] for k in _REAL)
    denominator = sum(breakdown[k] for k in _CHEAP)
    if denominator == 0.0:
        return math.inf if numerator > 0.0 else 0.0
    return numerator / denominator


def _stagnant_positions(diffs: list[float], tau: float) -> list[int]:
    """Positions `j` in a `consecutive_structural_diffs` list such that `diffs[j] < tau` AND there
    is a following diff `diffs[j+1]` to cite as "the next revision" (increment §4) -- i.e. the
    scaffold about to be revised at that point was itself flagged stagnant."""

    return [j for j in range(len(diffs) - 1) if diffs[j] < tau]


def main() -> int:
    original_xml = DEV_A_SCHEMA.read_text()
    _, dev_a_entities = load_model_and_entities(DEV_A_SCHEMA)

    component_feedback_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS,
        stagnation_feedback=True,
        stagnation_tau=_TAU,
        stagnation_component_feedback=True,
    )
    matched_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS,
        stagnation_feedback=True,
        stagnation_tau=_TAU,
        stagnation_component_feedback=False,
    )

    started = time.time()
    cf_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=component_feedback_config)
    matched_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=matched_config)
    elapsed = round(time.time() - started, 2)

    all_scaffolds = list(cf_result.scaffolds) + list(matched_result.scaffolds)
    all_batches: list[RolloutBatch] = list(cf_result.batches) + list(matched_result.batches)

    cf_diffs = _consecutive_diffs(cf_result.scaffolds)
    matched_diffs = _consecutive_diffs(matched_result.scaffolds)

    # Per increment §4: stagnant positions are read from the component-feedback arm's own
    # trajectory, not the matched arm's.
    stagnant_positions = _stagnant_positions(cf_diffs, _TAU)

    # Breakdown of the "next revision" pair, in BOTH arms, at the same positional index -- the
    # matched arm's own live trajectory, not a copy of the component-feedback arm's.
    cited_breakdowns_cf: list[dict[str, float]] = []
    cited_breakdowns_matched: list[dict[str, float]] = []
    usable_positions: list[int] = []
    for j in stagnant_positions:
        if j + 2 >= len(cf_result.scaffolds) or j + 2 >= len(matched_result.scaffolds):
            continue
        usable_positions.append(j)
        cited_breakdowns_cf.append(
            _component_breakdown(cf_result.scaffolds[j + 1], cf_result.scaffolds[j + 2])
        )
        cited_breakdowns_matched.append(
            _component_breakdown(matched_result.scaffolds[j + 1], matched_result.scaffolds[j + 2])
        )

    g1_on_final_cf = None
    if cf_result.scaffolds:
        g1_on_final_cf = run_g1(cf_result.scaffolds[-1], dev_a_entities)

    per_position_checks = []
    for j, bd_cf, bd_m in zip(usable_positions, cited_breakdowns_cf, cited_breakdowns_matched):
        cond1 = (bd_cf["symbol_set"] >= bd_m["symbol_set"]) or (
            bd_cf["termination_causes"] >= bd_m["termination_causes"]
        )
        ratio_cf = _real_to_cheap_ratio(bd_cf)
        ratio_m = _real_to_cheap_ratio(bd_m)
        cond2 = ratio_cf > ratio_m
        per_position_checks.append(
            {
                "position": j,
                "breakdown_component_feedback": bd_cf,
                "breakdown_matched": bd_m,
                "ratio_component_feedback": ratio_cf if math.isfinite(ratio_cf) else "inf",
                "ratio_matched": ratio_m if math.isfinite(ratio_m) else "inf",
                "condition_1_real_component_moved_at_least_as_much": cond1,
                "condition_2_ratio_higher": cond2,
                "both_conditions_met": cond1 and cond2,
            }
        )

    g1_regressed = g1_on_final_cf is not None and not g1_on_final_cf.passed

    if not usable_positions:
        outcome = "inconclusive"
        outcome_detail = (
            "no revision in the component-feedback arm was itself flagged stagnant with a usable "
            f"next-revision pair (cf_diffs={cf_diffs}), so stagnation_component_feedback's notice "
            "never rendered anything beyond the 'above tau' or 'every component moved' branch in "
            "this live run -- there was nothing for the mechanism to try to correct. Not evidence "
            "for or against it; does not match either pre-registered outcome."
        )
    else:
        all_met = all(c["both_conditions_met"] for c in per_position_checks)
        if all_met and not g1_regressed:
            outcome = "confirms_if"
            outcome_detail = (
                f"stagnant at component-feedback-arm position(s) {usable_positions} (cf_diffs[j]<tau); "
                "at every one of them, the next revision's real-component movement "
                "(symbol_set/termination_causes) was at least as large as the matched (no "
                "component-feedback) arm's at the same position, AND the real:cheap movement ratio "
                "was higher in the component-feedback arm. "
                f"per_position_checks={per_position_checks}. G1 did not regress on the "
                f"component-feedback arm's final scaffold (passed="
                f"{g1_on_final_cf.passed if g1_on_final_cf else None})."
            )
        else:
            outcome = "refutes_if"
            reasons = []
            if not all_met:
                failing = [c for c in per_position_checks if not c["both_conditions_met"]]
                reasons.append(
                    "at least one cited position did not satisfy both conditions "
                    f"(failing={failing})"
                )
            if g1_regressed:
                reasons.append("G1 regressed on the component-feedback arm's final scaffold")
            outcome_detail = (
                f"stagnant at component-feedback-arm position(s) {usable_positions}; "
                f"per_position_checks={per_position_checks}. " + "; ".join(reasons) + ". A valid, "
                "publishable negative result -- per the increment's §4, this would mean naming the "
                "flat component(s) explicitly produces no different mix of change than 2026-12-18's "
                "generic 'make it bigger' instruction alone, and the real bottleneck is most likely "
                "that the revision prompt never explains HOW to change a termination cause or "
                "symbol set, only THAT it should."
            )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2026-12-20-recheck_{uuid.uuid4().hex[:6]}"
    )
    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status="completed",
        scaffolds=tuple(s.scaffold_id for s in all_scaffolds),
        batches=tuple(b.batch_id for b in all_batches),
        gates=(g1_on_final_cf,) if g1_on_final_cf is not None else (),
        cost={
            "usd_total": 0.0,
            "usd_ceiling": component_feedback_config.usd_ceiling,
            "ceiling_hit": False,
            "calls_by_tier": {
                "component_feedback_arm": cf_result.cost.get("calls_by_tier", {}),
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
            "cheap_model": component_feedback_config.cheap_model,
            "frontier_model": component_feedback_config.frontier_model,
            "shared_config": _SHARED_CONFIG_KWARGS,
            "stagnation_tau": _TAU,
            "tau_source": _TAU_SOURCE_RUN,
            "dev_a_schema_digest": _digest(original_xml),
        },
        control={
            "increment": (
                "specs/012-schema-conditioned-policy-synthesis/increments/"
                "2026-12-20-component-targeted-stagnation-feedback.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-20.yaml",
            "component_feedback_arm": {
                "scaffolds": len(cf_result.scaffolds),
                "batches": len(cf_result.batches),
                "consecutive_structural_diffs": cf_diffs,
                "calls_by_tier": cf_result.cost.get("calls_by_tier", {}),
                "status": cf_result.status,
            },
            "matched_arm": {
                "scaffolds": len(matched_result.scaffolds),
                "batches": len(matched_result.batches),
                "consecutive_structural_diffs": matched_diffs,
                "calls_by_tier": matched_result.cost.get("calls_by_tier", {}),
                "status": matched_result.status,
            },
            "tau": _TAU,
            "stagnant_positions": usable_positions,
            "per_position_checks": per_position_checks,
            "g1_on_final_component_feedback_scaffold": (
                asdict(g1_on_final_cf) if g1_on_final_cf is not None else None
            ),
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck of ScaffoldLoopConfig.stagnation_component_feedback "
                "only (stagnation_feedback=True on both arms); no gate threshold, tau derivation, "
                "diff formula, or rubric criterion edited -- tau is read from the committed "
                "calibration run, never adjusted."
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
    print(f"component-feedback arm: scaffolds={len(cf_result.scaffolds)} diffs={cf_diffs} "
          f"calls={cf_result.cost.get('calls_by_tier', {})}")
    print(f"matched arm:            scaffolds={len(matched_result.scaffolds)} diffs={matched_diffs} "
          f"calls={matched_result.cost.get('calls_by_tier', {})}")
    print(f"stagnant_positions={usable_positions}")
    print(f"per_position_checks={per_position_checks}")
    if g1_on_final_cf is not None:
        print(f"G1 on final component-feedback-arm scaffold: passed={g1_on_final_cf.passed} "
              f"score={g1_on_final_cf.score}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
