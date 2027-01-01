"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2027-01-01-confirmed-feedback-interaction-check.md
and its manifest, experiments/queue/2027-01-01.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). Not a new mechanism and not an edit to `scaffold_loop.py` -- this combines three
already-confirmed, already-shipped mechanisms (`show_uncovered_entities` 2026-12-16,
`stagnation_feedback` 2026-12-18, `show_reward_feedback` 2026-12-26) on one "combined" arm and
re-applies each mechanism's own original, already-pre-registered confirms/refutes criterion to
this run, against a "baseline" arm with all three off. No prior recheck in this repository has
ever combined more than one of these three (grep-verified before this file was written:
`grep -n "_SHARED_CONFIG_KWARGS\|ScaffoldLoopConfig(" packages/research/loop_research/increment_2026_12_*_recheck.py`).

Both arms call the real local-substitute provider (`claude-code/haiku`+`sonnet` --
routines/registry.md "Local substitute mode"), not a stub -- the same kind of live run every prior
`increment_2026_*_recheck.py` already produces. Reuses `_run_capturing`'s `_invoke`-wrapping
pattern from `increment_2026_12_26_recheck.py` verbatim (needed for sub-check (c)'s diagnosis-text
reads) on both arms, even though sub-checks (a)/(b) do not need captured prompts, so one run
produces everything all three sub-checks need without a third call per arm.

Usage:
    python -m packages.research.loop_research.increment_2027_01_01_recheck
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from packages.research.loop_research import scaffold_loop
from packages.research.loop_research.baselines import DEV_A_SCHEMA
from packages.research.loop_research.entity_table import load_model_and_entities
from packages.research.loop_research.g1 import run_g1
from packages.research.loop_research.scaffold import ExperimentRun, RolloutBatch
from packages.research.loop_research.scaffold_loop import (
    ScaffoldLoopConfig,
    _uncovered_entities,
    run_scaffold_loop,
)
from packages.research.loop_research.structural_diff import (
    jaccard_distance,
    normalized_weight_distance,
    structural_diff,
    symbol_set,
    term_names,
    termination_causes,
)

_RUNS_ROOT = Path(".runs/loop_research")
_TASK = "lift the payload to shelf height"

# Same shape every prior recheck in this project has used, for direct comparability (increment §4).
_SHARED_CONFIG_KWARGS = dict(max_revisions=3, episodes_per_batch=4, step_budget=60, seed=23)

# Source: 2026-12-14's recheck, re-cited by 2026-12-18/-20/-22/-24's own increments.
_TAU_SOURCE_RUN = ".runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json"
_TAU = 0.0278

_CHEAP_COMPONENTS = {"term_names", "normalized_weight_distance"}
_REVISION_PROMPT_MARKER = re.compile(r"about to become revision (\d+)")
_TRIVIAL_NUMERALS = {"0.0", "0.00", "0.0000"}


def _git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def _digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _run_capturing(config: ScaffoldLoopConfig):
    """Runs the real loop against the real local-substitute provider, capturing every
    (prompt, raw_reply) pair as a side effect of the real `_invoke`, not a stub (pattern from
    `increment_2026_12_26_recheck.py`, reused verbatim)."""

    captured: list[dict] = []
    real_invoke = scaffold_loop._invoke

    def wrapper(provider_model: str, prompt: str) -> str:
        reply = real_invoke(provider_model, prompt)
        captured.append({"prompt": prompt, "reply": reply})
        return reply

    with patch.object(scaffold_loop, "_invoke", side_effect=wrapper):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)
    return result, captured


def _revision_calls(captured: list[dict]) -> list[tuple[int, dict]]:
    out = []
    for item in captured:
        match = _REVISION_PROMPT_MARKER.search(item["prompt"])
        if match:
            out.append((int(match.group(1)), item))
    return out


def _diagnosis_text(raw_reply: str) -> str | None:
    try:
        parsed = json.loads(raw_reply)
    except json.JSONDecodeError:
        return None
    diagnosis = parsed.get("diagnosis")
    return diagnosis if isinstance(diagnosis, str) else None


def _reward_numerals(mean_reward: float, breakdown: dict) -> dict[str, str]:
    numerals = {"mean_total": f"{mean_reward:.4f}"}
    for name, value in breakdown.items():
        numerals[f"term:{name}"] = json.dumps(round(value, 4))
    return numerals


def _hits(diagnosis: str | None, numerals: dict[str, str]) -> list[str]:
    if not diagnosis:
        return []
    return [
        label for label, numeral in numerals.items()
        if numeral not in _TRIVIAL_NUMERALS and numeral in diagnosis
    ]


def _consecutive_diffs(scaffolds: tuple) -> list[float]:
    return [
        round(structural_diff(scaffolds[i], scaffolds[i + 1]), 4)
        for i in range(len(scaffolds) - 1)
    ]


def _component_breakdown(a, b) -> dict[str, float]:
    return {
        "term_names": round(jaccard_distance(term_names(a), term_names(b)), 4),
        "symbol_set": round(jaccard_distance(symbol_set(a), symbol_set(b)), 4),
        "termination_causes": round(jaccard_distance(termination_causes(a), termination_causes(b)), 4),
        "normalized_weight_distance": round(normalized_weight_distance(a, b), 4),
    }


def _check_coverage(combined_result, baseline_result, dev_a_entities) -> dict:
    """Sub-check (a): increment §4, 2026-12-16's criterion."""

    if len(combined_result.scaffolds) < 2 or len(baseline_result.scaffolds) < 2:
        return {"precondition_met": False, "reason": "fewer than 2 scaffolds in one arm"}

    combined_rev0_uncovered = _uncovered_entities(combined_result.scaffolds[0], dev_a_entities)
    combined_rev1_uncovered = _uncovered_entities(combined_result.scaffolds[1], dev_a_entities)
    baseline_rev0_uncovered = _uncovered_entities(baseline_result.scaffolds[0], dev_a_entities)
    baseline_rev1_uncovered = _uncovered_entities(baseline_result.scaffolds[1], dev_a_entities)

    combined_rev0_count = sum(len(v) for v in combined_rev0_uncovered.values())
    combined_rev1_count = sum(len(v) for v in combined_rev1_uncovered.values())
    baseline_rev0_count = sum(len(v) for v in baseline_rev0_uncovered.values())
    baseline_rev1_count = sum(len(v) for v in baseline_rev1_uncovered.values())

    if combined_rev0_count == 0:
        return {
            "precondition_met": False,
            "reason": "combined arm's revision-0 scaffold left nothing uncovered",
            "combined_rev0_count": combined_rev0_count,
        }

    combined_delta = combined_rev0_count - combined_rev1_count
    baseline_delta = baseline_rev0_count - baseline_rev1_count

    g1_combined_rev1 = run_g1(combined_result.scaffolds[1], dev_a_entities)

    shrank_more = combined_delta > 0 and combined_delta != baseline_delta
    holds = shrank_more and g1_combined_rev1.passed

    return {
        "precondition_met": True,
        "combined_rev0_count": combined_rev0_count,
        "combined_rev1_count": combined_rev1_count,
        "baseline_rev0_count": baseline_rev0_count,
        "baseline_rev1_count": baseline_rev1_count,
        "combined_delta": combined_delta,
        "baseline_delta": baseline_delta,
        "g1_combined_rev1_passed": g1_combined_rev1.passed,
        "sub_outcome": "confirms_if" if holds else "refutes_if",
    }


def _check_stagnation(combined_result, baseline_result) -> dict:
    """Sub-check (b): increment §4, 2026-12-18's criterion."""

    combined_diffs = _consecutive_diffs(combined_result.scaffolds)
    baseline_diffs = _consecutive_diffs(baseline_result.scaffolds)
    stagnant_positions = [
        j for j in range(len(combined_diffs) - 1) if combined_diffs[j] < _TAU
    ]

    if not stagnant_positions:
        return {
            "precondition_met": False,
            "reason": "combined arm produced no stagnant position",
            "combined_diffs": combined_diffs,
            "baseline_diffs": baseline_diffs,
        }

    events = []
    any_holds = False
    for j in stagnant_positions:
        combined_next = combined_diffs[j + 1]
        baseline_next = baseline_diffs[j + 1] if j + 1 < len(baseline_diffs) else None
        breakdown = _component_breakdown(
            combined_result.scaffolds[j + 1], combined_result.scaffolds[j + 2]
        )
        non_cheap_moved = any(
            v > 0 for k, v in breakdown.items() if k not in _CHEAP_COMPONENTS
        )
        exceeds_more = (
            baseline_next is not None
            and combined_next > _TAU
            and (baseline_next <= _TAU or combined_next > baseline_next)
        )
        holds = exceeds_more and non_cheap_moved
        any_holds = any_holds or holds
        events.append(
            {
                "position": j,
                "combined_next_diff": combined_next,
                "baseline_next_diff": baseline_next,
                "component_breakdown": breakdown,
                "non_cheap_component_moved": non_cheap_moved,
                "holds": holds,
            }
        )

    return {
        "precondition_met": True,
        "combined_diffs": combined_diffs,
        "baseline_diffs": baseline_diffs,
        "events": events,
        "sub_outcome": "confirms_if" if any_holds else "refutes_if",
    }


def _check_reward_feedback(
    combined_result, combined_captured, baseline_captured, dev_a_entities
) -> dict:
    """Sub-check (c): increment §4, 2026-12-26's criterion."""

    combined_calls = _revision_calls(combined_captured)
    baseline_calls = _revision_calls(baseline_captured)
    baseline_diag_by_rev = {rev: _diagnosis_text(item["reply"]) for rev, item in baseline_calls}

    per_revision = []
    for next_revision, item in combined_calls:
        batch_index = next_revision - 1
        if batch_index < 0 or batch_index >= len(combined_result.batches):
            continue
        batch = combined_result.batches[batch_index]
        numerals = _reward_numerals(batch.mean_reward, batch.mean_reward_breakdown)
        combined_diag = _diagnosis_text(item["reply"])
        combined_hits = _hits(combined_diag, numerals)
        baseline_diag = baseline_diag_by_rev.get(next_revision)
        baseline_hits = _hits(baseline_diag, numerals)
        per_revision.append(
            {
                "revision": next_revision,
                "numerals_checked": numerals,
                "combined_diagnosis": combined_diag,
                "baseline_diagnosis": baseline_diag,
                "combined_hits": combined_hits,
                "baseline_hits": baseline_hits,
                "confirmed_at_this_revision": bool(combined_hits) and not baseline_hits,
            }
        )

    if not per_revision:
        return {
            "precondition_met": False,
            "reason": "no usable revision call with an in-range RolloutBatch",
        }

    any_confirmed = any(c["confirmed_at_this_revision"] for c in per_revision)
    g1_final = run_g1(combined_result.scaffolds[-1], dev_a_entities) if combined_result.scaffolds else None
    g1_regressed = g1_final is not None and not g1_final.passed

    return {
        "precondition_met": True,
        "per_revision": per_revision,
        "g1_final_passed": g1_final.passed if g1_final is not None else None,
        "sub_outcome": "confirms_if" if (any_confirmed and not g1_regressed) else "refutes_if",
    }


def main() -> int:
    original_xml = DEV_A_SCHEMA.read_text()
    _, dev_a_entities = load_model_and_entities(DEV_A_SCHEMA)

    combined_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS,
        show_uncovered_entities=True,
        stagnation_feedback=True,
        stagnation_tau=_TAU,
        show_reward_feedback=True,
    )
    baseline_config = ScaffoldLoopConfig(
        **_SHARED_CONFIG_KWARGS,
        show_uncovered_entities=False,
        stagnation_feedback=False,
        stagnation_tau=None,
        show_reward_feedback=False,
    )

    started = time.time()
    combined_result, combined_captured = _run_capturing(combined_config)
    baseline_result, baseline_captured = _run_capturing(baseline_config)
    elapsed = round(time.time() - started, 2)

    coverage = _check_coverage(combined_result, baseline_result, dev_a_entities)
    stagnation = _check_stagnation(combined_result, baseline_result)
    reward_feedback = _check_reward_feedback(
        combined_result, combined_captured, baseline_captured, dev_a_entities
    )

    sub_checks = {"coverage": coverage, "stagnation": stagnation, "reward_feedback": reward_feedback}
    met = {name: c for name, c in sub_checks.items() if c.get("precondition_met")}

    if not met:
        outcome = "inconclusive"
        outcome_detail = (
            "none of the three sub-checks' preconditions were met in this pair of runs "
            f"(combined arm status={combined_result.status}, {len(combined_result.scaffolds)} "
            f"scaffolds; baseline arm status={baseline_result.status}, "
            f"{len(baseline_result.scaffolds)} scaffolds)."
        )
    elif any(c["sub_outcome"] == "refutes_if" for c in met.values()):
        outcome = "refutes_if"
        failing = [name for name, c in met.items() if c["sub_outcome"] == "refutes_if"]
        outcome_detail = (
            f"sub-check(s) {failing} did not hold when the other mechanisms were simultaneously "
            "active, even though each was individually confirmed alone in its own increment -- "
            "evidence of interference, a valid and publishable negative result per spec.md §7."
        )
    else:
        outcome = "confirms_if"
        outcome_detail = (
            f"every sub-check with a met precondition ({sorted(met)}) reached its own original "
            "confirms_if shape with the other two mechanisms simultaneously active -- no detected "
            "interference at this budget (see the increment's §5 honest caveat on what this does "
            "and does not rule out)."
        )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2027-01-01-recheck_{uuid.uuid4().hex[:6]}"
    )
    all_scaffolds = list(combined_result.scaffolds) + list(baseline_result.scaffolds)
    all_batches: list[RolloutBatch] = list(combined_result.batches) + list(baseline_result.batches)

    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status="completed",
        scaffolds=tuple(s.scaffold_id for s in all_scaffolds),
        batches=tuple(b.batch_id for b in all_batches),
        gates=(),
        cost={
            "usd_total": 0.0,
            "usd_ceiling": combined_config.usd_ceiling,
            "ceiling_hit": False,
            "calls_by_tier": {
                "combined_arm": combined_result.cost.get("calls_by_tier", {}),
                "baseline_arm": baseline_result.cost.get("calls_by_tier", {}),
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
            "cheap_model": combined_config.cheap_model,
            "frontier_model": combined_config.frontier_model,
            "shared_config": _SHARED_CONFIG_KWARGS,
            "dev_a_schema_digest": _digest(original_xml),
            "tau_source_run": _TAU_SOURCE_RUN,
            "tau": _TAU,
        },
        control={
            "increment": (
                "specs/012-schema-conditioned-policy-synthesis/increments/"
                "2027-01-01-confirmed-feedback-interaction-check.md"
            ),
            "queue_manifest": "experiments/queue/2027-01-01.yaml",
            "combined_arm": {
                "scaffolds": len(combined_result.scaffolds),
                "batches": len(combined_result.batches),
                "status": combined_result.status,
                "calls_by_tier": combined_result.cost.get("calls_by_tier", {}),
            },
            "baseline_arm": {
                "scaffolds": len(baseline_result.scaffolds),
                "batches": len(baseline_result.batches),
                "status": baseline_result.status,
                "calls_by_tier": baseline_result.cost.get("calls_by_tier", {}),
            },
            "sub_checks": sub_checks,
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "combined-condition recheck of three already-confirmed mechanisms "
                "(show_uncovered_entities 2026-12-16, stagnation_feedback 2026-12-18, "
                "show_reward_feedback 2026-12-26) run simultaneously for the first time; no gate "
                "threshold, tau derivation, diff formula, or rubric criterion edited; no new "
                "ScaffoldLoopConfig flag added."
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
    print(f"combined arm: status={combined_result.status} scaffolds={len(combined_result.scaffolds)} "
          f"calls={combined_result.cost.get('calls_by_tier', {})}")
    print(f"baseline arm: status={baseline_result.status} scaffolds={len(baseline_result.scaffolds)} "
          f"calls={baseline_result.cost.get('calls_by_tier', {})}")
    print(f"sub_checks={json.dumps(sub_checks, indent=2, default=str)}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
