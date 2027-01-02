"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-16-ground-truth-entity-coverage-feedback.md
and its manifest, experiments/queue/2026-12-16.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). This is the "method" the queued manifest specifies (increment §4): run two matched
arms, same seed, same schema (dev-a), `max_revisions=1` -- the existing G3 config already exercises
`_REVISION_PROMPT` once, so there is no need to raise it the way 2026-12-10's mechanism required --
`show_uncovered_entities=False` (today's exact behavior) vs. `True`. Compare each arm's revision-1
scaffold's own uncovered count (via `scaffold_loop._uncovered_entities`, read-only, the same
function the prompt change itself calls) against revision-0's, and re-run G1 on both arms' final
scaffolds.

Both arms call the real local-substitute provider (`claude-code/haiku` -- routines/registry.md
"Local substitute mode"), not a stub -- the same kind of live run `step7_run.py`/every prior
`increment_2026_*_recheck.py` already produces, not a new category of evidence.
`episodes_per_batch`/`step_budget`/`seed` are copied verbatim from `step7_run.py`'s own `_CONFIG_G3`
(4 / 60 / 7) rather than invented here, per the increment's own §4 pointer to "the existing G3
config".

Usage:
    python -m packages.research.loop_research.increment_2026_12_16_recheck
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
from packages.research.loop_research.scaffold_loop import (
    ScaffoldLoopConfig,
    _uncovered_entities,
    run_scaffold_loop,
)

_RUNS_ROOT = Path(".runs/loop_research")
_TASK = "lift the payload to shelf height"

# step7_run.py's own `_CONFIG_G3` constants, copied verbatim (increment §4: "the existing G3
# config"), not reinvented here. Both arms share every field except `show_uncovered_entities`, so
# any difference in uncovered count or G1 result is attributable only to the mechanism this
# increment adds.
_SHARED_CONFIG_KWARGS = dict(max_revisions=1, episodes_per_batch=4, step_budget=60, seed=7)


def _git_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def _digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _total_uncovered(uncovered: dict[str, list[str]]) -> int:
    return sum(len(v) for v in uncovered.values())


def main() -> int:
    original_xml = DEV_A_SCHEMA.read_text()
    _, dev_a_entities = load_model_and_entities(DEV_A_SCHEMA)

    shown_config = ScaffoldLoopConfig(**_SHARED_CONFIG_KWARGS, show_uncovered_entities=True)
    hidden_config = ScaffoldLoopConfig(**_SHARED_CONFIG_KWARGS, show_uncovered_entities=False)

    started = time.time()
    shown_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=shown_config)
    hidden_result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=hidden_config)
    elapsed = round(time.time() - started, 2)

    all_scaffolds = list(shown_result.scaffolds) + list(hidden_result.scaffolds)
    all_batches: list[RolloutBatch] = list(shown_result.batches) + list(hidden_result.batches)

    def _uncovered_counts(scaffolds: tuple) -> list[int]:
        return [_total_uncovered(_uncovered_entities(s, dev_a_entities)) for s in scaffolds]

    shown_counts = _uncovered_counts(shown_result.scaffolds)
    hidden_counts = _uncovered_counts(hidden_result.scaffolds)

    g1_shown_final = None
    if len(shown_result.scaffolds) >= 2:
        g1_shown_final = run_g1(shown_result.scaffolds[-1], dev_a_entities)

    # Pre-registered in the increment's §4.
    if len(shown_counts) < 2 or len(hidden_counts) < 2:
        outcome = "inconclusive"
        outcome_detail = (
            f"one or both arms did not produce a revision-1 scaffold (shown_result.status="
            f"{shown_result.status!r}, hidden_result.status={hidden_result.status!r}); "
            f"shown_counts={shown_counts}, hidden_counts={hidden_counts}. Does not match either "
            "pre-registered outcome."
        )
    else:
        shown_delta = shown_counts[0] - shown_counts[1]
        hidden_delta = hidden_counts[0] - hidden_counts[1]
        g1_regressed = g1_shown_final is not None and not g1_shown_final.passed
        if shown_delta > 0 and shown_delta != hidden_delta and not g1_regressed:
            outcome = "confirms_if"
            outcome_detail = (
                f"revision-0 uncovered count {shown_counts[0]} -> revision-1 {shown_counts[1]} "
                f"(delta {shown_delta}) in the show_uncovered_entities=True arm, strictly smaller "
                f"and not matched by the False arm's own delta ({hidden_counts[0]} -> "
                f"{hidden_counts[1]}, delta {hidden_delta}); G1 did not regress on the revised "
                f"scaffold (passed={g1_shown_final.passed if g1_shown_final else None})."
            )
        else:
            outcome = "refutes_if"
            reasons = []
            if shown_delta <= 0:
                reasons.append(f"the True arm's uncovered count did not shrink (delta={shown_delta})")
            if shown_delta == hidden_delta:
                reasons.append(
                    f"both arms shrank by the same amount (delta={shown_delta}); ordinary "
                    "revision already closes the gap without this field"
                )
            if g1_regressed:
                reasons.append("G1 regressed on the True arm's revised scaffold")
            outcome_detail = (
                f"revision-0 uncovered count {shown_counts[0]} -> revision-1 {shown_counts[1]} "
                f"(delta {shown_delta}) in the True arm vs. {hidden_counts[0]} -> {hidden_counts[1]} "
                f"(delta {hidden_delta}) in the False arm. " + "; ".join(reasons) + ". A valid, "
                "publishable negative result -- does not by itself mean the computed field is "
                "wrong, only that this particular revision step did not need it to do what it "
                "already does."
            )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2026-12-16-recheck_{uuid.uuid4().hex[:6]}"
    )
    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status="completed",
        scaffolds=tuple(s.scaffold_id for s in all_scaffolds),
        batches=tuple(b.batch_id for b in all_batches),
        gates=(g1_shown_final,) if g1_shown_final is not None else (),
        cost={
            "usd_total": 0.0,
            "usd_ceiling": shown_config.usd_ceiling,
            "ceiling_hit": False,
            "calls_by_tier": {
                "shown_arm": shown_result.cost.get("calls_by_tier", {}),
                "hidden_arm": hidden_result.cost.get("calls_by_tier", {}),
            },
            "wall_clock_s": elapsed,
            "note": (
                "local claude-code/haiku substitute provider (routines/registry.md 'Local "
                "substitute mode'); this project's own cost accounting reports usd_total=0.0 for "
                "this provider (scaffold_loop.py: 'cost_usd_total += 0.0')."
            ),
        },
        replay={
            "loop": "scaffold_v1",
            "task_text": _TASK,
            "cheap_model": shown_config.cheap_model,
            "frontier_model": shown_config.frontier_model,
            "shared_config": _SHARED_CONFIG_KWARGS,
            "dev_a_schema_digest": _digest(original_xml),
        },
        control={
            "increment": (
                "specs/012-schema-conditioned-policy-synthesis/increments/"
                "2026-12-16-ground-truth-entity-coverage-feedback.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-16.yaml",
            "shown_arm": {
                "scaffolds": len(shown_result.scaffolds),
                "batches": len(shown_result.batches),
                "uncovered_counts_by_revision": shown_counts,
                "uncovered_entities_by_revision": [
                    _uncovered_entities(s, dev_a_entities) for s in shown_result.scaffolds
                ],
                "calls_by_tier": shown_result.cost.get("calls_by_tier", {}),
                "status": shown_result.status,
            },
            "hidden_arm": {
                "scaffolds": len(hidden_result.scaffolds),
                "batches": len(hidden_result.batches),
                "uncovered_counts_by_revision": hidden_counts,
                "uncovered_entities_by_revision": [
                    _uncovered_entities(s, dev_a_entities) for s in hidden_result.scaffolds
                ],
                "calls_by_tier": hidden_result.cost.get("calls_by_tier", {}),
                "status": hidden_result.status,
            },
            "g1_on_shown_final_scaffold": (
                asdict(g1_shown_final) if g1_shown_final is not None else None
            ),
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck of ScaffoldLoopConfig.show_uncovered_entities only; no "
                "gate threshold, tau derivation, diff formula, or rubric criterion edited."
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
    print(f"shown arm (True):  scaffolds={len(shown_result.scaffolds)} "
          f"uncovered_counts={shown_counts} calls={shown_result.cost.get('calls_by_tier', {})}")
    print(f"hidden arm (False): scaffolds={len(hidden_result.scaffolds)} "
          f"uncovered_counts={hidden_counts} calls={hidden_result.cost.get('calls_by_tier', {})}")
    if g1_shown_final is not None:
        print(f"G1 on shown-arm final scaffold: passed={g1_shown_final.passed} "
              f"score={g1_shown_final.score}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
