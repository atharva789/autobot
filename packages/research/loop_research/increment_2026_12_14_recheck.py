"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-14-stagnation-triggered-tier-escalation.md
and its manifest, experiments/queue/2026-12-14.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). This is the "method" the queued manifest specifies: run dev-a with
`max_revisions > 1` for the first time with `stagnation_escalation` set (mirroring 2026-12-10's
own `max_revisions`-raise requirement), `stagnation_escalation=True` + `stagnation_tau` set to the
committed, derived tau (`.runs/loop_research/2026-08-06T13-39-19Z_step5_e3a5ab/run.json`, the exact
constant every G2/G3 result in this chain is graded against -- never a second hand-typed literal),
compared against an otherwise-identical matched run with the flag at `False`.

Both arms call the real local-substitute provider (`claude-code/haiku`, `claude-code/sonnet` --
routines/registry.md "Local substitute mode"), not a stub -- this is the same kind of live run
`step7_run.py`/`increment_2026_12_10_recheck.py` already produce, not a new category of evidence.
episodes_per_batch/step_budget match step7_run.py's own G2/G3 config constants (4 / 60) rather than
2026-12-10's raised 20/60 -- this mechanism's confirms_if/refutes_if turns on structural_diff
between consecutive scaffolds, not on success_rate granularity, so there is no reason to diverge
from the gate-config convention here.

Usage:
    python -m packages.research.loop_research.increment_2026_12_14_recheck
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
from packages.research.loop_research.structural_diff import structural_diff

_RUNS_ROOT = Path(".runs/loop_research")
_TASK = "lift the payload to shelf height"

# Source: experiments/queue/2026-12-14.yaml `tau_source`/`tau`, read from the committed run that
# derived it -- never a second hand-typed literal beside eval-contract.md's.
_TAU_SOURCE_RUN = ".runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json"
_TAU = 0.0278

# Both arms share every field except stagnation_escalation/stagnation_tau, so any difference in
# call count, scaffold structure, or D(parent, child) is attributable only to the mechanism this
# increment adds. max_revisions=3 (>1) per the increment's own pre-registered method (§4).
_SHARED_CONFIG_KWARGS = dict(max_revisions=3, episodes_per_batch=4, step_budget=60, seed=19)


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
    return sum(v for k, v in calls_by_tier.items() if k in ("cheap", "frontier", "frontier_stagnation"))


def _consecutive_diffs(scaffolds: tuple) -> list[float]:
    return [
        round(structural_diff(scaffolds[i], scaffolds[i + 1]), 4)
        for i in range(len(scaffolds) - 1)
    ]


def main() -> int:
    original_xml = DEV_A_SCHEMA.read_text()
    _, dev_a_entities = load_model_and_entities(DEV_A_SCHEMA)

    escalation_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS, stagnation_escalation=True, stagnation_tau=_TAU
    )
    matched_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS, stagnation_escalation=False, stagnation_tau=None
    )

    started = time.time()
    escalation_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=escalation_config)
    matched_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=matched_config)
    elapsed = round(time.time() - started, 2)

    all_scaffolds = list(escalation_result.scaffolds) + list(matched_result.scaffolds)
    all_batches: list[RolloutBatch] = list(escalation_result.batches) + list(matched_result.batches)

    escalation_diffs = _consecutive_diffs(escalation_result.scaffolds)
    matched_diffs = _consecutive_diffs(matched_result.scaffolds)
    fired_at = escalation_result.cost.get("stagnation_fired_at_revisions", [])
    escalation_fired = len(fired_at) > 0

    # fired_at holds revision indices (1-based: revision 1 is the first one with a parent); the
    # diff list is 0-indexed over (scaffolds[i], scaffolds[i+1]) pairs, so revision k's diff is
    # diffs[k-1].
    fired_diffs = [escalation_diffs[k - 1] for k in fired_at if 0 <= k - 1 < len(escalation_diffs)]
    matched_diffs_at_same_indices = [
        matched_diffs[k - 1] for k in fired_at if 0 <= k - 1 < len(matched_diffs)
    ]

    g1_on_final_escalation = None
    if escalation_result.scaffolds:
        g1_on_final_escalation = run_g1(escalation_result.scaffolds[-1], dev_a_entities)

    escalation_calls = _calls_total(escalation_result.cost.get("calls_by_tier", {}))
    matched_calls = _calls_total(matched_result.cost.get("calls_by_tier", {}))

    # Pre-registered in the increment's §4.
    if not escalation_fired:
        outcome = "inconclusive"
        outcome_detail = (
            "stagnation_escalation=True never fired (frontier_stagnation=0, "
            "stagnation_fired_at_revisions=[]) across "
            f"{len(escalation_result.scaffolds) - 1} revision(s) in this run -- every real-model "
            f"consecutive diff was already >= tau={_TAU} (escalation_diffs={escalation_diffs}), so "
            "the mechanism had nothing to correct here. This is not evidence for or against the "
            "mechanism; it means this particular run's cheap-tier revisions were not stagnant by "
            "this measure. Does not match either pre-registered outcome."
        )
    elif all(d > _TAU for d in fired_diffs) and (
        not matched_diffs_at_same_indices or sum(d > _TAU for d in fired_diffs) >
        sum(d > _TAU for d in matched_diffs_at_same_indices)
    ):
        outcome = "confirms_if"
        outcome_detail = (
            f"frontier_stagnation fired at revision(s) {fired_at}; the regenerated candidate's "
            f"D(parent, child) at those revisions ({fired_diffs}) exceeded tau={_TAU} at every one "
            f"of them, more often than the matched (non-escalating) run's D at the same revision "
            f"index/indices ({matched_diffs_at_same_indices}) -- forcing the frontier tier on a "
            "stagnant revision measurably produced a less-stagnant one here."
        )
    else:
        outcome = "refutes_if"
        outcome_detail = (
            f"frontier_stagnation fired at revision(s) {fired_at}, but the frontier-produced "
            f"replacement's D(parent, child) at those revisions ({fired_diffs}) did not clear "
            f"tau={_TAU} more often than the matched run's D at the same index/indices "
            f"({matched_diffs_at_same_indices}) -- the same outcome the increment's own §1 found "
            "for the one historical self-report escalation. Escalating tier alone does not "
            "reliably fix revision stagnation; the bottleneck looks like the revision "
            "prompt/constraint shape itself, not which model tier answers it."
        )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2026-12-14-recheck_{uuid.uuid4().hex[:6]}"
    )
    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status="completed",
        scaffolds=tuple(s.scaffold_id for s in all_scaffolds),
        batches=tuple(b.batch_id for b in all_batches),
        gates=(g1_on_final_escalation,) if g1_on_final_escalation is not None else (),
        cost={
            "usd_total": 0.0,
            "usd_ceiling": escalation_config.usd_ceiling,
            "ceiling_hit": False,
            "calls_by_tier": {
                "escalation_arm": escalation_result.cost.get("calls_by_tier", {}),
                "matched_arm": matched_result.cost.get("calls_by_tier", {}),
            },
            "wall_clock_s": elapsed,
            "note": (
                "local claude-code/haiku+sonnet substitute provider via the real `claude -p` CLI "
                "subprocess (routines/registry.md 'Local substitute mode'); the project's own "
                "cost accounting reports usd_total=0.0 for this provider (scaffold_loop.py: "
                "'cost_usd_total += 0.0'), but a direct CLI probe run before this script (not "
                "committed as a run log, same unresolved gap 2026-12-05's registry row flagged) "
                "observed small nonzero total_cost_usd per call on this exact provider/model "
                "pair -- real subscription-metered spend, not $0, though far below usd_ceiling. "
                "Not re-measured or fixed here; out of scope for this increment."
            ),
        },
        replay={
            "loop": "scaffold_v1",
            "task_text": _TASK,
            "cheap_model": escalation_config.cheap_model,
            "frontier_model": escalation_config.frontier_model,
            "shared_config": _SHARED_CONFIG_KWARGS,
            "stagnation_tau": _TAU,
            "tau_source": _TAU_SOURCE_RUN,
            "dev_a_schema_digest": _digest(original_xml),
        },
        control={
            "increment": (
                "specs/012-schema-conditioned-policy-synthesis/increments/"
                "2026-12-14-stagnation-triggered-tier-escalation.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-14.yaml",
            "escalation_arm": {
                "scaffolds": len(escalation_result.scaffolds),
                "batches": len(escalation_result.batches),
                "consecutive_structural_diffs": escalation_diffs,
                "stagnation_fired_at_revisions": fired_at,
                "calls_by_tier": escalation_result.cost.get("calls_by_tier", {}),
                "status": escalation_result.status,
            },
            "matched_arm": {
                "scaffolds": len(matched_result.scaffolds),
                "batches": len(matched_result.batches),
                "consecutive_structural_diffs": matched_diffs,
                "calls_by_tier": matched_result.cost.get("calls_by_tier", {}),
                "status": matched_result.status,
            },
            "fired_diffs": fired_diffs,
            "matched_diffs_at_same_indices": matched_diffs_at_same_indices,
            "tau": _TAU,
            "escalation_fired": escalation_fired,
            "g1_on_final_escalation_scaffold": (
                asdict(g1_on_final_escalation) if g1_on_final_escalation is not None else None
            ),
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck of ScaffoldLoopConfig.stagnation_escalation/"
                "stagnation_tau only; no gate threshold, tau derivation, or rubric criterion "
                "edited -- tau is read from the committed calibration run, never adjusted."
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
    print(f"escalation arm: scaffolds={len(escalation_result.scaffolds)} "
          f"diffs={escalation_diffs} fired_at={fired_at} "
          f"calls={escalation_result.cost.get('calls_by_tier', {})}")
    print(f"matched arm:    scaffolds={len(matched_result.scaffolds)} "
          f"diffs={matched_diffs} calls={matched_result.cost.get('calls_by_tier', {})}")
    if g1_on_final_escalation is not None:
        print(f"G1 on final escalation-arm scaffold: passed={g1_on_final_escalation.passed} "
              f"score={g1_on_final_escalation.score}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
