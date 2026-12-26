"""Validation run for increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-26-reward-feedback-surfaced.md
and its manifest, experiments/queue/2026-12-26.yaml.

Not a new build-order step (build order is 7/8; step 8 remains externally blocked, plan.md §7 /
spec.md §2/§9). A different thread from the 2026-12-14..2026-12-24 stagnation/uncovered-entity
chain -- this mechanism is orthogonal to that one (it reads `batch.mean_reward`/
`.mean_reward_breakdown`, none of the stagnation mechanisms do), so it is tested alone: every
`ScaffoldLoopConfig` flag at its default except `show_reward_feedback` (True vs False), same
`max_revisions=3`/`episodes_per_batch=4`/`step_budget=60`/`seed=23` shape every prior recheck in
this project has used for comparability.

Unlike every prior recheck in this chain, the thing being checked (does the model's own free-text
`diagnosis` use the newly-surfaced reward numbers) is not stored on `TrainingScaffold` at all --
`_build_candidate` only ever consumes `reward_terms`/`terminations`/`curriculum`/`randomization`
(see `show_uncovered_entities`'s own docstring note on this exact fact, scaffold_loop.py). To
examine the model's own diagnosis text without fabricating it after the fact, this script wraps
`scaffold_loop._invoke` to capture every (prompt, raw_reply) pair for both arms as they happen,
real calls to the real local-substitute provider, nothing stubbed. Captured diagnoses are written
into this run's own `control.captured_diagnoses` field so the evidence is auditable from the
committed log, not just asserted in this script's printed summary.

Revision-prompt calls (as opposed to the one initial-prompt call or any compile-repair call,
neither of which asks for a "diagnosis") are identified by matching
`r"about to become revision (\\d+)"` in the captured prompt text itself -- robust to a repair call
landing in between, which `_REPAIR_PROMPT` calls never match (different template entirely, no
"diagnosis" key expected or produced). The `RolloutBatch` that motivated the call "about to become
revision N" is `result.batches[N-1]` (`run_scaffold_loop`'s own loop binds `batch = batches[-1]`
before building that exact prompt).

confirms_if (increment §4): at some revision, the show_reward_feedback=True arm's own diagnosis
text contains, verbatim, a 2-decimal-rounded numeral matching that revision's own
`batch.mean_reward` or one of `batch.mean_reward_breakdown`'s values, AND the matched (False) arm's
corresponding revision's diagnosis does not contain that same numeral (it never saw it -- any
appearance there would be coincidental, e.g. a small integer that happens to match for an unrelated
reason, which is exactly why the comparison is against the matched arm's own text, not an absolute
one-sided check).
refutes_if: every revision's True-arm diagnosis shows no such numeral, across the whole run.
inconclusive: neither arm produces a usable diagnosis-bearing revision call at all (e.g. both runs
abort before any revision prompt, or every call fails to parse) -- mirrors every prior recheck's
own "inconclusive" branch for an unmet precondition.

Usage:
    python -m packages.research.loop_research.increment_2026_12_26_recheck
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
from packages.research.loop_research.g1 import run_g1
from packages.research.loop_research.entity_table import load_model_and_entities
from packages.research.loop_research.scaffold import ExperimentRun, RolloutBatch
from packages.research.loop_research.scaffold_loop import ScaffoldLoopConfig, run_scaffold_loop

_RUNS_ROOT = Path(".runs/loop_research")
_TASK = "lift the payload to shelf height"

_SHARED_CONFIG_KWARGS = dict(max_revisions=3, episodes_per_batch=4, step_budget=60, seed=23)

_REVISION_PROMPT_MARKER = re.compile(r"about to become revision (\d+)")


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
    (prompt, raw_reply) pair as a side effect of the real `_invoke`, not a stub."""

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
    """(next_revision, captured_item) for every call whose prompt is a revision prompt (never the
    one initial-prompt call or a compile-repair call -- neither matches this marker)."""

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


_TRIVIAL_NUMERALS = {"0.0", "0.00", "0.0000"}


def _reward_numerals(mean_reward: float, breakdown: dict) -> dict[str, str]:
    """Label -> exact string for mean_reward and each breakdown entry, formatted EXACTLY the way
    `scaffold_loop.py`'s `reward_feedback_line` renders them into the prompt
    (`f"{mean_reward:.4f}"` for the total, `json.dumps(round(v, 4))` for each breakdown value) --
    the specific, pre-registered textual signature this recheck looks for (increment §4).

    A first version of this function rounded to 2 decimals, not the 4 decimals the prompt
    actually renders (`-0.8165` vs. a searched-for `-0.82`), so no 4-decimal citation could ever
    match and the first live run of this script (committed as
    `.runs/loop_research/2026-12-26T14-29-38Z_increment-2026-12-26-recheck_a2fb06`) reported a
    false `refutes_if` -- caught by reading the captured `diagnosis` text directly, which quoted
    `-0.8165 per step` verbatim. Fixed here; `.runs/` history is append-only, so that run's own
    `run.json` is left as committed and a fresh, corrected run supersedes it (see the increment's
    §7 for the full account, including the bug)."""

    numerals = {"mean_total": f"{mean_reward:.4f}"}
    for name, value in breakdown.items():
        numerals[f"term:{name}"] = json.dumps(round(value, 4))
    return numerals


def _hits(diagnosis: str | None, numerals: dict[str, str]) -> list[str]:
    """Substring match against the exact rendered numeral, excluding trivial values (`"0.0"` is a
    literal substring of `"0.03"`, `"10.0"`, etc., so a `"0.0"` match proves nothing)."""

    if not diagnosis:
        return []
    return [
        label
        for label, numeral in numerals.items()
        if numeral not in _TRIVIAL_NUMERALS and numeral in diagnosis
    ]


def main() -> int:
    original_xml = DEV_A_SCHEMA.read_text()
    _, dev_a_entities = load_model_and_entities(DEV_A_SCHEMA)

    shown_config = ScaffoldLoopConfig(**_SHARED_CONFIG_KWARGS, show_reward_feedback=True)
    hidden_config = ScaffoldLoopConfig(**_SHARED_CONFIG_KWARGS, show_reward_feedback=False)

    started = time.time()
    shown_result, shown_captured = _run_capturing(shown_config)
    hidden_result, hidden_captured = _run_capturing(hidden_config)
    elapsed = round(time.time() - started, 2)

    shown_revision_calls = _revision_calls(shown_captured)
    hidden_revision_calls = _revision_calls(hidden_captured)
    hidden_diagnosis_by_revision = {
        rev: _diagnosis_text(item["reply"]) for rev, item in hidden_revision_calls
    }

    per_revision_checks = []
    for next_revision, item in shown_revision_calls:
        batch_index = next_revision - 1
        if batch_index < 0 or batch_index >= len(shown_result.batches):
            continue
        batch = shown_result.batches[batch_index]
        numerals = _reward_numerals(batch.mean_reward, batch.mean_reward_breakdown)
        shown_diag = _diagnosis_text(item["reply"])
        shown_hits = _hits(shown_diag, numerals)
        hidden_diag = hidden_diagnosis_by_revision.get(next_revision)
        hidden_hits = _hits(hidden_diag, numerals)
        per_revision_checks.append(
            {
                "revision": next_revision,
                "mean_reward": round(batch.mean_reward, 4),
                "mean_reward_breakdown": {k: round(v, 4) for k, v in batch.mean_reward_breakdown.items()},
                "numerals_checked": numerals,
                "shown_diagnosis": shown_diag,
                "hidden_diagnosis": hidden_diag,
                "shown_hits": shown_hits,
                "hidden_hits": hidden_hits,
                "confirmed_at_this_revision": bool(shown_hits) and not hidden_hits,
            }
        )

    g1_on_final_shown = run_g1(shown_result.scaffolds[-1], dev_a_entities) if shown_result.scaffolds else None
    g1_regressed = g1_on_final_shown is not None and not g1_on_final_shown.passed

    if not per_revision_checks:
        outcome = "inconclusive"
        outcome_detail = (
            f"show_reward_feedback arm status={shown_result.status}, "
            f"{len(shown_result.scaffolds)} scaffolds, {len(shown_revision_calls)} revision calls "
            "captured -- no revision call had a usable, in-range RolloutBatch to check against. No "
            "diagnosis text was available to evaluate either way."
        )
    else:
        any_confirmed = any(c["confirmed_at_this_revision"] for c in per_revision_checks)
        if any_confirmed and not g1_regressed:
            outcome = "confirms_if"
            outcome_detail = (
                f"At revision(s) {[c['revision'] for c in per_revision_checks if c['confirmed_at_this_revision']]}, "
                "the show_reward_feedback=True arm's own diagnosis text contained a numeral matching "
                "that revision's mean_reward or mean_reward_breakdown that the matched (False) arm's "
                f"corresponding diagnosis did not. per_revision_checks={per_revision_checks}. G1 did "
                f"not regress on the True arm's final scaffold (passed="
                f"{g1_on_final_shown.passed if g1_on_final_shown else None})."
            )
        else:
            outcome = "refutes_if"
            reasons = []
            if not any_confirmed:
                reasons.append(
                    "no revision's True-arm diagnosis contained a numeral matching that revision's "
                    f"own reward evidence that the False arm's corresponding diagnosis did not "
                    f"(per_revision_checks={per_revision_checks})"
                )
            if g1_regressed:
                reasons.append("G1 regressed on the True arm's final scaffold")
            outcome_detail = (
                "; ".join(reasons) + ". A valid, publishable negative result -- per the increment's "
                "own §4/§5, this would mean the model's free-text diagnosis does not demonstrably "
                "cite the newly-surfaced reward numbers even when they are shown to it, at least not "
                "in a way this numeral-matching check can detect; it does not mean the number did "
                "not influence the edit in some way this check cannot see (§5's own honest caveat)."
            )

    run_id = (
        time.strftime("%Y-%m-%dT%H-%M-%SZ", time.gmtime())
        + f"_increment-2026-12-26-recheck_{uuid.uuid4().hex[:6]}"
    )
    all_scaffolds = list(shown_result.scaffolds) + list(hidden_result.scaffolds)
    all_batches: list[RolloutBatch] = list(shown_result.batches) + list(hidden_result.batches)

    run = ExperimentRun(
        run_id=run_id,
        git_sha=_git_sha(),
        trigger="routine",
        status="completed",
        scaffolds=tuple(s.scaffold_id for s in all_scaffolds),
        batches=tuple(b.batch_id for b in all_batches),
        gates=(g1_on_final_shown,) if g1_on_final_shown is not None else (),
        cost={
            "usd_total": 0.0,
            "usd_ceiling": shown_config.usd_ceiling,
            "ceiling_hit": False,
            "calls_by_tier": {
                "show_reward_feedback_arm": shown_result.cost.get("calls_by_tier", {}),
                "matched_arm": hidden_result.cost.get("calls_by_tier", {}),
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
            "cheap_model": shown_config.cheap_model,
            "frontier_model": shown_config.frontier_model,
            "shared_config": _SHARED_CONFIG_KWARGS,
            "dev_a_schema_digest": _digest(original_xml),
        },
        control={
            "increment": (
                "specs/012-schema-conditioned-policy-synthesis/increments/"
                "2026-12-26-reward-feedback-surfaced.md"
            ),
            "queue_manifest": "experiments/queue/2026-12-26.yaml",
            "show_reward_feedback_arm": {
                "scaffolds": len(shown_result.scaffolds),
                "batches": len(shown_result.batches),
                "status": shown_result.status,
                "calls_by_tier": shown_result.cost.get("calls_by_tier", {}),
            },
            "matched_arm": {
                "scaffolds": len(hidden_result.scaffolds),
                "batches": len(hidden_result.batches),
                "status": hidden_result.status,
                "calls_by_tier": hidden_result.cost.get("calls_by_tier", {}),
            },
            "per_revision_checks": per_revision_checks,
            "captured_diagnoses": {
                "show_reward_feedback_arm": [
                    {"next_revision": rev, "diagnosis": _diagnosis_text(item["reply"])}
                    for rev, item in shown_revision_calls
                ],
                "matched_arm": [
                    {"next_revision": rev, "diagnosis": _diagnosis_text(item["reply"])}
                    for rev, item in hidden_revision_calls
                ],
            },
            "g1_on_final_show_reward_feedback_scaffold": (
                asdict(g1_on_final_shown) if g1_on_final_shown is not None else None
            ),
            "confirms_if_met": outcome == "confirms_if",
            "refutes_if_met": outcome == "refutes_if",
            "outcome": outcome,
            "outcome_detail": outcome_detail,
            "note": (
                "single-dimension recheck of ScaffoldLoopConfig.show_reward_feedback only (every "
                "other flag at its default on both arms); no gate threshold, tau derivation, diff "
                "formula, or rubric criterion edited."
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
    print(f"show_reward_feedback arm: status={shown_result.status} scaffolds={len(shown_result.scaffolds)} "
          f"calls={shown_result.cost.get('calls_by_tier', {})}")
    print(f"matched arm:              status={hidden_result.status} scaffolds={len(hidden_result.scaffolds)} "
          f"calls={hidden_result.cost.get('calls_by_tier', {})}")
    print(f"per_revision_checks={per_revision_checks}")
    if g1_on_final_shown is not None:
        print(f"G1 on final show_reward_feedback-arm scaffold: passed={g1_on_final_shown.passed} "
              f"score={g1_on_final_shown.score}")
    print(f"outcome: {outcome} -- {outcome_detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
