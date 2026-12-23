"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-22-uncovered-entity-nudge.md
and its manifest, experiments/queue/2026-12-22.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). This is the "method" the queued manifest specifies (increment §4): a matched pair
of live runs on dev-a, `stagnation_feedback=True` and `stagnation_component_feedback=True` on
BOTH arms (this increment's mechanism has nothing to show otherwise), with
`show_uncovered_entities=True` on both arms too -- so the only prompt difference between the two
arms is the nudge clause itself, never the pre-existing (2026-12-16) `uncovered_entities_line` --
differing only in `stagnation_uncovered_nudge`; same `max_revisions=3`/`episodes_per_batch=4`/
`step_budget=60`/`seed=23` shape as 2026-12-20's own recheck for comparability; tau read from the
same committed calibration run every recheck since 2026-12-14 has used
(`.runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json`, tau=0.0278).

Both arms call the real local-substitute provider (`claude-code/haiku`+`sonnet` --
routines/registry.md "Local substitute mode"), not a stub -- the same kind of live run every prior
`increment_2026_*_recheck.py` already produces, not a new category of evidence.

Per the increment's §4, "a revision where symbol_set is flagged flat in both arms' own
trajectories" is a precondition, not guaranteed -- the two arms can diverge as soon as their
prompts first differ (the nudge clause only ever renders starting at the first stagnant,
symbol_set-flat, coverage-incomplete revision), so a *same-index* match between the two arms'
independently-computed stagnant/flat positions is checked directly rather than assumed, mirroring
every prior recheck's own precondition handling. "Stagnant, symbol_set-flat" at position `j` means
`diffs[j] < tau` and that pair's own four-component breakdown has `symbol_set == 0.0` -- reusing
`structural_diff.py`'s own decomposition functions (the 2026-12-12 g3-naming-recheck's convention,
also used by 2026-12-18's and 2026-12-20's rechecks), not a new analysis method. The "next
revision" cited at position `j` is the pair `(scaffolds[j+1], scaffolds[j+2])`, matching
`run_scaffold_loop`'s own loop shape: `own_diff` computed when building revision `j+2`'s prompt is
`structural_diff(scaffolds[j], scaffolds[j+1])` == `diffs[j]`.

confirms_if (increment §4): at a position `j` common to both arms' own stagnant-and-symbol_set-flat
positions, where the nudge arm's own `uncovered` dict at that position (computed exactly as
`scaffold_loop._uncovered_entities` would for the live prompt, read-only, not re-derived) is
non-empty, the nudge arm's revision-`j+2` `symbol_set` references at least one entity (by parsed
`Symbol.entity`, not the raw symbol string) that is in that `uncovered` dict AND that the matched
(nudge-off) arm's own revision-`j+2` does not reference.
refutes_if: every common qualifying position fails that comparison -- both arms' next-revision
`symbol_set` draws from the same mix of already- and newly-referenced entities regardless of the
nudge.
inconclusive: no position is both (a) stagnant-and-symbol_set-flat in both arms' own trajectories
at the same index and (b) has a non-empty `uncovered` dict at that position -- mirrors every prior
recheck's own "inconclusive" branch for an unmet precondition (increment §5's own named risk: three
stacked preconditions, harder to hit live than 2026-12-20's single one).

Usage:
    python -m packages.research.loop_research.increment_2026_12_22_recheck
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

# Source: experiments/queue/2026-12-22.yaml `tau_source`/`tau`, the same committed run every
# recheck since 2026-12-14 has used -- never a second hand-typed literal beside eval-contract.md's.
_TAU_SOURCE_RUN = ".runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json"
_TAU = 0.0278

# Both arms share every field except stagnation_uncovered_nudge, so any difference in which
# entities get referenced is attributable only to the mechanism this increment adds. Shape matches
# 2026-12-20's own recheck (increment §4: "same max_revisions >= 3 ... seed shape ... for
# comparability").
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
    """The same four-component decomposition structural_diff.py's own `structural_diff` sums,
    reused rather than reinvented (2026-12-12 g3-naming-recheck's convention, also used by
    2026-12-18's and 2026-12-20's rechecks)."""

    return {
        "term_names": round(jaccard_distance(term_names(a), term_names(b)), 4),
        "symbol_set": round(jaccard_distance(symbol_set(a), symbol_set(b)), 4),
        "termination_causes": round(jaccard_distance(termination_causes(a), termination_causes(b)), 4),
        "weight_distance": round(normalized_weight_distance(a, b), 4),
    }


def _stagnant_symbol_flat_positions(scaffolds: tuple, tau: float) -> list[int]:
    """Positions `j` such that `diffs[j] < tau` AND that pair's own `symbol_set` component is
    exactly 0.0 (increment §4's precondition), with a following pair `(scaffolds[j+1],
    scaffolds[j+2])` to cite as "the next revision"."""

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
    """Entity names (not raw symbol strings) referenced by a scaffold's own `symbol_set` --
    `symbol_set` is a union of raw symbol text; this parses each one via `symbols.parse_symbol`
    (the same parser `_uncovered_entities` itself uses) to compare at the entity level, since two
    different symbol strings can name the same entity (e.g. different attribute paths on one
    site)."""

    referenced: set[str] = set()
    for sym in symbol_set(scaffold):
        try:
            referenced.add(parse_symbol(sym).entity)
        except SymbolSyntaxError:
            continue
    return referenced


def _uncovered_entity_names(uncovered: dict[str, list[str]]) -> set[str]:
    return {name for names in uncovered.values() for name in names}


def main() -> int:
    original_xml = DEV_A_SCHEMA.read_text()
    _, dev_a_entities = load_model_and_entities(DEV_A_SCHEMA)

    nudge_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS,
        stagnation_feedback=True,
        stagnation_tau=_TAU,
        stagnation_component_feedback=True,
        show_uncovered_entities=True,
        stagnation_uncovered_nudge=True,
    )
    matched_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS,
        stagnation_feedback=True,
        stagnation_tau=_TAU,
        stagnation_component_feedback=True,
        show_uncovered_entities=True,
        stagnation_uncovered_nudge=False,
    )

    started = time.time()
    nudge_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=nudge_config)
    matched_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=matched_config)
    elapsed = round(time.time() - started, 2)

    all_scaffolds = list(nudge_result.scaffolds) + list(matched_result.scaffolds)
    all_batches: list[RolloutBatch] = list(nudge_result.batches) + list(matched_result.batches)

    nudge_diffs = _consecutive_diffs(nudge_result.scaffolds)
    matched_diffs = _consecutive_diffs(matched_result.scaffolds)

    nudge_positions = set(_stagnant_symbol_flat_positions(nudge_result.scaffolds, _TAU))
    matched_positions = set(_stagnant_symbol_flat_positions(matched_result.scaffolds, _TAU))
    common_positions = sorted(nudge_positions & matched_positions)

    per_position_checks = []
    usable_positions: list[int] = []
    for j in common_positions:
        if j + 2 >= len(nudge_result.scaffolds) or j + 2 >= len(matched_result.scaffolds):
            continue
        uncovered_at_j = _uncovered_entities(nudge_result.scaffolds[j + 1], dev_a_entities)
        uncovered_names = _uncovered_entity_names(uncovered_at_j)
        if not uncovered_names:
            # Precondition (c) of the increment's own §5 unmet at this position: a scaffold with
            # full coverage already has nothing for the nudge to point at, so this position cannot
            # distinguish the two arms even though it is structurally eligible otherwise.
            continue
        usable_positions.append(j)

        nudge_before = _entities_referenced(nudge_result.scaffolds[j + 1])
        nudge_after = _entities_referenced(nudge_result.scaffolds[j + 2])
        matched_before = _entities_referenced(matched_result.scaffolds[j + 1])
        matched_after = _entities_referenced(matched_result.scaffolds[j + 2])

        nudge_new_from_uncovered = (nudge_after - nudge_before) & uncovered_names
        matched_new_from_uncovered = (matched_after - matched_before) & uncovered_names
        confirming_entities = nudge_new_from_uncovered - matched_new_from_uncovered

        per_position_checks.append(
            {
                "position": j,
                "uncovered_at_position": uncovered_at_j,
                "nudge_arm_newly_referenced_from_uncovered": sorted(nudge_new_from_uncovered),
                "matched_arm_newly_referenced_from_uncovered": sorted(matched_new_from_uncovered),
                "confirming_entities": sorted(confirming_entities),
                "confirmed_at_this_position": bool(confirming_entities),
            }
        )

    g1_on_final_nudge = None
    if nudge_result.scaffolds:
        g1_on_final_nudge = run_g1(nudge_result.scaffolds[-1], dev_a_entities)
    g1_regressed = g1_on_final_nudge is not None and not g1_on_final_nudge.passed

    if not usable_positions:
        outcome = "inconclusive"
        outcome_detail = (
            "no position was simultaneously stagnant-and-symbol_set-flat in both arms' own "
            f"trajectories (nudge_positions={sorted(nudge_positions)}, "
            f"matched_positions={sorted(matched_positions)}, common={common_positions}) with a "
            "non-empty uncovered set at that position -- the three stacked preconditions named in "
            "the increment's own §5 were not jointly met in this live run. Not evidence for or "
            "against the mechanism; does not match either pre-registered outcome."
        )
    else:
        any_confirmed = any(c["confirmed_at_this_position"] for c in per_position_checks)
        if any_confirmed and not g1_regressed:
            outcome = "confirms_if"
            outcome_detail = (
                f"stagnant-and-symbol_set-flat at common position(s) {usable_positions} with a "
                "non-empty uncovered set; at least one of them shows the nudge arm's next revision "
                "referencing an uncovered entity the matched (nudge-off) arm's corresponding "
                f"revision does not. per_position_checks={per_position_checks}. G1 did not regress "
                f"on the nudge arm's final scaffold (passed="
                f"{g1_on_final_nudge.passed if g1_on_final_nudge else None})."
            )
        else:
            outcome = "refutes_if"
            reasons = []
            if not any_confirmed:
                reasons.append(
                    "every usable common position shows the same mix of newly-referenced "
                    f"entities in both arms (per_position_checks={per_position_checks})"
                )
            if g1_regressed:
                reasons.append("G1 regressed on the nudge arm's final scaffold")
            outcome_detail = (
                f"stagnant-and-symbol_set-flat at common position(s) {usable_positions}; "
                + "; ".join(reasons) + ". A valid, publishable negative result -- per the "
                "increment's own §4, this would mean naming the specific uncovered entities "
                "produces no different pattern of reference than the generic 'change which "
                "entities you reference' instruction alone, i.e. the model was never short of a "
                "concrete target and the real bottleneck (if any) is permission or motivation to "
                "reference an uncovered entity, not information about which ones exist."
            )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2026-12-22-recheck_{uuid.uuid4().hex[:6]}"
    )
    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status="completed",
        scaffolds=tuple(s.scaffold_id for s in all_scaffolds),
        batches=tuple(b.batch_id for b in all_batches),
        gates=(g1_on_final_nudge,) if g1_on_final_nudge is not None else (),
        cost={
            "usd_total": 0.0,
            "usd_ceiling": nudge_config.usd_ceiling,
            "ceiling_hit": False,
            "calls_by_tier": {
                "uncovered_nudge_arm": nudge_result.cost.get("calls_by_tier", {}),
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
            "cheap_model": nudge_config.cheap_model,
            "frontier_model": nudge_config.frontier_model,
            "shared_config": _SHARED_CONFIG_KWARGS,
            "stagnation_tau": _TAU,
            "tau_source": _TAU_SOURCE_RUN,
            "dev_a_schema_digest": _digest(original_xml),
        },
        control={
            "increment": (
                "specs/012-schema-conditioned-policy-synthesis/increments/"
                "2026-12-22-uncovered-entity-nudge.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-22.yaml",
            "uncovered_nudge_arm": {
                "scaffolds": len(nudge_result.scaffolds),
                "batches": len(nudge_result.batches),
                "consecutive_structural_diffs": nudge_diffs,
                "stagnant_symbol_flat_positions": sorted(nudge_positions),
                "calls_by_tier": nudge_result.cost.get("calls_by_tier", {}),
                "status": nudge_result.status,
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
            "g1_on_final_uncovered_nudge_scaffold": (
                asdict(g1_on_final_nudge) if g1_on_final_nudge is not None else None
            ),
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck of ScaffoldLoopConfig.stagnation_uncovered_nudge only "
                "(stagnation_feedback=True, stagnation_component_feedback=True, "
                "show_uncovered_entities=True on both arms); no gate threshold, tau derivation, "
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
    print(f"uncovered-nudge arm: scaffolds={len(nudge_result.scaffolds)} diffs={nudge_diffs} "
          f"stagnant_symbol_flat_positions={sorted(nudge_positions)} "
          f"calls={nudge_result.cost.get('calls_by_tier', {})}")
    print(f"matched arm:         scaffolds={len(matched_result.scaffolds)} diffs={matched_diffs} "
          f"stagnant_symbol_flat_positions={sorted(matched_positions)} "
          f"calls={matched_result.cost.get('calls_by_tier', {})}")
    print(f"common_positions={common_positions} usable_positions={usable_positions}")
    print(f"per_position_checks={per_position_checks}")
    if g1_on_final_nudge is not None:
        print(f"G1 on final uncovered-nudge-arm scaffold: passed={g1_on_final_nudge.passed} "
              f"score={g1_on_final_nudge.score}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
