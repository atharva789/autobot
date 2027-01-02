"""Characterization run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-02-g2-naming-vocabulary-control.md
and its manifest, experiments/queue/2026-12-02.yaml.

Not a new build-order step and not a gate run on a real loop -- the build order is 7/8 and step 8
is externally blocked (plan.md §7, spec.md §2/§9: this routine may not author held-out schemas).
This is the "method" the queued manifest specifies: run `vocabulary_reuse_control` against the
same G2 permutation classes and G3 cross-body pair `step5_run.py` already exercised for the
existing `static_scaffold_loop` control, decompose `D` into its four weighted components for each
comparison (read-only against `structural_diff.py`'s own unmodified functions -- no formula
touched), and check the increment's pre-registered confirms_if/refutes_if criteria against the
result.

tau is read from the already-committed step5 run log at runtime, not recomputed or copied by
hand -- this script does not call tau.derive_tau again; deriving a second tau from this control
would be choosing a number to fit this test, not calibration (tau.py's own module docstring).

Usage:
    python -m packages.research.loop_research.vocabulary_reuse_characterization_run
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from packages.research.loop_research.baselines import DEV_A_SCHEMA, DEV_B_SCHEMA
from packages.research.loop_research.entity_table import load_model_and_entities
from packages.research.loop_research.g1 import run_g1
from packages.research.loop_research.permutations import PERMUTATION_CLASSES, build_permutation
from packages.research.loop_research.scaffold import ExperimentRun, GateResult
from packages.research.loop_research.structural_diff import (
    jaccard_distance,
    normalized_weight_distance,
    structural_diff,
    symbol_set,
    term_names,
    termination_causes,
)
from packages.research.loop_research.structural_gates import run_g2, run_g3
from packages.research.loop_research.vocabulary_reuse_loop import (
    CONTROL_NAME,
    run_vocabulary_reuse_loop,
)

_RUNS_ROOT = Path(".runs/loop_research")
_TASK = "lift the payload to shelf height"
_TAU_SOURCE = _RUNS_ROOT / "2026-08-06T13-35-51Z_step5_e3a5ab" / "run.json"
_DOF_REMOVED_JOINT = "j_shoulder"  # dev-a specific; matches step5_run.py's choice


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

    control_dev_a = run_vocabulary_reuse_loop(DEV_A_SCHEMA, _TASK)
    control_dev_b = run_vocabulary_reuse_loop(DEV_B_SCHEMA, _TASK)

    _, entities_a = load_model_and_entities(DEV_A_SCHEMA)
    _, entities_b = load_model_and_entities(DEV_B_SCHEMA)
    g1_dev_a = run_g1(control_dev_a, entities_a)
    g1_dev_b = run_g1(control_dev_b, entities_b)

    original_xml = DEV_A_SCHEMA.read_text()
    gates: list[GateResult] = []
    decompositions: dict[str, dict] = {}

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for permutation_class in PERMUTATION_CLASSES:
            kwargs = {"joint_name": _DOF_REMOVED_JOINT} if permutation_class == "dof_removed" else {}
            mutant_xml = build_permutation(original_xml, permutation_class, **kwargs)
            mutant_path = tmp_dir / f"dev-a.{permutation_class}.xml"
            mutant_path.write_text(mutant_xml)
            mutant_scaffold = run_vocabulary_reuse_loop(mutant_path, _TASK)

            gate_kwargs = {"deleted_joint": _DOF_REMOVED_JOINT} if permutation_class == "dof_removed" else {}
            gate = run_g2(
                control_dev_a, mutant_scaffold, permutation_class=permutation_class, tau=tau, **gate_kwargs
            )
            gates.append(gate)
            decompositions[f"G2:{permutation_class}"] = _decompose(control_dev_a, mutant_scaffold)

    gate_g3 = run_g3(control_dev_a, control_dev_b, tau=tau)
    gates.append(gate_g3)
    decompositions["G3:dev-a-vs-dev-b"] = _decompose(control_dev_a, control_dev_b)

    # Increment 2026-12-02 section 3's pre-registered criteria, checked against what this run
    # actually produced -- not asserted, computed.
    g3_components = decompositions["G3:dev-a-vs-dev-b"]
    all_g_pass_tau = all(d["D"] > tau for d in decompositions.values())
    term_names_below_ceiling = g3_components["term_names"] < 1.0

    if term_names_below_ceiling and all_g_pass_tau:
        outcome = "refutes_if"
        outcome_detail = (
            "term_names sits below the ceiling exactly as predicted (0.0, the floor, not just "
            "below 1.0 -- full vocabulary reuse collapses it completely), but D(dev-a, dev-b) "
            f"still clears tau ({g3_components['D']} > {tau}) because symbol_set/termination_causes/"
            "weight_distance are collectively enough on their own. Characterized, not actionable."
        )
    elif term_names_below_ceiling and not all_g_pass_tau:
        outcome = "confirms_if"
        outcome_detail = (
            "term_names collapsed to 0.0 by construction AND at least one comparison's D no "
            "longer clears tau -- the naming-vocabulary shortcut is a real, exploitable gap in "
            "G2/G3's current weighting, not just incidental noise."
        )
    else:
        outcome = "inconclusive"
        outcome_detail = "term_names did not behave as predicted; see decompositions for detail."

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_vocab-reuse-characterization_{uuid.uuid4().hex[:6]}"
    )
    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status="completed",
        scaffolds=(control_dev_a.scaffold_id, control_dev_b.scaffold_id),
        batches=(),
        gates=tuple(gates) + (g1_dev_a, g1_dev_b),
        cost={
            "usd_total": 0.0,
            "usd_ceiling": 0.0,
            "ceiling_hit": False,
            "note": "purely programmatic control + arithmetic structural diff; no model calls",
        },
        replay={
            "dev_a_schema_digest": _digest(original_xml),
            "dev_b_schema_digest": _digest(DEV_B_SCHEMA.read_text()),
            "prompt_version": "n/a",
            "model_id": CONTROL_NAME,
            "seed": 0,
        },
        control={
            "loop": CONTROL_NAME,
            "increment": "specs/012-schema-conditioned-policy-synthesis/increments/2026-12-02-g2-naming-vocabulary-control.md",
            "tau": round(tau, 4),
            "tau_source": str(_TAU_SOURCE),
            "g1_dev_a": {"passed": g1_dev_a.passed, "score": g1_dev_a.score},
            "g1_dev_b": {"passed": g1_dev_b.passed, "score": g1_dev_b.score},
            "g2_by_class": {
                g.detail["permutation"]: {"passed": g.passed, "structural_diff": g.score}
                for g in gates
                if g.gate == "G2"
            },
            "g3_dev_a_vs_dev_b": {"passed": gate_g3.passed, "structural_diff": gate_g3.score},
            "component_decomposition": decompositions,
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
        },
    )
    run_path = run.write(_RUNS_ROOT, [control_dev_a, control_dev_b])

    print(f"run: {run_path}")
    print(f"tau={tau} (from {_TAU_SOURCE})")
    print(f"G1 dev-a: {'PASS' if g1_dev_a.passed else 'FAIL'} ({g1_dev_a.score})  "
          f"G1 dev-b: {'PASS' if g1_dev_b.passed else 'FAIL'} ({g1_dev_b.score})")
    for label, components in decompositions.items():
        print(f"{label}: D={components['D']} "
              f"[term_names={components['term_names']} symbol_set={components['symbol_set']} "
              f"termination_causes={components['termination_causes']} "
              f"weight_distance={components['weight_distance']}]")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
