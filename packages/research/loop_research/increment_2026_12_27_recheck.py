"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-27-reward-feedback-smallest-term-nudge.md
and its manifest, experiments/queue/2026-12-27.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). Extends 2026-12-26's `show_reward_feedback` mechanism directly (requires it) --
not a new independent thread and not a sixth mechanism stacked on the unrelated 2026-12-14..
2026-12-24 stagnation/uncovered-entity chain.

Unlike 2026-12-26's own recheck (free-text `diagnosis` matching, named in that increment's §5 as
weaker than this project's mechanical set/threshold checks), this mechanism's effect is read
directly off the **structured** `TrainingScaffold.reward_terms` the loop actually produces: does
the very next candidate "reconsider" (remove, or shrink the |weight| of) the term identified as
this batch's own smallest-magnitude contributor. Computed identically for both arms -- the False
arm's model never sees which term is smallest, but this script still computes it post-hoc for that
arm purely to have a comparable "candidate term" per revision.

confirms_if (increment §4): the True arm reconsiders its own *named* smallest term in a strictly
greater fraction of eligible revisions than the matched False arm reconsiders its own *unnamed*
smallest term.
refutes_if: the True arm's reconsideration fraction is no greater than the matched arm's.
inconclusive: neither arm produces a single eligible revision.

Usage:
    python -m packages.research.loop_research.increment_2026_12_27_recheck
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


def _smallest_term(breakdown: dict) -> tuple[str, float] | None:
    """The exact rule `reward_feedback_line` itself uses (scaffold_loop.py): smallest absolute
    value, ties broken alphabetically. `None` when there is nothing to rank."""

    if not breakdown:
        return None
    return min(breakdown.items(), key=lambda kv: (abs(kv[1]), kv[0]))


def _reconsidered(scaffold: TrainingScaffold, term_name: str, old_weight: float) -> bool:
    """True if `term_name` is absent from `scaffold.reward_terms`, or present with a strictly
    smaller |weight| than `old_weight`."""

    for term in scaffold.reward_terms:
        if term.name == term_name:
            return abs(term.weight) < abs(old_weight)
    return True  # removed entirely


def _eligible_revisions(
    scaffolds: tuple[TrainingScaffold, ...], batches: tuple[RolloutBatch, ...]
) -> list[dict]:
    """For every revision r (1-indexed into scaffolds) where batches[r-1]'s breakdown is
    non-empty: the smallest-magnitude term at that point and whether scaffolds[r] reconsidered
    it. One entry per eligible revision; empty if none."""

    out = []
    for r in range(1, len(scaffolds)):
        if r - 1 >= len(batches):
            continue
        batch = batches[r - 1]
        smallest = _smallest_term(dict(batch.mean_reward_breakdown))
        if smallest is None:
            continue
        name, value = smallest
        reconsidered = _reconsidered(scaffolds[r], name, value)
        out.append(
            {
                "revision": r,
                "term": name,
                "value": round(value, 6),
                "reconsidered": reconsidered,
            }
        )
    return out


def main() -> int:
    original_xml = DEV_A_SCHEMA.read_text()
    _, dev_a_entities = load_model_and_entities(DEV_A_SCHEMA)

    named_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS, show_reward_feedback=True, reward_feedback_flag_smallest_term=True
    )
    matched_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS, show_reward_feedback=True, reward_feedback_flag_smallest_term=False
    )

    started = time.time()
    named_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=named_config)
    matched_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=matched_config)
    elapsed = round(time.time() - started, 2)

    named_eligible = _eligible_revisions(named_result.scaffolds, named_result.batches)
    matched_eligible = _eligible_revisions(matched_result.scaffolds, matched_result.batches)

    named_rate = (
        sum(e["reconsidered"] for e in named_eligible) / len(named_eligible)
        if named_eligible else None
    )
    matched_rate = (
        sum(e["reconsidered"] for e in matched_eligible) / len(matched_eligible)
        if matched_eligible else None
    )

    g1_on_final_named = (
        run_g1(named_result.scaffolds[-1], dev_a_entities) if named_result.scaffolds else None
    )
    g1_regressed = g1_on_final_named is not None and not g1_on_final_named.passed

    if not named_eligible and not matched_eligible:
        outcome = "inconclusive"
        outcome_detail = (
            f"named arm status={named_result.status} ({len(named_result.scaffolds)} scaffolds), "
            f"matched arm status={matched_result.status} ({len(matched_result.scaffolds)} "
            "scaffolds) -- neither arm produced a single revision with a non-empty "
            "mean_reward_breakdown to rank a smallest term from."
        )
    elif named_rate is None or matched_rate is None:
        outcome = "inconclusive"
        outcome_detail = (
            f"named_eligible={named_eligible}, matched_eligible={matched_eligible} -- one arm "
            "produced zero eligible revisions while the other produced at least one, so no rate "
            "comparison is meaningful either way."
        )
    elif named_rate > matched_rate and not g1_regressed:
        outcome = "confirms_if"
        outcome_detail = (
            f"named arm reconsidered its own named smallest term in {named_rate:.3f} "
            f"({sum(e['reconsidered'] for e in named_eligible)}/{len(named_eligible)}) of eligible "
            f"revisions; matched arm reconsidered its own unnamed smallest term in "
            f"{matched_rate:.3f} ({sum(e['reconsidered'] for e in matched_eligible)}/"
            f"{len(matched_eligible)}). named_eligible={named_eligible}, "
            f"matched_eligible={matched_eligible}. G1 did not regress on the named arm's final "
            f"scaffold (passed={g1_on_final_named.passed if g1_on_final_named else None})."
        )
    else:
        outcome = "refutes_if"
        reasons = [
            f"named arm's reconsideration rate ({named_rate:.3f}) was not strictly greater than "
            f"the matched arm's ({matched_rate:.3f}) -- naming the smallest term produced no "
            f"detectable difference in how often it (or its unnamed counterpart) gets "
            "reconsidered the very next revision."
        ]
        if g1_regressed:
            reasons.append("G1 regressed on the named arm's final scaffold")
        outcome_detail = (
            "; ".join(reasons) + f" named_eligible={named_eligible}, "
            f"matched_eligible={matched_eligible}. A valid, publishable negative result -- per the "
            "increment's own §5, this would mean the model does not act on a specifically-named "
            "least-contributing term any more than it would reconsider some term anyway in the "
            "course of an ordinary revision."
        )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2026-12-27-recheck_{uuid.uuid4().hex[:6]}"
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
                "2026-12-27-reward-feedback-smallest-term-nudge.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-27.yaml",
            "named_arm": {
                "scaffolds": len(named_result.scaffolds),
                "batches": len(named_result.batches),
                "status": named_result.status,
                "calls_by_tier": named_result.cost.get("calls_by_tier", {}),
                "eligible_revisions": named_eligible,
                "reconsideration_rate": named_rate,
            },
            "matched_arm": {
                "scaffolds": len(matched_result.scaffolds),
                "batches": len(matched_result.batches),
                "status": matched_result.status,
                "calls_by_tier": matched_result.cost.get("calls_by_tier", {}),
                "eligible_revisions": matched_eligible,
                "reconsideration_rate": matched_rate,
            },
            "g1_on_final_named_scaffold": (
                asdict(g1_on_final_named) if g1_on_final_named is not None else None
            ),
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck of ScaffoldLoopConfig.reward_feedback_flag_smallest_term "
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
    print(f"named arm:   status={named_result.status} scaffolds={len(named_result.scaffolds)} "
          f"calls={named_result.cost.get('calls_by_tier', {})} eligible={named_eligible}")
    print(f"matched arm: status={matched_result.status} scaffolds={len(matched_result.scaffolds)} "
          f"calls={matched_result.cost.get('calls_by_tier', {})} eligible={matched_eligible}")
    if g1_on_final_named is not None:
        print(f"G1 on final named-arm scaffold: passed={g1_on_final_named.passed} "
              f"score={g1_on_final_named.score}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
