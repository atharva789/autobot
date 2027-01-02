"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-31-reward-feedback-term-trend.md
and its manifest, experiments/queue/2026-12-31.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). Extends 2026-12-26's `show_reward_feedback` mechanism as a further independent
sibling of 2026-12-27's `reward_feedback_flag_smallest_term` and 2026-12-28's
`reward_feedback_show_trend` -- not a new independent thread.

This mechanism's effect is read directly off the **structured** `RolloutBatch.mean_reward_breakdown`
mapping each arm actually produces, per shared term, not off prose. Unlike 2026-12-28's recheck
(one aggregate regression event per arm per run, at most), this pools a **term-regression event**
per shared key at the one interior batch transition the shared max_revisions=3 budget provides
(batch[1] vs batch[0] -- batch[2] is always the terminal, ineligible index, same ceiling as
2026-12-28's own check).

confirms_if (increment §4): the True arm recovers its own eligible term-regression events, pooled
across all terms, in a strictly greater fraction than the matched False arm recovers its own.
refutes_if: the True arm's pooled recovery fraction is no greater than the matched arm's.
inconclusive: neither arm produces a single eligible term-regression event.

Usage:
    python -m packages.research.loop_research.increment_2026_12_31_recheck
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
from packages.research.loop_research.scaffold import ExperimentRun, RolloutBatch, TrainingScaffold
from packages.research.loop_research.scaffold_loop import ScaffoldLoopConfig, run_scaffold_loop

_RUNS_ROOT = Path(".runs/loop_research")
_TASK = "lift the payload to shelf height"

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


def _term_regression_events(batches: tuple[RolloutBatch, ...]) -> list[dict]:
    """Every (batch_index, term) where 1 <= i < len(batches), term is shared between
    batches[i].mean_reward_breakdown and batches[i-1].mean_reward_breakdown, and
    batches[i].breakdown[term] < batches[i-1].breakdown[term] (a term-level regression). Eligible
    iff batches[i+1] exists and also carries term. Recovers iff
    batches[i+1].breakdown[term] > batches[i].breakdown[term]. One entry per event (eligible or
    not); empty if no shared term ever regresses."""

    out = []
    for i in range(1, len(batches)):
        prev_bd, cur_bd = batches[i - 1].mean_reward_breakdown, batches[i].mean_reward_breakdown
        for term in sorted(set(prev_bd) & set(cur_bd)):
            if cur_bd[term] >= prev_bd[term]:
                continue
            eligible = i + 1 < len(batches) and term in batches[i + 1].mean_reward_breakdown
            recovered = eligible and batches[i + 1].mean_reward_breakdown[term] > cur_bd[term]
            out.append(
                {
                    "batch_index": i,
                    "term": term,
                    "prev_value": round(prev_bd[term], 6),
                    "regressed_value": round(cur_bd[term], 6),
                    "next_value": (
                        round(batches[i + 1].mean_reward_breakdown[term], 6) if eligible else None
                    ),
                    "eligible": eligible,
                    "recovered": recovered,
                }
            )
    return out


def main() -> int:
    original_xml = DEV_A_SCHEMA.read_text()
    _, dev_a_entities = load_model_and_entities(DEV_A_SCHEMA)

    named_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS, show_reward_feedback=True, reward_feedback_show_term_trend=True
    )
    matched_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS, show_reward_feedback=True, reward_feedback_show_term_trend=False
    )

    started = time.time()
    named_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=named_config)
    matched_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=matched_config)
    elapsed = round(time.time() - started, 2)

    named_events = _term_regression_events(named_result.batches)
    matched_events = _term_regression_events(matched_result.batches)
    named_eligible = [e for e in named_events if e["eligible"]]
    matched_eligible = [e for e in matched_events if e["eligible"]]

    named_rate = (
        sum(e["recovered"] for e in named_eligible) / len(named_eligible)
        if named_eligible else None
    )
    matched_rate = (
        sum(e["recovered"] for e in matched_eligible) / len(matched_eligible)
        if matched_eligible else None
    )

    g1_on_final_named = (
        run_g1(named_result.scaffolds[-1], dev_a_entities) if named_result.scaffolds else None
    )
    g1_regressed = g1_on_final_named is not None and not g1_on_final_named.passed

    if not named_eligible and not matched_eligible:
        outcome = "inconclusive"
        outcome_detail = (
            f"named arm status={named_result.status} ({len(named_result.batches)} batches, "
            f"term-regression events={named_events}), matched arm status={matched_result.status} "
            f"({len(matched_result.batches)} batches, term-regression events={matched_events}) -- "
            "neither arm produced a single eligible term-regression event to check recovery from."
        )
    elif named_rate is None or matched_rate is None:
        outcome = "inconclusive"
        outcome_detail = (
            f"named_eligible={named_eligible}, matched_eligible={matched_eligible} -- one arm "
            "produced zero eligible term-regression events while the other produced at least "
            "one, so no rate comparison is meaningful either way."
        )
    elif named_rate > matched_rate and not g1_regressed:
        outcome = "confirms_if"
        outcome_detail = (
            f"named arm recovered from its own eligible term-regression events in {named_rate:.3f} "
            f"({sum(e['recovered'] for e in named_eligible)}/{len(named_eligible)}) of eligible "
            f"events; matched arm recovered in {matched_rate:.3f} "
            f"({sum(e['recovered'] for e in matched_eligible)}/{len(matched_eligible)}). "
            f"named_eligible={named_eligible}, matched_eligible={matched_eligible}. G1 did not "
            f"regress on the named arm's final scaffold "
            f"(passed={g1_on_final_named.passed if g1_on_final_named else None})."
        )
    else:
        outcome = "refutes_if"
        reasons = [
            f"named arm's pooled term-level recovery rate ({named_rate:.3f}) was not strictly "
            f"greater than the matched arm's ({matched_rate:.3f}) -- showing which specific term "
            "regressed produced no detectable difference in how often that term recovers by the "
            "very next revision."
        ]
        if g1_regressed:
            reasons.append("G1 regressed on the named arm's final scaffold")
        outcome_detail = (
            "; ".join(reasons) + f" named_eligible={named_eligible}, "
            f"matched_eligible={matched_eligible}. A valid, publishable negative result -- per "
            "the increment's own §5, this would mean the model does not act on an explicit "
            "per-term signal any more than it would recover that term's value anyway in the "
            "course of an ordinary revision."
        )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2026-12-31-recheck_{uuid.uuid4().hex[:6]}"
    )
    all_scaffolds = list(named_result.scaffolds) + list(matched_result.scaffolds)
    all_batches: list[RolloutBatch] = list(named_result.batches) + list(matched_result.batches)

    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status="completed",
        scaffolds=tuple(s.scaffold_id for s in all_scaffolds),
        batches=tuple(b.batch_id for b in all_batches),
        gates=(g1_on_final_named,) if g1_on_final_named is not None else (),
        cost={
            "usd_total": 0.0,
            "usd_ceiling": named_config.usd_ceiling,
            "ceiling_hit": False,
            "calls_by_tier": {
                "named_arm": named_result.cost.get("calls_by_tier", {}),
                "matched_arm": matched_result.cost.get("calls_by_tier", {}),
            },
            "wall_clock_s": elapsed,
            "note": (
                "local claude-code/haiku+sonnet substitute provider (routines/registry.md 'Local "
                "substitute mode'); this project's own cost accounting reports usd_total=0.0 for "
                "this provider."
            ),
        },
        replay={
            "loop": "scaffold_v1",
            "task_text": _TASK,
            "cheap_model": named_config.cheap_model,
            "frontier_model": named_config.frontier_model,
            "shared_config": _SHARED_CONFIG_KWARGS,
            "dev_a_schema_digest": _digest(original_xml),
        },
        control={
            "increment": (
                "specs/012-schema-conditioned-policy-synthesis/increments/"
                "2026-12-31-reward-feedback-term-trend.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-31.yaml",
            "named_arm": {
                "scaffolds": len(named_result.scaffolds),
                "batches": len(named_result.batches),
                "status": named_result.status,
                "calls_by_tier": named_result.cost.get("calls_by_tier", {}),
                "term_regression_events": named_events,
                "eligible_events": named_eligible,
                "recovery_rate": named_rate,
            },
            "matched_arm": {
                "scaffolds": len(matched_result.scaffolds),
                "batches": len(matched_result.batches),
                "status": matched_result.status,
                "calls_by_tier": matched_result.cost.get("calls_by_tier", {}),
                "term_regression_events": matched_events,
                "eligible_events": matched_eligible,
                "recovery_rate": matched_rate,
            },
            "g1_on_final_named_scaffold": (
                asdict(g1_on_final_named) if g1_on_final_named is not None else None
            ),
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck of ScaffoldLoopConfig.reward_feedback_show_term_trend "
                "only (show_reward_feedback=True required on both arms; every other flag at its "
                "default). No gate threshold, tau derivation, diff formula, or rubric criterion "
                "edited."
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
    print(f"named arm:   status={named_result.status} batches={len(named_result.batches)} "
          f"calls={named_result.cost.get('calls_by_tier', {})} events={named_events}")
    print(f"matched arm: status={matched_result.status} batches={len(matched_result.batches)} "
          f"calls={matched_result.cost.get('calls_by_tier', {})} events={matched_events}")
    if g1_on_final_named is not None:
        print(f"G1 on final named-arm scaffold: passed={g1_on_final_named.passed} "
              f"score={g1_on_final_named.score}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
