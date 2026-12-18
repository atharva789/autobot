"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-12-g3-naming-vocabulary-recheck.md
and its manifest, experiments/queue/2026-12-12.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). This is the "method" the queued manifest specifies: re-run `step7_run.py`'s
existing G3 arm (`_CONFIG_G3`, unchanged) for `dev-a` and `dev-b`, decompose the resulting pair's
`structural_diff` into its four weighted components the same way `increment_2026_12_04_recheck.py`
did for G2, and check the increment's pre-registered confirms_if/refutes_if criteria -- whether
2026-12-06's closed-vocabulary reward-term naming produces a real `(role, leaf)` name collision
between the two structurally-unrelated dev schemas, given they share task-domain leaf entity names
(`payload`, `payload_center`, `grip_center`, `shelf_target`).

No change to `scaffold_loop.py`, `structural_diff.py`, `g1.py`, `tau.py`, or any contract file --
this only calls their existing, unmodified functions and records what comes back.

tau is read from the already-committed step5 run log at runtime (tau.py's own module docstring:
deriving a second tau from a later run would be choosing a number to fit the test, not
calibration) -- same source `increment_2026_12_04_recheck.py` and `step7_run.py` both use.

Usage:
    python -m packages.research.loop_research.g3_naming_recheck
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
import uuid
from dataclasses import asdict
from pathlib import Path

from packages.research.loop_research.baselines import DEV_A_SCHEMA, DEV_B_SCHEMA
from packages.research.loop_research.scaffold import ExperimentRun, RolloutBatch, TrainingScaffold
from packages.research.loop_research.scaffold_loop import ScaffoldLoopConfig, run_scaffold_loop
from packages.research.loop_research.structural_diff import (
    jaccard_distance,
    normalized_weight_distance,
    structural_diff,
    symbol_set,
    term_names,
    termination_causes,
)
from packages.research.loop_research.structural_gates import run_g3

_RUNS_ROOT = Path(".runs/loop_research")
_TASK = "lift the payload to shelf height"
_TAU_SOURCE = _RUNS_ROOT / "2026-08-06T13-35-51Z_step5_e3a5ab" / "run.json"
_BASELINE_RUN = _RUNS_ROOT / "2026-12-02T14-17-59Z_step7_b77f5f" / "run.json"
_BASELINE_D = 0.7896  # read from _BASELINE_RUN's gates.json by the 2026-12-12 increment; re-read below, not trusted from this literal alone
_NOISE_FLOOR = 0.19  # specs/.../increments/2026-12-08-reward-term-name-collision-guard.md
# Same G3 config step7_run.py uses, so today's numbers are comparable to the baseline this
# recheck is checked against -- changing seed/episodes/step_budget here would confound "did the
# shared-vocabulary risk materialize" with "did the config change".
_CONFIG_G3 = ScaffoldLoopConfig(max_revisions=1, episodes_per_batch=4, step_budget=60, seed=7)


def _git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def _digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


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


def _read_baseline_d() -> float:
    """The 0.7896 this recheck is compared against -- read from the committed run log, not the
    module-level literal above (which exists only as a human-readable cross-check)."""

    if not _BASELINE_RUN.exists():
        raise FileNotFoundError(f"baseline run {_BASELINE_RUN} does not exist.")
    data = json.loads(_BASELINE_RUN.read_text(encoding="utf-8"))
    for gate in data["gates"]:
        if gate["gate"] == "G3":
            return float(gate["score"])
    raise ValueError(f"{_BASELINE_RUN} has no G3 gate result")


def _decompose(a: TrainingScaffold, b: TrainingScaffold) -> dict:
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
    baseline_d = _read_baseline_d()

    started = time.time()
    dev_a_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=_CONFIG_G3)
    dev_b_result = run_scaffold_loop(DEV_B_SCHEMA, _TASK, config=_CONFIG_G3)
    elapsed = round(time.time() - started, 2)

    dev_a_final = dev_a_result.scaffolds[-1] if dev_a_result.scaffolds else None
    dev_b_final = dev_b_result.scaffolds[-1] if dev_b_result.scaffolds else None

    all_scaffolds = list(dev_a_result.scaffolds) + list(dev_b_result.scaffolds)
    all_batches: list[RolloutBatch] = list(dev_a_result.batches) + list(dev_b_result.batches)
    total_calls = {"cheap": 0, "frontier": 0}
    for result in (dev_a_result, dev_b_result):
        for tier, count in result.cost.get("calls_by_tier", {}).items():
            total_calls[tier] = total_calls.get(tier, 0) + count

    aborted_arms: list[dict] = []
    if dev_a_final is None:
        aborted_arms.append({"arm": "dev-a", "status": dev_a_result.status, "detail": dict(dev_a_result.cost)})
    if dev_b_final is None:
        aborted_arms.append({"arm": "dev-b", "status": dev_b_result.status, "detail": dict(dev_b_result.cost)})

    gate = None
    components: dict | None = None
    collision_names: list[str] = []
    dev_a_names: list[str] = []
    dev_b_names: list[str] = []
    outcome = "inconclusive"
    outcome_detail = "an arm aborted before producing a scaffold; see aborted_arms."

    if dev_a_final is not None and dev_b_final is not None:
        gate = run_g3(dev_a_final, dev_b_final, tau=tau)
        components = _decompose(dev_a_final, dev_b_final)
        dev_a_names = sorted(t.name for t in dev_a_final.reward_terms)
        dev_b_names = sorted(t.name for t in dev_b_final.reward_terms)
        collision_names = sorted(set(dev_a_names) & set(dev_b_names))

        # Increment 2026-12-12 §4's pre-registered criteria, checked against what this run
        # actually produced -- not asserted, computed.
        has_collision = bool(collision_names)
        d_drop_from_baseline = baseline_d - components["D"]
        within_noise_floor = abs(components["D"] - baseline_d) <= _NOISE_FLOOR

        if has_collision and d_drop_from_baseline > _NOISE_FLOOR:
            outcome = "confirms_if"
            outcome_detail = (
                f"Real (role, leaf) collision(s) {collision_names} between dev-a and dev-b's "
                f"reward-term names, and D={components['D']} sits {d_drop_from_baseline:.4f} "
                f"below the {baseline_d} baseline -- more than the {_NOISE_FLOOR} noise floor. "
                "The closed-vocabulary naming change depresses term_names between structurally "
                "unrelated robots, as §1 hypothesized."
            )
        elif not has_collision or within_noise_floor:
            outcome = "refutes_if"
            outcome_detail = (
                f"collision_names={collision_names}; D={components['D']} vs. baseline "
                f"{baseline_d} (diff {abs(components['D'] - baseline_d):.4f}, noise floor "
                f"{_NOISE_FLOOR}). "
                + (
                    "No (role, leaf) collision occurred despite shared leaf entity names."
                    if not has_collision
                    else "A collision occurred but D stayed within the documented noise floor "
                    "of the pre-naming-change baseline."
                )
            )
        else:
            outcome = "inconclusive"
            outcome_detail = (
                f"Neither confirms_if nor refutes_if cleanly met: collision_names={collision_names}, "
                f"D={components['D']} (baseline {baseline_d}, drop {d_drop_from_baseline:.4f}, "
                f"noise floor {_NOISE_FLOOR})."
            )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_g3-naming-recheck_{uuid.uuid4().hex[:6]}"
    )
    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status="completed" if not aborted_arms else "aborted_error",
        scaffolds=tuple(s.scaffold_id for s in all_scaffolds),
        batches=tuple(b.batch_id for b in all_batches),
        gates=(gate,) if gate is not None else (),
        cost={
            "usd_total": 0.0,
            "usd_ceiling": _CONFIG_G3.usd_ceiling,
            "ceiling_hit": False,
            "calls_by_tier": total_calls,
            "wall_clock_s": elapsed,
            "note": "local claude-code/haiku substitute provider; subscription auth, no metered API spend tracked here.",
        },
        replay={
            "loop": "scaffold_v1",
            "task_text": _TASK,
            "cheap_model": _CONFIG_G3.cheap_model,
            "frontier_model": _CONFIG_G3.frontier_model,
            "g3_config": {
                "seed": _CONFIG_G3.seed,
                "max_revisions": _CONFIG_G3.max_revisions,
                "episodes_per_batch": _CONFIG_G3.episodes_per_batch,
                "step_budget": _CONFIG_G3.step_budget,
            },
            "dev_a_schema_digest": _digest(DEV_A_SCHEMA),
            "dev_b_schema_digest": _digest(DEV_B_SCHEMA),
        },
        control={
            "increment": (
                "specs/012-schema-conditioned-policy-synthesis/increments/"
                "2026-12-12-g3-naming-vocabulary-recheck.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-12.yaml",
            "baseline_run": str(_BASELINE_RUN),
            "baseline_d": baseline_d,
            "noise_floor": _NOISE_FLOOR,
            "tau": round(tau, 4),
            "tau_source": str(_TAU_SOURCE),
            "aborted_arms": aborted_arms,
            "component_decomposition": components,
            "dev_a_reward_term_names": dev_a_names,
            "dev_b_reward_term_names": dev_b_names,
            "collision_names": collision_names,
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck: does 2026-12-06's closed-vocabulary reward-term "
                "naming collide across dev-a/dev-b given their shared task-domain leaf names. "
                "No gate/tau/rubric/diff-formula code touched; structural_diff.py's functions "
                "called read-only, unmodified."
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
    print(f"baseline_d={baseline_d} (from {_BASELINE_RUN})")
    if aborted_arms:
        print(f"aborted_arms: {aborted_arms}")
    if components is not None:
        print(f"G3[dev-a,dev-b]: D={components['D']} "
              f"[term_names={components['term_names']} symbol_set={components['symbol_set']} "
              f"termination_causes={components['termination_causes']} "
              f"weight_distance={components['weight_distance']}]")
        print(f"dev_a_reward_term_names={dev_a_names}")
        print(f"dev_b_reward_term_names={dev_b_names}")
        print(f"collision_names={collision_names}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
