"""Validation run for increment 2026-11-09 (self_check parity on `_INITIAL_PROMPT`).

See specs/012-schema-conditioned-policy-synthesis/increments/2026-11-09-initial-prompt-self-check.md
and experiments/queue/2026-11-09.yaml for the proposal this script tests. That proposal targets the
G2 `dof_removed` arm's margin -- the narrowest of the four permutation classes in the most recent
full step-7 run -- and nothing else: no gate, tau, or diff-formula code changes.

This is a single-arm targeted re-run, same shape as `step7_dof_removed_recheck.py`, but anchored to
the specific baseline/tau the increment cites (2026-08-11T13-56-25Z_step7_9fc352, not the older
2026-08-09 run that script hardcodes), run *after* the self_check field was added to
scaffold_loop.py._INITIAL_PROMPT.

Usage:
    python -m packages.research.loop_research.increment_2026_11_09_recheck
"""

from __future__ import annotations

import json
import subprocess
import time
import uuid
from dataclasses import asdict
from pathlib import Path

from packages.research.loop_research.baselines import DEV_A_SCHEMA
from packages.research.loop_research.permutations import build_permutation
from packages.research.loop_research.scaffold import ExperimentRun, scaffold_from_dict
from packages.research.loop_research.scaffold_loop import ScaffoldLoopConfig, run_scaffold_loop
from packages.research.loop_research.structural_gates import run_g2

_RUNS_ROOT = Path(".runs/loop_research")
_BASELINE_RUN = _RUNS_ROOT / "2026-08-11T13-56-25Z_step7_9fc352"
_BASELINE_SCAFFOLD = _BASELINE_RUN / "scaffolds" / "sc_224871a5f061.json"
_TAU_RUN = _RUNS_ROOT / "2026-08-06T13-35-51Z_step5_e3a5ab" / "run.json"
_TASK = "lift the payload to shelf height"
_DOF_REMOVED_JOINT = "j_shoulder"
_PRIOR_D = 0.6357
_CONFIG_G2 = ScaffoldLoopConfig(max_revisions=0, episodes_per_batch=4, step_budget=60, seed=11)


def _git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def main() -> int:
    assert _BASELINE_SCAFFOLD.exists(), f"expected increment's cited baseline at {_BASELINE_SCAFFOLD}"
    assert _TAU_RUN.exists(), f"expected increment's cited tau source at {_TAU_RUN}"

    baseline = scaffold_from_dict(json.loads(_BASELINE_SCAFFOLD.read_text()))
    tau = float(json.loads(_TAU_RUN.read_text())["control"]["tau"])
    assert tau == 0.0278, f"tau source drifted from the increment's cited value: got {tau}"

    original_xml = DEV_A_SCHEMA.read_text()
    mutant_xml = build_permutation(original_xml, "dof_removed", joint_name=_DOF_REMOVED_JOINT)
    mutant_path = Path(".runs/loop_research/_scratch_increment_2026_11_09_recheck.xml")
    mutant_path.write_text(mutant_xml)
    try:
        started = time.time()
        result = run_scaffold_loop(mutant_path, _TASK, config=_CONFIG_G2)
        elapsed = round(time.time() - started, 2)
    finally:
        mutant_path.unlink(missing_ok=True)

    mutant_final = result.scaffolds[-1] if result.scaffolds else None

    gate = None
    if mutant_final is not None:
        gate = run_g2(
            baseline, mutant_final, permutation_class="dof_removed", tau=tau, deleted_joint=_DOF_REMOVED_JOINT
        )

    new_d = gate.score if gate is not None else None
    if new_d is None:
        outcome = "inconclusive"
    elif new_d > _PRIOR_D:
        outcome = "confirmed"
    else:
        outcome = "refuted"

    run_id = time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime()) + f"_increment-2026-11-09-recheck_{uuid.uuid4().hex[:6]}"
    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status=result.status,
        scaffolds=tuple(s.scaffold_id for s in result.scaffolds) + (baseline.scaffold_id,),
        batches=tuple(b.batch_id for b in result.batches),
        gates=(gate,) if gate is not None else (),
        cost={**result.cost, "wall_clock_s": elapsed},
        replay={
            "note": (
                "validation run for increment 2026-11-09 (self_check field added to "
                "_INITIAL_PROMPT); single dof_removed arm only, per the increment's own method"
            ),
            "increment": "specs/012-schema-conditioned-policy-synthesis/increments/2026-11-09-initial-prompt-self-check.md",
            "queue_manifest": "experiments/queue/2026-11-09.yaml",
            "baseline_run": str(_BASELINE_RUN / "run.json"),
            "baseline_scaffold": str(_BASELINE_SCAFFOLD),
            "prior_structural_diff": _PRIOR_D,
            "task_text": _TASK,
            "config": {
                "seed": _CONFIG_G2.seed,
                "max_revisions": _CONFIG_G2.max_revisions,
                "episodes_per_batch": _CONFIG_G2.episodes_per_batch,
                "step_budget": _CONFIG_G2.step_budget,
                "max_compile_retries": _CONFIG_G2.max_compile_retries,
            },
        },
        control={
            "note": (
                "single-arm targeted validation of the 2026-11-09 increment; the other five "
                "step-7 arms are unaffected by this prompt change's test and are not re-run here"
            ),
            "loop_status": result.status,
            "loop_cost": result.cost,
            "tau": tau,
            "tau_source": str(_TAU_RUN),
            "prior_structural_diff": _PRIOR_D,
            "new_structural_diff": new_d,
            "outcome": outcome,
        },
    )
    run_path = run.write(_RUNS_ROOT, list(result.scaffolds) + [baseline])
    run_dir = run_path.parent
    if result.batches:
        (run_dir / "batches").mkdir(exist_ok=True)
        for batch in result.batches:
            (run_dir / "batches" / f"{batch.batch_id}.json").write_text(
                json.dumps(asdict(batch), indent=2), encoding="utf-8"
            )

    print(f"run: {run_path}")
    print(f"loop status: {result.status}  (wall_clock_s={elapsed})")
    print(f"cost: {result.cost}")
    if gate is not None:
        print(f"G2 [dof_removed]: {'PASS' if gate.passed else 'FAIL'} (D={gate.score}, tau={gate.threshold})")
        print(f"prior D={_PRIOR_D} -> new D={new_d}  outcome={outcome}")
    else:
        print("G2 [dof_removed]: not scored -- no scaffold produced")
        print(f"outcome={outcome}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
