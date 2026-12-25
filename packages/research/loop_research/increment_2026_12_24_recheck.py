"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-24-saturation-prioritized-uncovered-nudge.md
and its manifest, experiments/queue/2026-12-24.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). This is the "method" the queued manifest specifies (increment §4): a matched pair
of live runs on dev-a, with `stagnation_feedback`/`stagnation_component_feedback`/
`show_uncovered_entities`/`stagnation_uncovered_nudge` all `True` on BOTH arms (this increment's
own mechanism has nothing to show otherwise -- it only ever extends `uncovered_nudge`'s own text),
differing only in `stagnation_uncovered_nudge_prioritize_saturated`; same `max_revisions=3`/
`episodes_per_batch=4`/`step_budget=60`/`seed=23` shape as 2026-12-22's own recheck for
comparability; tau read from the same committed calibration run every recheck since 2026-12-14 has
used (`.runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json`, tau=0.0278).

Both arms call the real local-substitute provider (`claude-code/haiku`+`sonnet` --
routines/registry.md "Local substitute mode"), not a stub -- the same kind of live run every prior
`increment_2026_*_recheck.py` already produces, not a new category of evidence.

Per the increment's §4/§5, this stacks a FOURTH precondition on top of 2026-12-22's already-three:
a position must be (a) stagnant (diff < tau), (b) `symbol_set`-flat, (c) have a non-empty uncovered
set, AND (d) have at least one uncovered *joint* that is also in that position's own
`batch.joint_saturation`. 2026-12-22's own live recheck found zero positions meeting even its three
-- this cannot find more, only fewer or the same.

confirms_if (increment §4): at a position `j` common to both arms' own stagnant-and-symbol_set-flat
positions, where the prioritized arm's own `uncovered["joint"]` at that position intersects that
position's own `batch.joint_saturation` keys (both read from the prioritized arm's own trajectory,
the one that actually produced the saturated-joint clause), the prioritized arm's revision-`j+2`
`symbol_set` references at least one of those saturated-and-uncovered joints (by parsed
`Symbol.entity`) that the matched (non-prioritized) arm's own revision-`j+2` does not.
refutes_if: every common, saturation-qualifying position fails that comparison.
inconclusive: no position is simultaneously (a)-(d) above -- mirrors every prior recheck's own
"inconclusive" branch for an unmet precondition, and the specific one §5 pre-registered as the
most likely outcome here.

Usage:
    python -m packages.research.loop_research.increment_2026_12_24_recheck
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
from packages.research.loop_research.scaffold_loop import (
    ScaffoldLoopConfig,
    _uncovered_entities,
    run_scaffold_loop,
)
from packages.research.loop_research.structural_diff import (
    jaccard_distance,
    normalized_weight_distance,
    structural_diff,
    symbol_set,
    term_names,
    termination_causes,
)
from packages.research.loop_research.symbols import SymbolSyntaxError, parse_symbol

_RUNS_ROOT = Path(".runs/loop_research")
_TASK = "lift the payload to shelf height"

# Source: experiments/queue/2026-12-24.yaml `tau_source`/`tau`, the same committed run every
# recheck since 2026-12-14 has used -- never a second hand-typed literal beside eval-contract.md's.
_TAU_SOURCE_RUN = ".runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json"
_TAU = 0.0278

# Both arms share every field except stagnation_uncovered_nudge_prioritize_saturated; both have the
# parent stagnation_uncovered_nudge=True (increment §4: "this increment's own mechanism has
# nothing to show otherwise"). Shape matches 2026-12-22's own recheck.
_SHARED_CONFIG_KWARGS = dict(max_revisions=3, episodes_per_batch=4, step_budget=60, seed=23)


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
    return {
        "term_names": round(jaccard_distance(term_names(a), term_names(b)), 4),
        "symbol_set": round(jaccard_distance(symbol_set(a), symbol_set(b)), 4),
        "termination_causes": round(jaccard_distance(termination_causes(a), termination_causes(b)), 4),
        "weight_distance": round(normalized_weight_distance(a, b), 4),
    }


def _stagnant_symbol_flat_positions(scaffolds: tuple, tau: float) -> list[int]:
    positions = []
    for j in range(len(scaffolds) - 2):
        diff = structural_diff(scaffolds[j], scaffolds[j + 1])
        if diff >= tau:
            continue
        breakdown = _component_breakdown(scaffolds[j], scaffolds[j + 1])
        if breakdown["symbol_set"] == 0.0:
            positions.append(j)
    return positions


def _entities_referenced(scaffold) -> set[str]:
    referenced: set[str] = set()
    for sym in symbol_set(scaffold):
        try:
            referenced.add(parse_symbol(sym).entity)
        except SymbolSyntaxError:
            continue
    return referenced


def main() -> int:
    original_xml = DEV_A_SCHEMA.read_text()
    _, dev_a_entities = load_model_and_entities(DEV_A_SCHEMA)

    prioritized_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS,
        stagnation_feedback=True,
        stagnation_tau=_TAU,
        stagnation_component_feedback=True,
        show_uncovered_entities=True,
        stagnation_uncovered_nudge=True,
        stagnation_uncovered_nudge_prioritize_saturated=True,
    )
    matched_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS,
        stagnation_feedback=True,
        stagnation_tau=_TAU,
        stagnation_component_feedback=True,
        show_uncovered_entities=True,
        stagnation_uncovered_nudge=True,
        stagnation_uncovered_nudge_prioritize_saturated=False,
    )

    started = time.time()
    prioritized_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=prioritized_config)
    matched_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=matched_config)
    elapsed = round(time.time() - started, 2)

    all_scaffolds = list(prioritized_result.scaffolds) + list(matched_result.scaffolds)
    all_batches: list[RolloutBatch] = list(prioritized_result.batches) + list(matched_result.batches)

    prioritized_diffs = _consecutive_diffs(prioritized_result.scaffolds)
    matched_diffs = _consecutive_diffs(matched_result.scaffolds)

    prioritized_positions = set(
        _stagnant_symbol_flat_positions(prioritized_result.scaffolds, _TAU)
    )
    matched_positions = set(_stagnant_symbol_flat_positions(matched_result.scaffolds, _TAU))
    common_positions = sorted(prioritized_positions & matched_positions)

    per_position_checks = []
    usable_positions: list[int] = []
    for j in common_positions:
        if j + 2 >= len(prioritized_result.scaffolds) or j + 2 >= len(matched_result.scaffolds):
            continue
        if j + 1 >= len(prioritized_result.batches):
            continue
        uncovered_at_j = _uncovered_entities(prioritized_result.scaffolds[j + 1], dev_a_entities)
        uncovered_joints = set(uncovered_at_j.get("joint", []))
        batch_at_j = prioritized_result.batches[j + 1]
        saturated_uncovered_joints = sorted(uncovered_joints & set(batch_at_j.joint_saturation))
        if not saturated_uncovered_joints:
            # Precondition (d) unmet at this position: stagnant and symbol_set-flat in both arms,
            # uncovered entities exist, but none of the uncovered joints saturated in this specific
            # rollout -- the exact gap the increment's own §5 names as the likely common case.
            continue
        usable_positions.append(j)

        prioritized_after = _entities_referenced(prioritized_result.scaffolds[j + 2])
        matched_after = _entities_referenced(matched_result.scaffolds[j + 2])

        prioritized_referenced_saturated = set(saturated_uncovered_joints) & prioritized_after
        matched_referenced_saturated = set(saturated_uncovered_joints) & matched_after
        confirming_joints = prioritized_referenced_saturated - matched_referenced_saturated

        per_position_checks.append(
            {
                "position": j,
                "uncovered_at_position": uncovered_at_j,
                "batch_joint_saturation_at_position": dict(batch_at_j.joint_saturation),
                "saturated_uncovered_joints": saturated_uncovered_joints,
                "prioritized_arm_referenced_saturated_joints": sorted(prioritized_referenced_saturated),
                "matched_arm_referenced_saturated_joints": sorted(matched_referenced_saturated),
                "confirming_joints": sorted(confirming_joints),
                "confirmed_at_this_position": bool(confirming_joints),
            }
        )

    g1_on_final_prioritized = None
    if prioritized_result.scaffolds:
        g1_on_final_prioritized = run_g1(prioritized_result.scaffolds[-1], dev_a_entities)
    g1_regressed = g1_on_final_prioritized is not None and not g1_on_final_prioritized.passed

    if not usable_positions:
        outcome = "inconclusive"
        outcome_detail = (
            "no position was simultaneously stagnant-and-symbol_set-flat in both arms' own "
            f"trajectories with a saturated-and-uncovered joint at that position "
            f"(prioritized_positions={sorted(prioritized_positions)}, "
            f"matched_positions={sorted(matched_positions)}, common={common_positions}) -- the "
            "fourth, stacked precondition named in the increment's own §5 was not met in this live "
            "run (2026-12-22's own recheck found zero common positions even on its three; this "
            "increment's fourth precondition can only narrow that window further). Not evidence "
            "for or against the mechanism; does not match either pre-registered outcome."
        )
    else:
        any_confirmed = any(c["confirmed_at_this_position"] for c in per_position_checks)
        if any_confirmed and not g1_regressed:
            outcome = "confirms_if"
            outcome_detail = (
                f"stagnant-and-symbol_set-flat at common position(s) {usable_positions} with a "
                "saturated-and-uncovered joint present; at least one of them shows the prioritized "
                "arm's next revision referencing that specific joint where the matched (non-"
                f"prioritized) arm's corresponding revision does not. "
                f"per_position_checks={per_position_checks}. G1 did not regress on the prioritized "
                f"arm's final scaffold (passed="
                f"{g1_on_final_prioritized.passed if g1_on_final_prioritized else None})."
            )
        else:
            outcome = "refutes_if"
            reasons = []
            if not any_confirmed:
                reasons.append(
                    "every usable common position shows the same mix of referenced saturated "
                    f"joints in both arms (per_position_checks={per_position_checks})"
                )
            if g1_regressed:
                reasons.append("G1 regressed on the prioritized arm's final scaffold")
            outcome_detail = (
                f"stagnant-and-symbol_set-flat at common position(s) {usable_positions} with a "
                "saturated-and-uncovered joint present; " + "; ".join(reasons) + ". A valid, "
                "publishable negative result -- per the increment's own §4, this would mean naming "
                "the specific rollout-observed joint produces no different pattern of reference "
                "than the plain unordered uncovered-entity list alone."
            )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2026-12-24-recheck_{uuid.uuid4().hex[:6]}"
    )
    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status="completed",
        scaffolds=tuple(s.scaffold_id for s in all_scaffolds),
        batches=tuple(b.batch_id for b in all_batches),
        gates=(g1_on_final_prioritized,) if g1_on_final_prioritized is not None else (),
        cost={
            "usd_total": 0.0,
            "usd_ceiling": prioritized_config.usd_ceiling,
            "ceiling_hit": False,
            "calls_by_tier": {
                "prioritized_arm": prioritized_result.cost.get("calls_by_tier", {}),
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
            "cheap_model": prioritized_config.cheap_model,
            "frontier_model": prioritized_config.frontier_model,
            "shared_config": _SHARED_CONFIG_KWARGS,
            "stagnation_tau": _TAU,
            "tau_source": _TAU_SOURCE_RUN,
            "dev_a_schema_digest": _digest(original_xml),
        },
        control={
            "increment": (
                "specs/012-schema-conditioned-policy-synthesis/increments/"
                "2026-12-24-saturation-prioritized-uncovered-nudge.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-24.yaml",
            "prioritized_arm": {
                "scaffolds": len(prioritized_result.scaffolds),
                "batches": len(prioritized_result.batches),
                "consecutive_structural_diffs": prioritized_diffs,
                "stagnant_symbol_flat_positions": sorted(prioritized_positions),
                "calls_by_tier": prioritized_result.cost.get("calls_by_tier", {}),
                "status": prioritized_result.status,
            },
            "matched_arm": {
                "scaffolds": len(matched_result.scaffolds),
                "batches": len(matched_result.batches),
                "consecutive_structural_diffs": matched_diffs,
                "stagnant_symbol_flat_positions": sorted(matched_positions),
                "calls_by_tier": matched_result.cost.get("calls_by_tier", {}),
                "status": matched_result.status,
            },
            "tau": _TAU,
            "common_stagnant_symbol_flat_positions": common_positions,
            "usable_positions": usable_positions,
            "per_position_checks": per_position_checks,
            "g1_on_final_prioritized_scaffold": (
                asdict(g1_on_final_prioritized) if g1_on_final_prioritized is not None else None
            ),
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck of "
                "ScaffoldLoopConfig.stagnation_uncovered_nudge_prioritize_saturated only "
                "(stagnation_feedback/stagnation_component_feedback/show_uncovered_entities/"
                "stagnation_uncovered_nudge all True on both arms); no gate threshold, tau "
                "derivation, diff formula, or rubric criterion edited -- tau is read from the "
                "committed calibration run, never adjusted."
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
    print(f"prioritized arm: scaffolds={len(prioritized_result.scaffolds)} diffs={prioritized_diffs} "
          f"stagnant_symbol_flat_positions={sorted(prioritized_positions)} "
          f"calls={prioritized_result.cost.get('calls_by_tier', {})}")
    print(f"matched arm:     scaffolds={len(matched_result.scaffolds)} diffs={matched_diffs} "
          f"stagnant_symbol_flat_positions={sorted(matched_positions)} "
          f"calls={matched_result.cost.get('calls_by_tier', {})}")
    print(f"common_positions={common_positions} usable_positions={usable_positions}")
    print(f"per_position_checks={per_position_checks}")
    if g1_on_final_prioritized is not None:
        print(f"G1 on final prioritized-arm scaffold: passed={g1_on_final_prioritized.passed} "
              f"score={g1_on_final_prioritized.score}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
