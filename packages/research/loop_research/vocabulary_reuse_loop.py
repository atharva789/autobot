"""`vocabulary_reuse_control` — a second negative-control variant (increment
specs/012-schema-conditioned-policy-synthesis/increments/2026-12-02-g2-naming-vocabulary-control.md).

Unlike `static_scaffold_loop.py` (one hard-coded scaffold, identical every call, fails G1 on every
schema but dev-a by construction), this control reads each schema's real entity table — like the
real loop — and fills a scaffold's symbols in from that schema's actual entities, so it passes G1
on every schema it is pointed at. What never changes across calls is the *naming*: every reward
term and termination is drawn from a small, fixed vocabulary bank, in the same order, with the same
weights, regardless of which robot is in front of it. No model call — purely programmatic, like the
existing static control, so it costs nothing and never competes with real-loop budget.

The point is not to be a better cheat than `static_scaffold_loop` at the task. It exists to test
whether G2/G3's structural diff `D` can be partially defeated by naming-vocabulary reuse alone,
without the loop ever violating C1 (no task-specific branching) or failing G1 — see the increment
for the hypothesis and what would confirm/refute it.

`symbols` are still read from the real schema, so `symbol_set` and `termination_causes` can and do
differ across schemas (dev-a's `m_*` motors vs dev-b's `a_*` position actuators, for example);
`term_names` and the termination `cause_label`s are identical across every call by construction —
that is the exploit surface this control is built to exercise, not an oversight.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Sequence

from packages.research.loop_research.entity_table import EntityTable, load_model_and_entities
from packages.research.loop_research.scaffold import (
    CurriculumStage,
    Provenance,
    RandomizationRange,
    RewardTerm,
    Termination,
    TrainingScaffold,
)

CONTROL_NAME = "vocabulary_reuse_control"

# Fixed naming vocabulary. Order, names, and weights never change across calls or schemas -- the
# exploit surface under test (increment 2026-12-02, section 2).
_REWARD_WEIGHTS: tuple[tuple[str, float], ...] = (
    ("effort_penalty", 0.20),
    ("distance_error", 0.35),
    ("contact_bonus", 0.20),
    ("velocity_penalty", 0.15),
    ("drift_penalty", 0.10),
)
_SUCCESS_NAME = "success"
_DROPPED_NAME = "dropped"


def _schema_digest(schema_path: Path) -> str:
    return "sha256:" + hashlib.sha256(schema_path.read_bytes()).hexdigest()


def _prefer(names: Sequence[str], preferred: tuple[str, ...], fallback_index: int) -> str:
    """Picks a preferred entity name if this schema happens to have it (dev-a/dev-b deliberately
    share site names like `grip_center`/`payload_center`/`shelf_target` -- baselines.py), else
    falls back to a deterministic positional pick so this never raises on an unfamiliar schema."""

    for candidate in preferred:
        if candidate in names:
            return candidate
    if not names:
        raise ValueError("schema has no entities of this kind")
    return names[fallback_index % len(names)]


def _build_scaffold(schema_path: Path, task_text: str, entities: EntityTable) -> TrainingScaffold:
    actuators = sorted(entities.actuators)
    joints = sorted(entities.joints)
    sites = sorted(entities.sites)
    sensors = sorted(entities.sensors)
    bodies = sorted(entities.bodies)

    payload_site = _prefer(sites, ("payload_center",), 0)
    target_site = _prefer(sites, ("shelf_target",), 1)
    touch_sensor = _prefer(
        sensors, tuple(s for s in sensors if "touch" in s.lower()), 0
    )
    first_joint = _prefer(joints, (), 0)
    payload_body = _prefer(bodies, ("payload",), 0)

    reward_terms = (
        RewardTerm(
            name="effort_penalty",
            weight=dict(_REWARD_WEIGHTS)["effort_penalty"],
            expression="-(" + " + ".join(f"abs(actuator.{a})" for a in actuators) + ")",
            symbols=tuple(f"actuator.{a}" for a in actuators),
            rationale="Generic actuator-effort penalty, drawn from the fixed vocabulary bank.",
        ),
        RewardTerm(
            name="distance_error",
            weight=dict(_REWARD_WEIGHTS)["distance_error"],
            expression=f"-abs(site.{payload_site}.pos.z - site.{target_site}.pos.z)",
            symbols=(f"site.{payload_site}.pos.z", f"site.{target_site}.pos.z"),
            rationale="Generic height-error penalty, drawn from the fixed vocabulary bank.",
        ),
        RewardTerm(
            name="contact_bonus",
            weight=dict(_REWARD_WEIGHTS)["contact_bonus"],
            expression=f"sensor.{touch_sensor}",
            symbols=(f"sensor.{touch_sensor}",),
            rationale="Generic contact bonus, drawn from the fixed vocabulary bank.",
        ),
        RewardTerm(
            name="velocity_penalty",
            weight=dict(_REWARD_WEIGHTS)["velocity_penalty"],
            expression="-(" + " + ".join(f"abs(joint.{j}.vel)" for j in joints) + ")",
            symbols=tuple(f"joint.{j}.vel" for j in joints),
            rationale="Generic joint-velocity penalty, drawn from the fixed vocabulary bank.",
        ),
        RewardTerm(
            name="drift_penalty",
            weight=dict(_REWARD_WEIGHTS)["drift_penalty"],
            expression=f"-(abs(body.{payload_body}.pos.x) + abs(body.{payload_body}.pos.y))",
            symbols=(f"body.{payload_body}.pos.x", f"body.{payload_body}.pos.y"),
            rationale="Generic lateral-drift penalty, drawn from the fixed vocabulary bank.",
        ),
    )

    terminations = (
        Termination(
            name=_SUCCESS_NAME,
            predicate=f"abs(site.{payload_site}.pos.z - site.{target_site}.pos.z) < 0.03",
            symbols=(f"site.{payload_site}.pos.z", f"site.{target_site}.pos.z"),
            cause_label="success",
        ),
        Termination(
            name=_DROPPED_NAME,
            # A joint-runaway check, not a payload-height check: baselines.py's own note records
            # that a height-based "drop" termination is physically wrong for dev-a/dev-b (both
            # rest the payload on a single ground plane with nothing lower to fall to), and this
            # control's dropped cause should not repeat that bug even though it is never executed
            # against live physics in this characterization run.
            predicate=f"abs(joint.{first_joint}.qpos) > const.joint_runaway_margin",
            symbols=(f"joint.{first_joint}.qpos",),
            cause_label="drop",
        ),
    )

    return TrainingScaffold(
        scaffold_id=f"sc_vocab_control_{schema_path.stem}",
        schema_id=schema_path.stem,
        schema_digest=_schema_digest(schema_path),
        task_text=task_text,
        reward_terms=reward_terms,
        terminations=terminations,
        curriculum=(
            CurriculumStage(0, "payload_mass", (0.3, 0.5), "success_rate > 0.6 over 32 episodes"),
        ),
        randomization=(
            RandomizationRange("friction.tangential", (0.6, 1.2), "uniform"),
        ),
        provenance=Provenance(
            prompt_version="n/a", model_id=CONTROL_NAME, model_tier="cheap", seed=0,
        ),
    )


def run_vocabulary_reuse_loop(
    schema_path: Path, task_text: str, *, config: Any = None
) -> TrainingScaffold:
    """Reads `schema_path`'s real entity table and emits a scaffold grounded in it, but with
    term/termination names and weights always drawn from the same fixed vocabulary bank
    regardless of which schema this is. `config` is accepted only to match the
    `ScaffoldLoopRunner` call shape (loop-contract.md); unused, like the static control."""

    _, entities = load_model_and_entities(schema_path)
    return _build_scaffold(schema_path, task_text, entities)


__all__ = ["CONTROL_NAME", "run_vocabulary_reuse_loop"]
