"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-08-reward-term-name-collision-guard.md
and its manifest, experiments/queue/2026-12-08.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). This is the "method" the queued manifest specifies: re-run `step7_run.py`'s four
G2 arms (dev-a baseline vs each of the four permutation mutants) now that `scaffold_loop.py`
enforces `_check_name_uniqueness` (specs/012-.../increments/2026-12-08-...md §2), and check this
increment's pre-registered confirms_if/refutes_if against **2026-12-07's own committed run**,
read live from its `run.json`, never hand-copied.

Unlike 2026-12-04's and 2026-12-06's rechecks (which measured a |term_names - symbol_set| naming
gap), this increment makes no naming-format change -- it only prevents a specific corruption
*channel*. So what "unchanged within noise" means here is different: this script compares each
permutation class's own `D` value against 2026-12-07's committed `D` for that same class, not a
derived gap. The increment's own hypothesis (§3) is that this change moves nothing on any
already-run permutation class (0 collisions observed in every prior recheck) -- this run either
confirms that or finds a collision occurred, in which case it reports whether the existing
repair-retry path absorbed it.

`_NOISE_TOLERANCE` (0.05, in D's own [0, 1] units) is this run's own stated bar for "within noise",
the same kind of explicit judgment call 2026-12-06's recheck made for `_MATERIAL_IMPROVEMENT` --
stated here rather than left implicit, so a human reviewing this can see exactly what was applied.

tau is read from the already-committed step5 run log at runtime (tau.py's own module docstring:
deriving a second tau from a later run would be choosing a number to fit the test, not
calibration).

Usage:
    python -m packages.research.loop_research.increment_2026_12_08_recheck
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
_BASELINE_RECHECK = _RUNS_ROOT / "2026-12-07T14-28-58Z_increment-2026-12-06-recheck_8ef9db" / "run.json"
_DOF_REMOVED_JOINT = "j_shoulder"  # dev-a specific; matches step7_run.py's/every prior recheck's choice
# Same G2 config step7_run.py and every prior recheck use, so today's numbers are comparable to
# the ones being compared against -- changing seed/episodes/step_budget here would confound "did
# the collision guard change this" with "did the config change this".
_CONFIG_G2 = ScaffoldLoopConfig(max_revisions=0, episodes_per_batch=4, step_budget=60, seed=11)
_NOISE_TOLERANCE = 0.05  # see module docstring: this run's own stated bar for "within noise"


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


def _read_baseline_decomposition() -> dict[str, dict]:
    """2026-12-07's own committed per-class `D` decomposition, read live from its run.json --
    this is what this run's numbers are compared against, never hand-copied from the increment
    doc's prose or this module's own docstring."""

    if not _BASELINE_RECHECK.exists():
        raise FileNotFoundError(
            f"baseline recheck {_BASELINE_RECHECK} does not exist; cannot characterize against "
            "an uncommitted number (the one rule that matters)."
        )
    data = json.loads(_BASELINE_RECHECK.read_text(encoding="utf-8"))
    return data["control"]["component_decomposition"]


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
    baseline_decomp = _read_baseline_decomposition()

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

    # Increment 2026-12-08's §3 pre-registered observations, checked against what this run
    # actually produced and against 2026-12-07's committed D per class -- not asserted, computed.
    d_comparison: dict[str, dict] = {}
    if not aborted_arms and len(decompositions) == len(PERMUTATION_CLASSES):
        for cls, components in decompositions.items():
            today_d = components["D"]
            before_d = baseline_decomp.get(cls, {}).get("D")
            delta = None if before_d is None else round(today_d - before_d, 4)
            d_comparison[cls] = {
                "D_2026_12_07": before_d,
                "D_today": today_d,
                "delta": delta,
                "within_noise": delta is not None and abs(delta) <= _NOISE_TOLERANCE,
            }

    repair_rounds_total = total_calls.get("compile_repairs", 0)

    if aborted_arms and repair_rounds_total >= _CONFIG_G2.max_compile_retries:
        # A real collision (or any other _SCAFFOLD_COMPILE_ERRORS cause) occurred and the
        # existing repair-retry path did not absorb it within max_compile_retries -- exactly the
        # increment's §3 refutation condition.
        outcome = "refutes_if"
        outcome_detail = (
            f"{len(aborted_arms)} arm(s) aborted after exhausting "
            f"max_compile_retries={_CONFIG_G2.max_compile_retries} repair round(s) -- a compile "
            "failure (collision or otherwise) was not resolved within the existing retry budget. "
            "See aborted_arms for detail; this is increment 2026-12-08 §3's refutation condition."
        )
    elif aborted_arms:
        outcome = "inconclusive"
        outcome_detail = (
            f"{len(aborted_arms)} arm(s) aborted before producing a scaffold, for a reason other "
            "than compile-retry exhaustion (see detail) -- cannot evaluate confirms_if/refutes_if "
            "without all four permutation classes."
        )
    else:
        num_within_noise = sum(1 for c in d_comparison.values() if c["within_noise"])
        all_within_noise = num_within_noise == len(PERMUTATION_CLASSES)
        if all_within_noise:
            outcome = "confirms_if"
            outcome_detail = (
                f"All {len(PERMUTATION_CLASSES)}/4 classes' D moved by <= {_NOISE_TOLERANCE} "
                f"versus 2026-12-07's committed value (repair_rounds_total={repair_rounds_total}), "
                "matching this increment's §3 hypothesis that the guard is a correctness fix, not "
                "a result-moving one, on every permutation class run so far."
            )
        else:
            outcome = "inconclusive"
            outcome_detail = (
                f"Only {num_within_noise}/4 classes' D stayed within {_NOISE_TOLERANCE} of "
                f"2026-12-07's committed value (repair_rounds_total={repair_rounds_total}); see "
                "d_comparison for the per-class detail. Not the refutation condition (no arm "
                "aborted), but not a clean confirmation either."
            )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2026-12-08-recheck_{uuid.uuid4().hex[:6]}"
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
                "local claude-code/haiku substitute provider; no OpenAI spend "
                "(routines/registry.md 'Local substitute mode')."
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
                "2026-12-08-reward-term-name-collision-guard.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-08.yaml",
            "baseline_recheck": str(_BASELINE_RECHECK),
            "tau": round(tau, 4),
            "tau_source": str(_TAU_SOURCE),
            "aborted_arms": aborted_arms,
            "repair_rounds_total": repair_rounds_total,
            "max_compile_retries": _CONFIG_G2.max_compile_retries,
            "g2_by_class": {
                g.detail["permutation"]: {"passed": g.passed, "structural_diff": g.score}
                for g in gates
            },
            "component_decomposition": decompositions,
            "d_comparison": d_comparison,
            "noise_tolerance": _NOISE_TOLERANCE,
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck of the reward-term name-collision guard "
                "(_check_name_uniqueness) only; dev-b and the G3 cross-body arm are unaffected by "
                "this change's test and are not re-run here (same scope as every naming-increment "
                "recheck in this chain)."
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
        cmp_info = d_comparison.get(cls, {})
        print(f"G2[{cls}]: D={components['D']} D_2026_12_07={cmp_info.get('D_2026_12_07')} "
              f"delta={cmp_info.get('delta')} within_noise={cmp_info.get('within_noise')}")
    print(f"repair_rounds_total={repair_rounds_total}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
