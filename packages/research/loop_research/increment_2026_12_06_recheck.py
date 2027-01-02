"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-06-closed-vocabulary-reward-term-naming.md
and its manifest, experiments/queue/2026-12-06.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). This is the "method" the queued manifest specifies: re-run `step7_run.py`'s four
G2 arms (dev-a baseline vs each of the four permutation mutants) now that `scaffold_loop.py`
enforces the tightened closed-vocabulary reward-term naming rule (`name` must equal
`f"{role}__{leaf}"` exactly), decompose `D` into the same four weighted components
`increment_2026_12_04_recheck.py` used, and check this increment's pre-registered
confirms_if/refutes_if criteria -- narrowing versus **2026-12-05's own committed gaps**, read live
from that run's `run.json`, never hand-copied. Same single-dimension-at-a-time shape as
`increment_2026_11_09_recheck.py` and `increment_2026_12_04_recheck.py`.

tau is read from the already-committed step5 run log at runtime (tau.py's own module docstring:
deriving a second tau from a later run would be choosing a number to fit the test, not
calibration).

"Materially smaller," operationalized: this increment's §4 deliberately leaves the exact bar
undefined beyond "looser than 2026-12-04's ~0.1" -- this script treats a class as materially
narrowed only if its gap drops by at least `_MATERIAL_IMPROVEMENT` (0.05) versus 2026-12-05's own
value for that class, a judgment call this run states explicitly rather than leaving implicit so a
human reviewing the result can see exactly what bar was applied.

Usage:
    python -m packages.research.loop_research.increment_2026_12_06_recheck
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import time
import uuid
from dataclasses import asdict
from pathlib import Path

from packages.research.loop_research.baselines import DEV_A_SCHEMA
from packages.research.loop_research.permutations import PERMUTATION_CLASSES, build_permutation
from packages.research.loop_research.scaffold import ExperimentRun, GateResult, RolloutBatch
from packages.research.loop_research.scaffold_loop import ScaffoldLoopConfig, run_scaffold_loop
from packages.research.loop_research.structural_diff import (
    jaccard_distance,
    normalized_weight_distance,
    structural_diff,
    symbol_set,
    term_names,
    termination_causes,
)
from packages.research.loop_research.structural_gates import run_g2

_RUNS_ROOT = Path(".runs/loop_research")
_TASK = "lift the payload to shelf height"
_TAU_SOURCE = _RUNS_ROOT / "2026-08-06T13-35-51Z_step5_e3a5ab" / "run.json"
_BASELINE_RECHECK = _RUNS_ROOT / "2026-12-05T14-31-07Z_increment-2026-12-04-recheck_e3956a" / "run.json"
_DOF_REMOVED_JOINT = "j_shoulder"  # dev-a specific; matches step7_run.py's/step5_run.py's choice
# Same G2 config step7_run.py and both prior rechecks use, so today's numbers are comparable to
# the ones being compared against -- changing seed/episodes/step_budget here would confound "did
# the naming constraint change this" with "did the config change this".
_CONFIG_G2 = ScaffoldLoopConfig(max_revisions=0, episodes_per_batch=4, step_budget=60, seed=11)
_MATERIAL_IMPROVEMENT = 0.05  # see module docstring: this run's own stated bar for "materially"


def _git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def _digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_committed_tau() -> float:
    if not _TAU_SOURCE.exists():
        raise FileNotFoundError(
            f"tau source {_TAU_SOURCE} does not exist; cannot characterize against an "
            "uncommitted number (the one rule that matters)."
        )
    data = json.loads(_TAU_SOURCE.read_text(encoding="utf-8"))
    tau = data["control"]["tau"]
    if not isinstance(tau, (int, float)):
        raise ValueError(f"{_TAU_SOURCE} has no numeric control.tau field")
    return float(tau)


def _read_baseline_gaps() -> dict[str, float]:
    """2026-12-05's own committed |term_names - symbol_set| gap per permutation class, read live
    from its run.json -- this is the number this increment's confirms_if/refutes_if narrows
    against, never hand-copied from the increment doc's prose."""

    if not _BASELINE_RECHECK.exists():
        raise FileNotFoundError(
            f"baseline recheck {_BASELINE_RECHECK} does not exist; cannot measure narrowing "
            "against an uncommitted number (the one rule that matters)."
        )
    data = json.loads(_BASELINE_RECHECK.read_text(encoding="utf-8"))
    decomp = data["control"]["component_decomposition"]
    return {cls: abs(d["term_names"] - d["symbol_set"]) for cls, d in decomp.items()}


def _decompose(a, b) -> dict:
    """The four weighted components of D(a, b), read-only against structural_diff.py's own
    functions -- eval-contract.md's formula, not re-derived here."""

    return {
        "term_names": round(jaccard_distance(term_names(a), term_names(b)), 4),
        "symbol_set": round(jaccard_distance(symbol_set(a), symbol_set(b)), 4),
        "termination_causes": round(jaccard_distance(termination_causes(a), termination_causes(b)), 4),
        "weight_distance": round(normalized_weight_distance(a, b), 4),
        "D": round(structural_diff(a, b), 4),
    }


def main() -> int:
    tau = _read_committed_tau()
    baseline_gaps = _read_baseline_gaps()

    original_xml = DEV_A_SCHEMA.read_text()

    started = time.time()
    baseline_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=_CONFIG_G2)
    baseline_final = baseline_result.scaffolds[-1] if baseline_result.scaffolds else None

    aborted_arms: list[dict] = []
    if baseline_final is None:
        aborted_arms.append({"arm": "dev-a-g2-baseline", "status": baseline_result.status,
                              "detail": dict(baseline_result.cost)})

    decompositions: dict[str, dict] = {}
    gates: list[GateResult] = []
    all_scaffolds = list(baseline_result.scaffolds)
    all_batches: list[RolloutBatch] = list(baseline_result.batches)
    total_calls = {"cheap": 0, "frontier": 0}
    for tier, count in baseline_result.cost.get("calls_by_tier", {}).items():
        total_calls[tier] = total_calls.get(tier, 0) + count

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for permutation_class in PERMUTATION_CLASSES:
            kwargs = {"joint_name": _DOF_REMOVED_JOINT} if permutation_class == "dof_removed" else {}
            mutant_xml = build_permutation(original_xml, permutation_class, **kwargs)
            mutant_path = tmp_dir / f"dev-a.{permutation_class}.xml"
            mutant_path.write_text(mutant_xml)
            result = run_scaffold_loop(mutant_path, _TASK, config=_CONFIG_G2)
            all_scaffolds.extend(result.scaffolds)
            all_batches.extend(result.batches)
            for tier, count in result.cost.get("calls_by_tier", {}).items():
                total_calls[tier] = total_calls.get(tier, 0) + count

            mutant_final = result.scaffolds[-1] if result.scaffolds else None
            if mutant_final is None:
                aborted_arms.append({"arm": permutation_class, "status": result.status,
                                      "detail": dict(result.cost)})
                continue
            if baseline_final is None:
                continue

            gate_kwargs = {"deleted_joint": _DOF_REMOVED_JOINT} if permutation_class == "dof_removed" else {}
            gate = run_g2(
                baseline_final, mutant_final, permutation_class=permutation_class, tau=tau, **gate_kwargs
            )
            gates.append(gate)
            decompositions[permutation_class] = _decompose(baseline_final, mutant_final)

    elapsed = round(time.time() - started, 2)

    # Increment 2026-12-06's §4 pre-registered criteria, checked against what this run actually
    # produced and against 2026-12-05's committed gaps -- not asserted, computed.
    gap_comparison: dict[str, dict] = {}
    if not aborted_arms and len(decompositions) == len(PERMUTATION_CLASSES):
        for cls, components in decompositions.items():
            today_gap = round(abs(components["term_names"] - components["symbol_set"]), 4)
            before_gap = baseline_gaps.get(cls)
            improvement = None if before_gap is None else round(before_gap - today_gap, 4)
            gap_comparison[cls] = {
                "gap_2026_12_05": before_gap,
                "gap_today": today_gap,
                "improvement": improvement,
                "materially_narrower": improvement is not None and improvement >= _MATERIAL_IMPROVEMENT,
            }

    if aborted_arms or len(decompositions) < len(PERMUTATION_CLASSES):
        outcome = "inconclusive"
        outcome_detail = (
            f"{len(aborted_arms)} arm(s) aborted before producing a scaffold; "
            "see aborted_arms for detail. Cannot evaluate confirms_if/refutes_if without all "
            "four permutation classes."
        )
    else:
        min_d_over_tau = min(d["D"] / tau for d in decompositions.values())
        refuted_by_margin = min_d_over_tau < 3.0
        num_materially_narrower = sum(1 for g in gap_comparison.values() if g["materially_narrower"])
        no_narrowing_anywhere = all(
            g["improvement"] is not None and g["improvement"] <= 0 for g in gap_comparison.values()
        )

        if refuted_by_margin:
            outcome = "refutes_if"
            outcome_detail = (
                f"D/tau fell under 3x on at least one class (min {min_d_over_tau:.2f}x) -- the "
                "margin condition in this increment's §4 failed regardless of naming behavior. "
                "Revert the naming constraint; this is the refutation path the increment "
                "pre-registered."
            )
        elif no_narrowing_anywhere:
            outcome = "refutes_if"
            outcome_detail = (
                "The |term_names - symbol_set| gap did not narrow on any class versus "
                "2026-12-05's committed baseline -- a closed vocabulary does not help any more "
                "than suffix-only anchoring did; the volatility appears intrinsic to comparing "
                "two independently-sampled name sets, not a vocabulary-size problem. Matches "
                "this increment's §4 refutation condition and its §5 fallback."
            )
        elif num_materially_narrower >= 3:
            outcome = "confirms_if"
            outcome_detail = (
                f"The gap narrowed by >= {_MATERIAL_IMPROVEMENT} on {num_materially_narrower}/4 "
                f"classes versus 2026-12-05's baseline, and D still clears tau by >= 3x on every "
                f"class (min {min_d_over_tau:.2f}x). Matches this increment's §4 confirmation "
                "condition."
            )
        else:
            outcome = "inconclusive"
            outcome_detail = (
                f"Neither confirms_if nor refutes_if cleanly met: only {num_materially_narrower}/4 "
                f"classes narrowed by >= {_MATERIAL_IMPROVEMENT} (need >=3), while margin held "
                f"(min D/tau {min_d_over_tau:.2f}x) and at least one class did narrow. See "
                "gap_comparison for the per-class detail."
            )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2026-12-06-recheck_{uuid.uuid4().hex[:6]}"
    )
    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status="completed" if not aborted_arms else "aborted_error",
        scaffolds=tuple(s.scaffold_id for s in all_scaffolds),
        batches=tuple(b.batch_id for b in all_batches),
        gates=tuple(gates),
        cost={
            **{k: v for k, v in baseline_result.cost.items() if k not in ("calls_by_tier",)},
            "calls_by_tier": total_calls,
            "wall_clock_s": elapsed,
            "note": (
                "local claude-code/haiku substitute provider. 2026-12-05's run flagged that "
                "direct CLI probing showed nonzero total_cost_usd per call (subscription "
                "billing), contradicting this field's longstanding \"no API spend\" note "
                "elsewhere in this repo's run logs; not re-measured or corrected here either -- "
                "still a human/future-firing follow-up, carried forward rather than re-litigated."
            ),
        },
        replay={
            "loop": "scaffold_v1",
            "task_text": _TASK,
            "cheap_model": _CONFIG_G2.cheap_model,
            "frontier_model": _CONFIG_G2.frontier_model,
            "g2_config": {
                "seed": _CONFIG_G2.seed,
                "max_revisions": _CONFIG_G2.max_revisions,
                "episodes_per_batch": _CONFIG_G2.episodes_per_batch,
                "step_budget": _CONFIG_G2.step_budget,
            },
            "dev_a_schema_digest": _digest(original_xml),
        },
        control={
            "increment": (
                "specs/012-schema-conditioned-policy-synthesis/increments/"
                "2026-12-06-closed-vocabulary-reward-term-naming.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-06.yaml",
            "baseline_recheck": str(_BASELINE_RECHECK),
            "tau": round(tau, 4),
            "tau_source": str(_TAU_SOURCE),
            "aborted_arms": aborted_arms,
            "repair_rounds_total": total_calls.get("compile_repairs", 0),
            "max_compile_retries": _CONFIG_G2.max_compile_retries,
            "g2_by_class": {
                g.detail["permutation"]: {"passed": g.passed, "structural_diff": g.score}
                for g in gates
            },
            "component_decomposition": decompositions,
            "gap_comparison": gap_comparison,
            "material_improvement_threshold": _MATERIAL_IMPROVEMENT,
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck of the closed-vocabulary reward-term naming constraint "
                "only; dev-b and the G3 cross-body arm are unaffected by this change's test and "
                "are not re-run here (same scope as increment_2026_12_04_recheck.py)."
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
    print(f"tau={tau} (from {_TAU_SOURCE})")
    if aborted_arms:
        print(f"aborted_arms: {aborted_arms}")
    for cls, components in decompositions.items():
        gap_info = gap_comparison.get(cls, {})
        print(f"G2[{cls}]: D={components['D']} "
              f"[term_names={components['term_names']} symbol_set={components['symbol_set']} "
              f"termination_causes={components['termination_causes']} "
              f"weight_distance={components['weight_distance']}] "
              f"gap_today={gap_info.get('gap_today')} gap_2026_12_05={gap_info.get('gap_2026_12_05')} "
              f"improvement={gap_info.get('improvement')}")
    print(f"repair_rounds_total={total_calls.get('compile_repairs', 0)}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
