"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-10-evidence-based-revision-stop.md
and its manifest, experiments/queue/2026-12-10.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). This is the "method" the queued manifest specifies: run dev-a with
`max_revisions` raised above 1 for the first time in this chain (the increment's own point --
every prior committed or live-run script sets it to 0 or 1) and `success_stop_threshold` set,
compared against an otherwise-identical matched run with the threshold left at `None`.

Per the increment's own §5 honest caveat, `episodes_per_batch` is raised for this script
specifically (not for `_CONFIG_G2`/`_CONFIG_G3`, which stay exactly as `step7_run.py` committed
them so historical gate results stay comparable) -- 4 episodes makes `success_rate` take only
values in {0, 0.25, 0.5, 0.75, 1.0}, too coarse to mean anything near a 0.95 threshold.

Usage:
    python -m packages.research.loop_research.increment_2026_12_10_recheck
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

_RUNS_ROOT = Path(".runs/loop_research")
_TASK = "lift the payload to shelf height"

# Both arms share every field except success_stop_threshold, so any difference in call count or
# scaffold count is attributable only to the mechanism this increment adds. episodes_per_batch=20
# (vs. the 4 every G2/G3 config in this chain uses) exists only to make success_rate a less coarse
# signal for this recheck, per the increment's own §5 caveat -- it is not a change to any
# gate-governed config.
_SUCCESS_STOP_THRESHOLD = 0.95
_SHARED_CONFIG_KWARGS = dict(max_revisions=4, episodes_per_batch=20, step_budget=60, seed=13)


def _git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def _digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _calls_total(calls_by_tier: dict) -> int:
    return sum(v for k, v in calls_by_tier.items() if k in ("cheap", "frontier"))


def main() -> int:
    original_xml = DEV_A_SCHEMA.read_text()
    _, dev_a_entities = load_model_and_entities(DEV_A_SCHEMA)

    stopping_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS, success_stop_threshold=_SUCCESS_STOP_THRESHOLD
    )
    matched_config = ScaffoldLoopConfig(**_SHARED_CONFIG_KWARGS, success_stop_threshold=None)

    started = time.time()
    stopping_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=stopping_config)
    matched_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=matched_config)
    elapsed = round(time.time() - started, 2)

    all_scaffolds = list(stopping_result.scaffolds) + list(matched_result.scaffolds)
    all_batches: list[RolloutBatch] = list(stopping_result.batches) + list(matched_result.batches)

    success_rates = [round(b.success_rate, 4) for b in stopping_result.batches]
    reached_threshold = any(r >= _SUCCESS_STOP_THRESHOLD for r in success_rates)
    stopped_before_max = len(stopping_result.scaffolds) <= _SHARED_CONFIG_KWARGS["max_revisions"]

    g1_on_stopped = None
    if stopping_result.scaffolds:
        g1_on_stopped = run_g1(stopping_result.scaffolds[-1], dev_a_entities)

    stopping_calls = _calls_total(stopping_result.cost.get("calls_by_tier", {}))
    matched_calls = _calls_total(matched_result.cost.get("calls_by_tier", {}))

    # Pre-registered in the increment's §4.
    if (
        reached_threshold
        and stopped_before_max
        and stopping_calls < matched_calls
        and g1_on_stopped is not None
        and g1_on_stopped.passed
    ):
        outcome = "confirms_if"
        outcome_detail = (
            f"Reached success_rate>={_SUCCESS_STOP_THRESHOLD} and stopped after "
            f"{len(stopping_result.batches)} batch(es), strictly fewer calls than the matched "
            f"non-stopping run ({stopping_calls} vs {matched_calls}); G1 on the stopped scaffold "
            f"still passes (score={g1_on_stopped.score})."
        )
    elif not reached_threshold:
        outcome = "refutes_if"
        outcome_detail = (
            f"The loop never reached success_rate>={_SUCCESS_STOP_THRESHOLD} across "
            f"{len(stopping_result.batches)} batch(es) in this run (success_rate per batch: "
            f"{success_rates}). Per the increment's own §4, this means the threshold/episode "
            "count is miscalibrated against what an untrained random-probe rollout policy can "
            "achieve on dev-a's lift-and-place task in this step budget -- not evidence the "
            "break mechanism itself is wrong (that is unit-tested directly, with a stubbed batch, "
            "in tests/test_loop_research_step7.py)."
        )
    else:
        outcome = "inconclusive"
        outcome_detail = (
            f"reached_threshold={reached_threshold} stopped_before_max={stopped_before_max} "
            f"stopping_calls={stopping_calls} matched_calls={matched_calls} "
            f"g1_on_stopped_passed={getattr(g1_on_stopped, 'passed', None)} -- not a clean match "
            "for either pre-registered outcome."
        )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2026-12-10-recheck_{uuid.uuid4().hex[:6]}"
    )
    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status="completed",
        scaffolds=tuple(s.scaffold_id for s in all_scaffolds),
        batches=tuple(b.batch_id for b in all_batches),
        gates=(g1_on_stopped,) if g1_on_stopped is not None else (),
        cost={
            "usd_total": 0.0,
            "usd_ceiling": stopping_config.usd_ceiling,
            "ceiling_hit": False,
            "calls_by_tier": {
                "stopping_arm": stopping_result.cost.get("calls_by_tier", {}),
                "matched_arm": matched_result.cost.get("calls_by_tier", {}),
            },
            "wall_clock_s": elapsed,
            "note": (
                "local claude-code/haiku substitute provider; no OpenAI spend "
                "(routines/registry.md 'Local substitute mode'). A prior firing (2026-12-05's "
                "row) flagged that direct CLI probing observed nonzero total_cost_usd on this "
                "same provider, unresolved -- not re-measured here, out of scope for this "
                "increment's own recheck."
            ),
        },
        replay={
            "loop": "scaffold_v1",
            "task_text": _TASK,
            "cheap_model": stopping_config.cheap_model,
            "frontier_model": stopping_config.frontier_model,
            "shared_config": _SHARED_CONFIG_KWARGS,
            "success_stop_threshold": _SUCCESS_STOP_THRESHOLD,
            "dev_a_schema_digest": _digest(original_xml),
        },
        control={
            "increment": (
                "specs/012-schema-conditioned-policy-synthesis/increments/"
                "2026-12-10-evidence-based-revision-stop.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-10.yaml",
            "stopping_arm": {
                "scaffolds": len(stopping_result.scaffolds),
                "batches": len(stopping_result.batches),
                "success_rate_per_batch": success_rates,
                "calls_by_tier": stopping_result.cost.get("calls_by_tier", {}),
                "status": stopping_result.status,
            },
            "matched_arm": {
                "scaffolds": len(matched_result.scaffolds),
                "batches": len(matched_result.batches),
                "success_rate_per_batch": [round(b.success_rate, 4) for b in matched_result.batches],
                "calls_by_tier": matched_result.cost.get("calls_by_tier", {}),
                "status": matched_result.status,
            },
            "reached_threshold": reached_threshold,
            "stopped_before_max": stopped_before_max,
            "g1_on_stopped_scaffold": asdict(g1_on_stopped) if g1_on_stopped is not None else None,
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck of ScaffoldLoopConfig.success_stop_threshold only; "
                "dev-b and G2/G3 margins are not exercised here since the increment's own §4 "
                "comparison against a matched run's G2/G3 margin only applies if the loop actually "
                "stops early (confirms_if branch)."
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
    print(f"stopping arm: scaffolds={len(stopping_result.scaffolds)} "
          f"batches={len(stopping_result.batches)} success_rates={success_rates} "
          f"calls={stopping_result.cost.get('calls_by_tier', {})}")
    print(f"matched arm:  scaffolds={len(matched_result.scaffolds)} "
          f"batches={len(matched_result.batches)} calls={matched_result.cost.get('calls_by_tier', {})}")
    if g1_on_stopped is not None:
        print(f"G1 on stopped scaffold: passed={g1_on_stopped.passed} score={g1_on_stopped.score}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
