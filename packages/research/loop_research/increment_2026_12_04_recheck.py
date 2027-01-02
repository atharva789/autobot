"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-04-symbol-anchored-term-naming.md
and its manifest, experiments/queue/2026-12-04.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). This is the "method" the queued manifest specifies: re-run `step7_run.py`'s four
G2 arms (dev-a baseline vs each of the four permutation mutants) now that `scaffold_loop.py`
enforces the increment's naming constraint (a reward term's/termination's `name` must end in the
leaf entity of its own `symbols[0]`), decompose `D` into the same four weighted components the
increment's motivating observation used (read-only against `structural_diff.py`'s own unmodified
functions -- no formula touched), and check the increment's pre-registered confirms_if/refutes_if
criteria against the result. Same single-dimension-at-a-time shape as
`increment_2026_11_09_recheck.py` and the 2026-12-02/2026-12-03 characterization pair.

tau is read from the already-committed step5 run log at runtime (tau.py's own module docstring:
deriving a second tau from a later run would be choosing a number to fit the test, not
calibration).

Usage:
    python -m packages.research.loop_research.increment_2026_12_04_recheck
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
_MOTIVATING_RUN = _RUNS_ROOT / "2026-12-02T14-17-59Z_step7_b77f5f" / "run.json"
_DOF_REMOVED_JOINT = "j_shoulder"  # dev-a specific; matches step7_run.py's/step5_run.py's choice
# Same G2 config step7_run.py uses, so today's numbers are comparable to the ones the increment's
# motivating table (its §1) was decomposed from -- changing seed/episodes/step_budget here would
# confound "did the naming constraint change this" with "did the config change this".
_CONFIG_G2 = ScaffoldLoopConfig(max_revisions=0, episodes_per_batch=4, step_budget=60, seed=11)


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


def _decompose(a, b) -> dict:
    """The four weighted components of D(a, b), read-only against structural_diff.py's own
    functions -- eval-contract.md's formula, not re-derived here. Jaccard distances are reported
    unweighted (0-1) so term_names can be compared directly against symbol_set, matching the
    increment's §1 table and its confirms_if/refutes_if criteria."""

    return {
        "term_names": round(jaccard_distance(term_names(a), term_names(b)), 4),
        "symbol_set": round(jaccard_distance(symbol_set(a), symbol_set(b)), 4),
        "termination_causes": round(jaccard_distance(termination_causes(a), termination_causes(b)), 4),
        "weight_distance": round(normalized_weight_distance(a, b), 4),
        "D": round(structural_diff(a, b), 4),
    }


def main() -> int:
    tau = _read_committed_tau()

    original_xml = DEV_A_SCHEMA.read_text()

    started = time.time()
    baseline_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=_CONFIG_G2)
    baseline_final = baseline_result.scaffolds[-1] if baseline_result.scaffolds else None

    aborted_arms: list[dict] = []
    if baseline_final is None:
        aborted_arms.append({"arm": "dev-a-g2-baseline", "status": baseline_result.status,
                              "detail": dict(baseline_result.cost)})

    mutant_results: dict[str, object] = {}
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
            mutant_results[permutation_class] = result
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

    # Increment 2026-12-04 section 3's pre-registered criteria, checked against what this run
    # actually produced -- not asserted, computed.
    if aborted_arms or len(decompositions) < len(PERMUTATION_CLASSES):
        outcome = "inconclusive"
        outcome_detail = (
            f"{len(aborted_arms)} arm(s) aborted before producing a scaffold; "
            "see aborted_arms for detail. Cannot evaluate confirms_if/refutes_if without all "
            "four permutation classes."
        )
    else:
        gaps = {cls: abs(d["term_names"] - d["symbol_set"]) for cls, d in decompositions.items()}
        max_gap = max(gaps.values())
        min_d_over_tau = min(d["D"] / tau for d in decompositions.values())
        converged = max_gap <= 0.1
        refuted_by_margin = min_d_over_tau < 3.0

        if refuted_by_margin:
            outcome = "refutes_if"
            outcome_detail = (
                f"D/tau fell under 3x on at least one class (min {min_d_over_tau:.2f}x) -- "
                "term_names' prior independence from symbol_set was load-bearing for G2's "
                "margin, not just added noise. Revert the naming constraint; this is the "
                "refutation path the increment's §3 pre-registered."
            )
        elif converged:
            outcome = "confirms_if"
            outcome_detail = (
                f"term_names now tracks symbol_set within {max_gap:.4f} (<=0.1) on every class, "
                f"and D still clears tau by a wide margin (min {min_d_over_tau:.2f}x tau) on "
                "every class. Matches the increment's §3 confirmation condition."
            )
        else:
            outcome = "inconclusive"
            outcome_detail = (
                f"Neither confirms_if nor refutes_if cleanly met: max |term_names - symbol_set| "
                f"gap is {max_gap:.4f} (not <=0.1) while min D/tau is {min_d_over_tau:.2f}x "
                "(not <3x). See decompositions for detail; neither pre-registered outcome fired."
            )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2026-12-04-recheck_{uuid.uuid4().hex[:6]}"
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
                "local claude-code/haiku substitute provider; direct CLI probing during this "
                "same session showed nonzero total_cost_usd per call (subscription billing), "
                "contradicting this field's longstanding \"no API spend\" note elsewhere in "
                "this repo's run logs -- flagged here and in routines/registry.md rather than "
                "silently carried forward; not re-measured precisely this run."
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
                "2026-12-04-symbol-anchored-term-naming.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-04.yaml",
            "motivating_run": str(_MOTIVATING_RUN),
            "tau": round(tau, 4),
            "tau_source": str(_TAU_SOURCE),
            "aborted_arms": aborted_arms,
            "g2_by_class": {
                g.detail["permutation"]: {"passed": g.passed, "structural_diff": g.score}
                for g in gates
            },
            "component_decomposition": decompositions,
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck of the naming-anchoring constraint only; dev-b and the "
                "G3 cross-body arm are unaffected by this change's test and are not re-run here "
                "(same scope as increment_2026_11_09_recheck.py)."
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
        print(f"G2[{cls}]: D={components['D']} "
              f"[term_names={components['term_names']} symbol_set={components['symbol_set']} "
              f"termination_causes={components['termination_causes']} "
              f"weight_distance={components['weight_distance']}]")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
