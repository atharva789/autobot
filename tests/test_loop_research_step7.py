"""Step 7 -- the real loop (`scaffold_v1`), build order plan.md §7. Gate: "passes G1-G3 on dev
schemas." These tests exercise the loop deterministically against a stubbed model (no live CLI
call, no network, no wall-clock dependency on a real provider's latency) so they run in ordinary
CI. `step7_run.py` is what actually points this loop at the real local `claude-code` provider and
produces the committed run log the G1-G3 gate claim rests on.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from packages.research.loop_research import scaffold_loop
from packages.research.loop_research.baselines import DEV_A_SCHEMA
from packages.research.loop_research.entity_table import load_model_and_entities
from packages.research.loop_research.scaffold import Provenance, RewardTerm, Termination, TrainingScaffold
from packages.research.loop_research.scaffold_loop import (
    LoopCallError,
    NamingConstraintError,
    ScaffoldLoopConfig,
    _check_name_anchoring,
    _check_name_uniqueness,
    _generate_revision,
    _uncovered_entities,
    run_scaffold_loop,
)
from packages.research.loop_research.structural_diff import normalized_weight_distance, term_names

_TASK = "lift the payload to shelf height"


class _FakeReply:
    def __init__(self, content: str) -> None:
        self.content = content


def _initial_reply_json() -> dict:
    return {
        "reward_terms": [
            {
                # names below satisfy increment 2026-12-06: must equal "<role>__<leaf>" exactly,
                # <role> one of the eight closed-vocabulary tokens, <leaf> symbols[0]'s leaf entity
                "name": "progress__payload_center",
                "weight": 0.5,
                "expression": "-abs(site.payload_center.pos.z - site.shelf_target.pos.z)",
                "symbols": ["site.payload_center.pos.z", "site.shelf_target.pos.z"],
                "rationale": "close the height gap to the shelf",
            },
            {
                "name": "contact__s_touch_left",
                "weight": 0.2,
                "expression": "sensor.s_touch_left",
                "symbols": ["sensor.s_touch_left"],
                "rationale": "reward sustained contact",
            },
        ],
        "terminations": [
            {
                "name": "success_payload_center",
                "predicate": "abs(site.payload_center.pos.z - site.shelf_target.pos.z) < 0.03",
                "symbols": ["site.payload_center.pos.z", "site.shelf_target.pos.z"],
                "cause_label": "success",
            }
        ],
        "curriculum": [
            {"stage": 0, "parameter": "payload_mass", "range": [0.3, 0.5], "advance_when": "success_rate > 0.6 over 32 episodes"}
        ],
        "randomization": [
            {"parameter": "friction.tangential", "range": [0.6, 1.2], "distribution": "uniform"}
        ],
    }


def _revision_reply_json(*, restructure_required: bool = False) -> dict:
    return {
        "diagnosis": "most episodes timed out without contact; reach term is too weak",
        "restructure_required": restructure_required,
        "self_check": "every symbol below exists in the entity table",
        **_initial_reply_json(),
    }


def _stub_model(reply_json: dict):
    model = object.__new__(object)
    model.invoke = lambda prompt: _FakeReply(json.dumps(reply_json))
    return model


def test_c1_no_task_text_branching_in_loop_source() -> None:
    """Static guard on top of G2/G3's behavioral one: `task_text` must never appear on an
    `if`/`elif` line -- loop-contract.md C1, "a `if \"lift\" in task_text:` is a spec violation."""

    source = inspect.getsource(scaffold_loop)
    offending = [
        line.strip()
        for line in source.splitlines()
        if line.strip().startswith(("if ", "elif ")) and "task_text" in line
    ]
    assert offending == []


def test_run_completes_one_revision_against_a_stubbed_model() -> None:
    """Happy path: initial generation, one rollout, one revision call, all compiling against
    dev-a. Proves R2 (the revision carries motivating_batch_id), C4, and that the loop's own
    plumbing (parse -> construct -> compile -> rollout -> revise) works end to end."""

    config = ScaffoldLoopConfig(max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0)

    calls = [_initial_reply_json(), _revision_reply_json()]

    def fake_invoke(provider_model: str, prompt: str) -> str:
        return json.dumps(calls.pop(0))

    with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    assert len(result.scaffolds) == 2
    assert len(result.batches) == 1

    initial, revised = result.scaffolds
    assert initial.parent_scaffold_id is None
    assert initial.motivating_batch_id is None
    assert revised.parent_scaffold_id == initial.scaffold_id
    assert revised.motivating_batch_id == result.batches[0].batch_id
    assert result.cost["calls_by_tier"]["cheap"] == 2
    assert result.cost["calls_by_tier"]["frontier"] == 0


def test_restructure_required_escalates_to_frontier_tier() -> None:
    """C6: escalation happens only when the cheap-tier reply itself asks for it, and costs one
    extra call for that revision -- logged, not silent."""

    replies = iter(
        [
            ("claude-code/haiku", json.dumps(_revision_reply_json(restructure_required=True))),
            ("claude-code/sonnet", json.dumps(_revision_reply_json(restructure_required=False))),
        ]
    )

    def fake_invoke(provider_model: str, prompt: str) -> str:
        expected_provider, content = next(replies)
        assert provider_model == expected_provider
        return content

    config = ScaffoldLoopConfig()
    with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
        parsed, tier, calls = _generate_revision("prompt", config, allow_escalation=True)

    assert tier == "frontier"
    assert calls == ["cheap", "frontier"]
    assert parsed["restructure_required"] is False


def test_restructure_required_ignored_when_escalation_disallowed() -> None:
    """Revision 0 (the initial generation) has no diagnosis to escalate from -- `allow_escalation`
    is False there regardless of what the reply claims."""

    def fake_invoke(provider_model: str, prompt: str) -> str:
        assert provider_model == "claude-code/haiku"
        return json.dumps(_revision_reply_json(restructure_required=True))

    config = ScaffoldLoopConfig()
    with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
        parsed, tier, calls = _generate_revision("prompt", config, allow_escalation=False)

    assert tier == "cheap"
    assert calls == ["cheap"]


def test_cost_ceiling_aborts_before_any_call() -> None:
    """C5: usd_ceiling is checked before every call. A pre-exhausted ceiling (0.0, the honest
    starting balance) aborts immediately with zero scaffolds and no call made -- never raises."""

    config = ScaffoldLoopConfig(usd_ceiling=0.0)

    def fail_if_called(*args, **kwargs):
        raise AssertionError("must not call the model once the ceiling is already exhausted")

    with patch.object(scaffold_loop, "_invoke", side_effect=fail_if_called):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "aborted_cost"
    assert result.scaffolds == ()
    assert result.batches == ()
    assert result.cost["ceiling_hit"] is True


def test_malformed_reply_aborts_with_error_status_not_an_exception() -> None:
    """A model call that returns unparseable content is a `LoopCallError`/parse failure the loop
    must record, not propagate -- C5's "never raises" spirit applies to any expected failure mode,
    not only the cost ceiling."""

    config = ScaffoldLoopConfig()

    with patch.object(scaffold_loop, "_invoke", return_value="not json at all"):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "aborted_error"
    assert result.scaffolds == ()
    assert "error" in result.cost


def test_fabricated_symbol_reply_aborts_at_compile_not_recorded() -> None:
    """spec.md §3: "compiles to a MuJoCo environment or it is rejected." A reply citing an entity
    that doesn't exist on this schema must not be recorded as a scaffold at all."""

    bad = _initial_reply_json()
    bad["reward_terms"][0]["expression"] = "body.torso.pos.z"
    bad["reward_terms"][0]["symbols"] = ["body.torso.pos.z"]
    bad["reward_terms"][0]["name"] = "lift_torso"  # keep naming constraint satisfied; isolate the
    # fabricated-entity failure this test is actually about from increment 2026-12-04's check

    config = ScaffoldLoopConfig()
    with patch.object(scaffold_loop, "_invoke", return_value=json.dumps(bad)):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "aborted_error"
    assert result.scaffolds == ()
    assert "compile" in result.cost["error"]


def test_whitelist_violating_expression_aborts_gracefully_not_a_crash() -> None:
    """Regression: `expr.py` raises `ExpressionError` (a `ValueError` sibling of
    `CompilationError`, not a subclass of it) for a function name outside its whitelist
    (abs/clamp/max/min). Found running this loop for real against dev-b -- a live reply used a
    function outside that set and crashed the whole script uncaught, because only
    `CompilationError` was caught at the compile-check site."""

    bad = _initial_reply_json()
    bad["reward_terms"][0]["expression"] = "sqrt(site.payload_center.pos.z)"
    bad["reward_terms"][0]["symbols"] = ["site.payload_center.pos.z"]

    config = ScaffoldLoopConfig()
    with patch.object(scaffold_loop, "_invoke", return_value=json.dumps(bad)):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "aborted_error"
    assert result.scaffolds == ()
    assert "compile" in result.cost["error"]


def test_provider_resolution_failure_raises_loop_call_error() -> None:
    with pytest.raises(LoopCallError):
        scaffold_loop._invoke("not-a-valid-spec", "prompt")


def test_compile_error_repair_recovers_within_the_same_revision() -> None:
    """New 2026-08-10: closes step 7's remaining exit-criterion-2 gap (routines/registry.md
    2026-08-09 -- the G2 dof_removed permutation aborted with no scaffold because a reply
    referencing an unbound const.* was discarded with no feedback). The first reply is the same
    unbound-const mistake as the regression test above; the second (repair) reply fixes it by
    adding a matching randomization entry. The loop must recover within this one revision -- no
    extra scaffold/batch, one extra logged 'cheap' call."""

    bad = _initial_reply_json()
    bad["reward_terms"][0]["expression"] = "const.table_height - site.payload_center.pos.z"
    bad["reward_terms"][0]["symbols"] = ["const.table_height", "site.payload_center.pos.z"]
    bad["reward_terms"][0]["name"] = "progress__table_height"  # keep naming constraint satisfied;
    # isolate the unbound-const failure this test is about from the 2026-12-04/2026-12-06 checks

    fixed = _initial_reply_json()
    fixed["randomization"] = [
        {"parameter": "friction.tangential", "range": [0.6, 1.2], "distribution": "uniform"},
        {"parameter": "const.table_height", "range": [0.08, 0.1], "distribution": "uniform"},
    ]
    fixed["reward_terms"][0]["expression"] = "const.table_height - site.payload_center.pos.z"
    fixed["reward_terms"][0]["symbols"] = ["const.table_height", "site.payload_center.pos.z"]
    fixed["reward_terms"][0]["name"] = "progress__table_height"

    replies = iter([json.dumps(bad), json.dumps(fixed)])
    calls_made: list[str] = []

    def fake_invoke(provider_model: str, prompt: str) -> str:
        calls_made.append(provider_model)
        return next(replies)

    config = ScaffoldLoopConfig(max_revisions=0, max_compile_retries=1)
    with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    assert len(result.scaffolds) == 1
    assert calls_made == ["claude-code/haiku", "claude-code/haiku"]
    assert result.cost["calls_by_tier"]["cheap"] == 2
    assert result.cost["calls_by_tier"]["compile_repairs"] == 1


def test_compile_error_repair_gives_up_after_max_retries() -> None:
    """The bound is real: a model that keeps making the same mistake past max_compile_retries
    still ends in an honest aborted_error, not an infinite or unbounded retry loop."""

    bad = _initial_reply_json()
    bad["reward_terms"][0]["expression"] = "const.table_height - site.payload_center.pos.z"
    bad["reward_terms"][0]["symbols"] = ["const.table_height", "site.payload_center.pos.z"]
    bad["reward_terms"][0]["name"] = "progress__table_height"  # keep naming constraint satisfied;
    # isolate the unbound-const failure this test is about from the 2026-12-04/2026-12-06 checks

    call_count = 0

    def fake_invoke(provider_model: str, prompt: str) -> str:
        nonlocal call_count
        call_count += 1
        return json.dumps(bad)

    config = ScaffoldLoopConfig(max_compile_retries=2)
    with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "aborted_error"
    assert result.scaffolds == ()
    assert call_count == 3  # initial + 2 repair attempts, then give up
    assert "2 repair attempt(s)" in result.cost["error"]


def test_unbound_const_reference_aborts_gracefully_not_a_crash() -> None:
    """Regression: `mujoco_compiler.compile_scaffold`'s construction only compiles an
    expression's syntax tree, it does not evaluate it -- a reward term citing `const.*` with no
    matching `randomization` entry passes construction and only raises on the first real
    `.step()`, deep inside a rollout with no enclosing try/except. Found while running this loop
    for real against dev-a (a live reply referenced `const.table_height` with no randomization
    entry for it) -- without this check the loop crashes instead of recording an honest
    `aborted_error` for that revision."""

    bad = _initial_reply_json()
    bad["reward_terms"][0]["expression"] = "const.table_height - site.payload_center.pos.z"
    bad["reward_terms"][0]["symbols"] = ["const.table_height", "site.payload_center.pos.z"]
    bad["reward_terms"][0]["name"] = "progress__table_height"  # keep naming constraint satisfied;
    # isolate the unbound-const failure this test is about from the 2026-12-04/2026-12-06 checks

    config = ScaffoldLoopConfig()
    with patch.object(scaffold_loop, "_invoke", return_value=json.dumps(bad)):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "aborted_error"
    assert result.scaffolds == ()
    assert "compile" in result.cost["error"]


def _candidate_with_reward_term_name(name: str):
    reply = _initial_reply_json()
    reply["reward_terms"][0]["name"] = name
    return scaffold_loop._build_candidate(
        reply,
        "cheap",
        ScaffoldLoopConfig(),
        schema_path=DEV_A_SCHEMA,
        schema_digest="sha256:test",
        task_text=_TASK,
        parent_id=None,
        motivating_batch_id=None,
    )


def test_name_anchoring_accepts_a_name_ending_in_its_own_leaf_symbol() -> None:
    """Increment 2026-12-06: a reward-term name that equals "<role>__<leaf>" exactly, with role
    one of the eight closed-vocabulary tokens and leaf symbols[0]'s leaf entity, passes
    unconditionally -- this is a formatting check, not a new gate with its own score."""

    scaffold = scaffold_loop._build_candidate(
        _initial_reply_json(),
        "cheap",
        ScaffoldLoopConfig(),
        schema_path=DEV_A_SCHEMA,
        schema_digest="sha256:test",
        task_text=_TASK,
        parent_id=None,
        motivating_batch_id=None,
    )
    _check_name_anchoring(scaffold)  # must not raise


def test_name_anchoring_rejects_a_name_not_ending_in_its_own_leaf_symbol() -> None:
    # symbols[0] leaf is payload_center; this name doesn't end in it at all.
    scaffold = _candidate_with_reward_term_name("lift_shelf_target")
    with pytest.raises(NamingConstraintError, match="payload_center"):
        _check_name_anchoring(scaffold)


def test_name_anchoring_rejects_a_free_form_prefix_even_when_it_ends_in_the_leaf() -> None:
    """The exact behavior 2026-12-06 tightens versus 2026-12-04: a name that DOES end in the
    right leaf, with a double-underscore separator, but whose role token is not one of the eight
    closed-vocabulary tokens -- 2026-12-04's suffix-only rule would have accepted this; 2026-12-06
    must not."""

    scaffold = _candidate_with_reward_term_name("lift__payload_center")  # "lift" not in vocabulary
    with pytest.raises(NamingConstraintError, match="'<role>__payload_center' exactly"):
        _check_name_anchoring(scaffold)


def test_name_anchoring_rejects_wrong_separator() -> None:
    scaffold = _candidate_with_reward_term_name("progress_payload_center")  # single underscore
    with pytest.raises(NamingConstraintError, match="payload_center"):
        _check_name_anchoring(scaffold)


def test_name_anchoring_rejects_trailing_text_after_the_leaf() -> None:
    scaffold = _candidate_with_reward_term_name("progress__payload_center_zone")
    with pytest.raises(NamingConstraintError, match="payload_center"):
        _check_name_anchoring(scaffold)


def test_name_anchoring_accepts_every_closed_vocabulary_role() -> None:
    for role in scaffold_loop._REWARD_TERM_ROLE_TOKENS:
        scaffold = _candidate_with_reward_term_name(f"{role}__payload_center")
        _check_name_anchoring(scaffold)  # must not raise for any of the eight


# --- increment 2026-12-08: reward-term name-collision guard ------------------------------------


def _candidate_with_colliding_reward_term_names():
    """Two reward terms whose `symbols[0]` share the same leaf entity (`payload_center`) and the
    same closed-vocabulary role (`progress`) -- 2026-12-06's rule anchors both legitimately, so
    `_check_name_anchoring` alone must not catch the resulting identical name. Structurally
    distinct terms (different axis of the same site pair), not a copy-paste duplicate."""

    reply = _initial_reply_json()
    reply["reward_terms"][1] = {
        "name": "progress__payload_center",  # collides with reward_terms[0]'s name below
        "weight": 0.3,
        "expression": "-abs(site.payload_center.pos.x - site.shelf_target.pos.x)",
        "symbols": ["site.payload_center.pos.x", "site.shelf_target.pos.x"],
        "rationale": "also close the horizontal gap -- a structurally distinct term",
    }
    return scaffold_loop._build_candidate(
        reply,
        "cheap",
        ScaffoldLoopConfig(),
        schema_path=DEV_A_SCHEMA,
        schema_digest="sha256:test",
        task_text=_TASK,
        parent_id=None,
        motivating_batch_id=None,
    )


def test_name_uniqueness_rejects_a_within_scaffold_collision() -> None:
    scaffold = _candidate_with_colliding_reward_term_names()
    _check_name_anchoring(scaffold)  # both terms individually anchor correctly
    with pytest.raises(NamingConstraintError, match="progress__payload_center"):
        _check_name_uniqueness(scaffold)


def test_name_uniqueness_accepts_all_unique_names() -> None:
    scaffold = scaffold_loop._build_candidate(
        _initial_reply_json(),  # "progress__payload_center" and "contact__s_touch_left": distinct
        "cheap",
        ScaffoldLoopConfig(),
        schema_path=DEV_A_SCHEMA,
        schema_digest="sha256:test",
        task_text=_TASK,
        parent_id=None,
        motivating_batch_id=None,
    )
    _check_name_uniqueness(scaffold)  # must not raise


def test_colliding_reward_term_names_corrupt_term_names_and_weight_distance() -> None:
    """Regression test for the bug the guard prevents (increment 2026-12-08 §1), built directly
    against structural_diff.py -- independent of scaffold_loop.py/_check_name_uniqueness, so this
    documents the corruption mechanism is real on structural_diff.py as committed, whether or not
    the guard is ever bypassed."""

    colliding = TrainingScaffold(
        scaffold_id="sc_collision",
        schema_id="dev-a",
        schema_digest="sha256:test",
        task_text=_TASK,
        reward_terms=(
            RewardTerm("progress__payload_center", 0.5, "const.a", ("const.a",), "r1"),
            RewardTerm("progress__payload_center", 0.3, "const.b", ("const.b",), "r2"),
        ),
        terminations=(Termination("t", "const.a > 0", ("const.a",), "success"),),
        curriculum=(),
        randomization=(),
        provenance=Provenance(prompt_version="v1", model_id="m", model_tier="cheap", seed=1),
    )
    # Construction alone does not reject this: scaffold.py's invariants are deliberately not
    # touched by this increment (§2 -- out of scope for the data model, not for the loop).
    assert len(colliding.reward_terms) == 2

    # term_names(): two distinct reward terms collapse to one frozenset element.
    assert term_names(colliding) == frozenset({"progress__payload_center"})

    # normalized_weight_distance()'s own `{t.name: t.weight for t in a.reward_terms}`
    # comprehension, reproduced verbatim: the 0.5 weight of reward_terms[0] is silently
    # overwritten by 0.3 before any comparison runs.
    weights = {t.name: t.weight for t in colliding.reward_terms}
    assert weights == {"progress__payload_center": 0.3}


def test_termination_naming_rule_is_unchanged_suffix_only() -> None:
    """Terminations keep 2026-12-04's looser rule: `structural_diff.py`'s `term_names()` reads
    only reward terms, so a termination's exact name has no effect on D and is not tightened."""

    reply = _initial_reply_json()
    # free-form prefix, no closed-vocabulary role required -- symbols[0] leaf is payload_center
    reply["terminations"][0]["name"] = "shelf_reached_after_payload_center"
    scaffold = scaffold_loop._build_candidate(
        reply,
        "cheap",
        ScaffoldLoopConfig(),
        schema_path=DEV_A_SCHEMA,
        schema_digest="sha256:test",
        task_text=_TASK,
        parent_id=None,
        motivating_batch_id=None,
    )
    _check_name_anchoring(scaffold)  # must not raise


def test_unanchored_name_reply_aborts_at_compile_via_the_real_loop() -> None:
    """End-to-end: a reply that violates the naming constraint takes the same repair-then-abort
    path as any other `_SCAFFOLD_COMPILE_ERRORS` -- never a silently-accepted scaffold."""

    bad = _initial_reply_json()
    bad["reward_terms"][0]["name"] = "lift_shelf_target"  # does not end in "payload_center"

    config = ScaffoldLoopConfig(max_compile_retries=0)
    with patch.object(scaffold_loop, "_invoke", return_value=json.dumps(bad)):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "aborted_error"
    assert result.scaffolds == ()
    assert "compile" in result.cost["error"]
    assert "payload_center" in result.cost["error"]


# Increment 2026-12-10 -- evidence-based revision stop (ScaffoldLoopConfig.success_stop_threshold).


def _stub_batch(success_rate: float, *, batch_id: str) -> "RolloutBatch":
    from packages.research.loop_research.scaffold import RolloutBatch

    return RolloutBatch(
        batch_id=batch_id,
        scaffold_id="sc_stub",
        episodes=4,
        step_budget=40,
        success_rate=success_rate,
        termination_histogram={"success": 4} if success_rate >= 1.0 else {"timeout": 4},
        contact_events={},
        joint_saturation={},
        seed=0,
        wall_clock_s=0.01,
    )


def test_success_stop_threshold_none_preserves_existing_behavior() -> None:
    """Confirms_if (a): with the new field left at its default (`None`), the loop must behave
    identically to how it did before this field existed -- the explicit-`None` and default-`None`
    runs below are byte-for-byte comparable, same seed, same stubbed replies."""

    def run(config: ScaffoldLoopConfig) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
        with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))):
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    default_result = run(ScaffoldLoopConfig(max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0))
    explicit_none_result = run(
        ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0, success_stop_threshold=None
        )
    )

    assert default_result.status == explicit_none_result.status == "completed"
    assert len(default_result.scaffolds) == len(explicit_none_result.scaffolds) == 3
    assert len(default_result.batches) == len(explicit_none_result.batches) == 2
    assert default_result.cost["calls_by_tier"] == explicit_none_result.cost["calls_by_tier"]


def test_success_stop_threshold_stops_before_max_revisions() -> None:
    """Confirms_if (b): a stubbed batch sequence whose very first batch already meets the
    threshold must stop the loop immediately, well short of `max_revisions`."""

    calls = [_initial_reply_json()] + [_revision_reply_json() for _ in range(5)]

    def fake_invoke(*_args: object) -> str:
        return json.dumps(calls.pop(0))

    def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
        return _stub_batch(1.0, batch_id=batch_id)

    config = ScaffoldLoopConfig(
        max_revisions=4, episodes_per_batch=4, step_budget=40, seed=0, success_stop_threshold=0.95
    )
    with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke), patch.object(
        scaffold_loop, "run_batch", side_effect=fake_run_batch
    ):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    assert len(result.batches) == 1  # stopped right after the first (high-success) batch
    assert len(result.scaffolds) == 1  # never generated a second revision
    assert result.batches[0].success_rate >= config.success_stop_threshold


def test_success_stop_threshold_uses_strictly_fewer_calls_than_a_matched_non_stopping_run() -> None:
    """Confirms_if (c): against an identical matched run with `success_stop_threshold=None`, the
    early-stopping run logs strictly fewer model calls and strictly fewer scaffolds."""

    def run(threshold: float | None) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json()] + [_revision_reply_json() for _ in range(5)]

        def fake_invoke(*_args: object) -> str:
            return json.dumps(calls.pop(0))

        def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
            return _stub_batch(1.0, batch_id=batch_id)

        config = ScaffoldLoopConfig(
            max_revisions=4, episodes_per_batch=4, step_budget=40, seed=0, success_stop_threshold=threshold
        )
        with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke), patch.object(
            scaffold_loop, "run_batch", side_effect=fake_run_batch
        ):
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    stopped, full = run(0.95), run(None)

    stopped_calls = sum(stopped.cost["calls_by_tier"].get(t, 0) for t in ("cheap", "frontier"))
    full_calls = sum(full.cost["calls_by_tier"].get(t, 0) for t in ("cheap", "frontier"))
    assert stopped_calls < full_calls
    assert len(stopped.scaffolds) < len(full.scaffolds)
    assert full.status == "completed"  # the matched run must actually reach max_revisions


# ---------------------------------------------------------------------------------------------
# Increment 2026-12-14 -- stagnation-triggered tier escalation.
#
# `_revision_reply_json()` spreads `**_initial_reply_json()` unchanged by default, so every
# existing fixture reply already yields a child scaffold structurally identical to its parent
# (D=0.0) -- exactly the stagnant shape the increment's own grounding found in the one historical
# self-report escalation. That makes these fixtures a deterministic trigger for the new check with
# no new fixture needed.
# ---------------------------------------------------------------------------------------------


def test_generate_revision_force_frontier_skips_self_report_and_logs_frontier_stagnation() -> None:
    """Unit-level: `force_frontier` calls the frontier model unconditionally -- no cheap call, no
    `restructure_required` check -- and its call is logged as `"frontier_stagnation"`, not
    `"frontier"`, even though the `tier` it returns is the real `ModelTier` ("frontier")."""

    def fake_invoke(provider_model: str, prompt: str) -> str:
        assert provider_model == "claude-code/sonnet"
        return json.dumps(_revision_reply_json(restructure_required=False))

    config = ScaffoldLoopConfig()
    with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
        parsed, tier, calls = _generate_revision(
            "prompt", config, allow_escalation=False, force_frontier=True
        )

    assert tier == "frontier"
    assert calls == ["frontier_stagnation"]


def test_stagnation_escalation_requires_a_tau_before_any_call() -> None:
    """ScaffoldLoopConfig docstring / increment 2026-12-14: `stagnation_tau=None` with the flag on
    must fail fast, before any model call -- never silently behave as if the check can't fire."""

    config = ScaffoldLoopConfig(stagnation_escalation=True, stagnation_tau=None)
    with patch.object(scaffold_loop, "_invoke", side_effect=AssertionError("must not be called")):
        with pytest.raises(ValueError, match="stagnation_tau"):
            run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)


def test_stagnation_escalation_false_preserves_existing_behavior() -> None:
    """Confirms_if (a), mirroring `success_stop_threshold`'s own 2026-12-10 proof: at the default
    (`False`), today's change must be byte-for-byte inert."""

    def run(config: ScaffoldLoopConfig) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
        with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))):
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    default_result = run(ScaffoldLoopConfig(max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0))
    explicit_false_result = run(
        ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0, stagnation_escalation=False
        )
    )

    assert default_result.status == explicit_false_result.status == "completed"
    assert default_result.cost["calls_by_tier"] == explicit_false_result.cost["calls_by_tier"]
    assert "frontier_stagnation" not in default_result.cost["calls_by_tier"]


def test_stagnation_escalation_fires_on_a_candidate_identical_to_its_parent() -> None:
    """Confirms the mechanism can fire at all: the stubbed revision reply is structurally
    identical to its parent (D=0.0, below any positive tau), so with the flag on the loop must
    force exactly one frontier regeneration, logged in the new bucket, and the accepted candidate
    must be the frontier-produced one."""

    calls = [
        _initial_reply_json(),
        _revision_reply_json(),  # cheap call for the revision -- identical structure, D=0
        _revision_reply_json(),  # forced frontier regeneration's reply
    ]

    def fake_invoke(provider_model: str, prompt: str) -> str:
        return json.dumps(calls.pop(0))

    config = ScaffoldLoopConfig(
        max_revisions=1,
        episodes_per_batch=2,
        step_budget=40,
        seed=0,
        stagnation_escalation=True,
        stagnation_tau=0.0278,  # the committed tau (.runs/loop_research/2026-08-06T.../run.json)
    )
    with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    assert result.cost["calls_by_tier"]["frontier_stagnation"] == 1
    assert result.cost["calls_by_tier"]["cheap"] == 2  # initial + the stagnant cheap attempt
    assert result.cost["calls_by_tier"]["frontier"] == 0  # self-report path never fired
    revised = result.scaffolds[1]
    assert revised.provenance.model_tier == "frontier"


def test_stagnation_check_skipped_when_self_report_already_escalated_this_revision() -> None:
    """The condition is `tier == "cheap"`: if self-report already escalated this same revision to
    the frontier tier, the stagnation check must not fire a second, redundant frontier call even
    though the self-report-produced candidate is itself stagnant relative to its parent."""

    replies = [
        _initial_reply_json(),
        _revision_reply_json(restructure_required=True),  # cheap call: asks to escalate
        _revision_reply_json(restructure_required=False),  # self-report frontier call, still D=0
    ]

    def fake_invoke(provider_model: str, prompt: str) -> str:
        return json.dumps(replies.pop(0))

    config = ScaffoldLoopConfig(
        max_revisions=1,
        episodes_per_batch=2,
        step_budget=40,
        seed=0,
        stagnation_escalation=True,
        stagnation_tau=0.5,  # generous -- would fire if the check ran at all
    )
    with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.cost["calls_by_tier"]["frontier"] == 1
    assert result.cost["calls_by_tier"].get("frontier_stagnation", 0) == 0


def test_stagnation_escalation_costs_exactly_one_more_call_than_a_matched_run() -> None:
    """Module docstring: 'at most one extra call for this revision, the same shape the existing
    self-report path already has.' Against a matched run with the flag off, the escalating run
    must log exactly one additional call -- not two, not an unbounded repair loop."""

    def run(stagnation_escalation: bool) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
        with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))):
            config = ScaffoldLoopConfig(
                max_revisions=1,
                episodes_per_batch=2,
                step_budget=40,
                seed=0,
                stagnation_escalation=stagnation_escalation,
                stagnation_tau=0.0278,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    off, on = run(False), run(True)

    def _total(result: scaffold_loop.ScaffoldLoopResult) -> int:
        return sum(result.cost["calls_by_tier"].get(t, 0) for t in ("cheap", "frontier", "frontier_stagnation"))

    assert off.status == on.status == "completed"
    assert _total(on) == _total(off) + 1


def test_stagnation_fired_at_revisions_attributes_the_firing_to_its_revision_index() -> None:
    """Diagnostic-only field added alongside the mechanism: lets a recheck attribute a specific
    D(parent, child) to a specific firing rather than only a run-wide `frontier_stagnation`
    total. `[]` by default (every existing/false-flag call site), `[1]` here because revision 0
    is the initial generation (no parent to compare against -- the check requires `current is not
    None`) and revision 1 is the first one with a parent, which is stagnant by fixture
    construction."""

    calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]

    def fake_invoke(provider_model: str, prompt: str) -> str:
        return json.dumps(calls.pop(0))

    config = ScaffoldLoopConfig(
        max_revisions=1,
        episodes_per_batch=2,
        step_budget=40,
        seed=0,
        stagnation_escalation=True,
        stagnation_tau=0.0278,
    )
    with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.cost["stagnation_fired_at_revisions"] == [1]


def test_stagnation_fired_at_revisions_empty_at_default() -> None:
    config = ScaffoldLoopConfig(max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0)
    calls = [_initial_reply_json(), _revision_reply_json()]
    with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.cost["stagnation_fired_at_revisions"] == []


# ---------------------------------------------------------------------------------------------
# Increment 2026-12-16 -- ground-truth entity-coverage feedback.
# ---------------------------------------------------------------------------------------------


def _scaffold_from_initial_reply() -> TrainingScaffold:
    reply = _initial_reply_json()
    return TrainingScaffold(
        scaffold_id="sc_test",
        schema_id="dev-a",
        schema_digest="sha256:test",
        task_text=_TASK,
        reward_terms=tuple(RewardTerm(**t) for t in reply["reward_terms"]),
        terminations=tuple(Termination(**t) for t in reply["terminations"]),
        curriculum=(),
        randomization=(),
        provenance=Provenance(prompt_version="v1", model_id="test", model_tier="cheap", seed=0),
    )


def test_uncovered_entities_computes_schema_minus_referenced() -> None:
    """Pure function, no model call. `_initial_reply_json()`'s fixture scaffold references
    `payload_center`/`shelf_target` (sites) and `s_touch_left` (sensor) only -- every joint and
    actuator, dev-a's third site (`grip_center`), and the two remaining sensors (`s_payload_pos`,
    `s_target_pos`) must all come back uncovered, matching the increment's §1 table's shape for
    dev-a (most sensors unreferenced despite G1 passing)."""

    _, entities = load_model_and_entities(DEV_A_SCHEMA)
    uncovered = _uncovered_entities(_scaffold_from_initial_reply(), entities)

    assert set(uncovered["joint"]) == set(entities.joints)  # no joint is referenced at all
    assert set(uncovered["site"]) == {"grip_center"}
    assert set(uncovered["actuator"]) == set(entities.actuators)  # no actuator referenced
    assert set(uncovered["sensor"]) == set(entities.sensors) - {"s_touch_left"}


def test_uncovered_entities_empty_when_every_entity_is_referenced() -> None:
    _, entities = load_model_and_entities(DEV_A_SCHEMA)
    all_symbols = tuple(
        f"{kind}.{name}"
        for kind, names in (
            ("joint", entities.joints),
            ("site", entities.sites),
            ("actuator", entities.actuators),
            ("sensor", entities.sensors),
        )
        for name in names
    )
    scaffold = TrainingScaffold(
        scaffold_id="sc_test_full",
        schema_id="dev-a",
        schema_digest="sha256:test",
        task_text=_TASK,
        reward_terms=(
            RewardTerm(
                name="progress__all", weight=1.0, expression="0.0", symbols=all_symbols,
                rationale="references every entity so nothing is uncovered",
            ),
        ),
        terminations=(
            Termination(
                name="timeout_all", predicate="0.0", symbols=all_symbols, cause_label="timeout"
            ),
        ),
        curriculum=(),
        randomization=(),
        provenance=Provenance(prompt_version="v1", model_id="test", model_tier="cheap", seed=0),
    )

    assert _uncovered_entities(scaffold, entities) == {}


def test_show_uncovered_entities_false_preserves_existing_behavior() -> None:
    """Mirrors `stagnation_escalation`'s/`success_stop_threshold`'s own proof pattern: at the
    default (`False`), today's change must be byte-for-byte inert, including the exact prompt text
    sent to the model."""

    captured_prompts: list[str] = []

    def run(config: ScaffoldLoopConfig) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json()]

        def fake_invoke(provider_model: str, prompt: str) -> str:
            captured_prompts.append(prompt)
            return json.dumps(calls.pop(0))

        with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    default_result = run(ScaffoldLoopConfig(max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0))
    default_prompts = list(captured_prompts)
    captured_prompts.clear()
    explicit_false_result = run(
        ScaffoldLoopConfig(
            max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0, show_uncovered_entities=False
        )
    )

    assert default_result.status == explicit_false_result.status == "completed"
    assert default_result.cost["calls_by_tier"] == explicit_false_result.cost["calls_by_tier"]
    assert default_prompts == captured_prompts
    assert "uncovered_entities" not in default_prompts[1]  # the revision prompt


def test_show_uncovered_entities_true_adds_ground_truth_to_the_revision_prompt_only() -> None:
    """The new evidence line must appear in the revision prompt (not the initial one) and must
    report the real uncovered set computed from the schema -- not the model's own `self_check`
    self-report, which this scaffold also makes a (truthful, in this fixture) claim about."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json()]

    def fake_invoke(provider_model: str, prompt: str) -> str:
        captured_prompts.append(prompt)
        return json.dumps(calls.pop(0))

    config = ScaffoldLoopConfig(
        max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0, show_uncovered_entities=True
    )
    with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    initial_prompt, revision_prompt = captured_prompts
    assert "uncovered_entities" not in initial_prompt
    assert "uncovered_entities" in revision_prompt

    _, entities = load_model_and_entities(DEV_A_SCHEMA)
    expected = _uncovered_entities(result.scaffolds[0], entities)
    assert json.dumps(expected) in revision_prompt
    assert "s_payload_pos" in revision_prompt and "s_target_pos" in revision_prompt


def test_show_uncovered_entities_adds_zero_model_calls() -> None:
    """Increment 2026-12-16 §2: "adds zero model calls either way (fattens the existing single
    revision call's prompt, per C6, rather than adding a new one)." Same call count as the matched
    `False` run."""

    def run(show: bool) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json()]
        with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))):
            config = ScaffoldLoopConfig(
                max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0,
                show_uncovered_entities=show,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    shown, hidden = run(True), run(False)
    assert shown.cost["calls_by_tier"] == hidden.cost["calls_by_tier"]


# ---------------------------------------------------------------------------------------------
# Increment 2026-12-18 -- stagnation self-diff feedback.
# ---------------------------------------------------------------------------------------------

_TAU = 0.0278  # the committed, derived tau (.runs/loop_research/2026-08-06T.../run.json)


def _revision_reply_json_with_tiny_weight_nudge() -> dict:
    """Same reward terms, symbols, and terminations as `_revision_reply_json` (so `term_names`,
    `symbol_set`, and `termination_causes` all stay at jaccard distance 0.0) -- only the first
    term's weight moves from 0.5 to 0.51. `normalized_weight_distance` = 0.01 / 2 = 0.005 (two
    common term names), so D(this, `_revision_reply_json()`) = 0.15 * 0.005 = 0.00075, comfortably
    below `_TAU` -- a stagnant edit where exactly one component (`weight_distance`) moved at all,
    the partial-flat case the 2026-12-20 component breakdown must distinguish from the
    everything-flat case."""

    reply = _revision_reply_json()
    reply["reward_terms"][0]["weight"] = 0.51
    return reply


def _revision_reply_json_with_different_names() -> dict:
    """Same symbols/weights/expressions as `_revision_reply_json`, different (still valid,
    closed-vocabulary) role tokens. Changes `term_names()` and leaves no common names for
    `normalized_weight_distance` to compare -- D(this, `_revision_reply_json()`) = 0.40*1.0 +
    0.15*1.0 = 0.55, comfortably above `_TAU`, with `symbol_set`/`termination_causes` unchanged
    (0 contribution from either) so the fixture is unambiguous about which components moved."""

    reply = _revision_reply_json()
    reply["reward_terms"][0]["name"] = "effort__payload_center"
    reply["reward_terms"][1]["name"] = "safety__s_touch_left"
    return reply


def test_stagnation_feedback_requires_a_tau_before_any_call() -> None:
    """Mirrors `stagnation_escalation`'s own proof: `stagnation_tau=None` with the flag on must
    fail fast, before any model call."""

    config = ScaffoldLoopConfig(stagnation_feedback=True, stagnation_tau=None)
    with patch.object(scaffold_loop, "_invoke", side_effect=AssertionError("must not be called")):
        with pytest.raises(ValueError, match="stagnation_tau"):
            run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)


def test_stagnation_feedback_false_preserves_existing_behavior() -> None:
    """Mirrors `show_uncovered_entities`'/`stagnation_escalation`'s own proof pattern: at the
    default (`False`), today's change must be byte-for-byte inert, including the exact prompt text
    sent to the model, even once a second revision makes `own_diff` computable."""

    captured_prompts: list[str] = []

    def run(config: ScaffoldLoopConfig) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]

        def fake_invoke(provider_model: str, prompt: str) -> str:
            captured_prompts.append(prompt)
            return json.dumps(calls.pop(0))

        with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    default_result = run(ScaffoldLoopConfig(max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0))
    default_prompts = list(captured_prompts)
    captured_prompts.clear()
    explicit_false_result = run(
        ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0, stagnation_feedback=False
        )
    )

    assert default_result.status == explicit_false_result.status == "completed"
    assert default_result.cost["calls_by_tier"] == explicit_false_result.cost["calls_by_tier"]
    assert default_prompts == captured_prompts
    assert all("stagnation_notice" not in p for p in default_prompts)


def test_stagnation_feedback_absent_until_a_second_revision_is_possible() -> None:
    """`own_diff` needs `scaffolds[-2]`/`scaffolds[-1]`, i.e. at least one prior revision with a
    parent of its own -- the first revision's prompt (built from only `scaffolds[0]`) must not
    carry the notice even with the flag on; the second revision's prompt must."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]

    def fake_invoke(provider_model: str, prompt: str) -> str:
        captured_prompts.append(prompt)
        return json.dumps(calls.pop(0))

    config = ScaffoldLoopConfig(
        max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
        stagnation_feedback=True, stagnation_tau=_TAU,
    )
    with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    initial_prompt, first_revision_prompt, second_revision_prompt = captured_prompts
    assert "stagnation_notice" not in initial_prompt
    assert "stagnation_notice" not in first_revision_prompt
    assert "stagnation_notice" in second_revision_prompt


def test_stagnation_feedback_reports_below_tau_when_the_prior_edit_was_stagnant() -> None:
    """The stubbed revision-1 reply is structurally identical to the initial scaffold (D=0.0,
    below any positive tau) -- revision 2's prompt must report that and ask for a larger change,
    not claim the edit registered."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]):
        config = ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
            stagnation_feedback=True, stagnation_tau=_TAU,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    second_revision_prompt = captured_prompts[2]
    assert f"D=0.0000" in second_revision_prompt
    assert "BELOW tau" in second_revision_prompt
    assert "Make a larger change" in second_revision_prompt


def test_stagnation_feedback_reports_above_tau_when_the_prior_edit_was_real() -> None:
    """The stubbed revision-1 reply changes reward-term names relative to the initial scaffold
    (D=0.55, per `_revision_reply_json_with_different_names`'s own docstring, well above `_TAU`)
    -- revision 2's prompt must report that the edit registered, not ask for a bigger one."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json_with_different_names(), _revision_reply_json()]
    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]):
        config = ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
            stagnation_feedback=True, stagnation_tau=_TAU,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    second_revision_prompt = captured_prompts[2]
    assert "D=0.5500" in second_revision_prompt
    assert "This is above tau -- the last edit registered as a real structural change." in second_revision_prompt
    assert "Make a larger change" not in second_revision_prompt


def test_stagnation_feedback_adds_zero_model_calls() -> None:
    """Same call count as the matched `False` run, mirroring `show_uncovered_entities`'s own
    2026-12-16 proof -- this mechanism fattens the existing revision prompt, it never adds a call."""

    def run(feedback: bool) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
        with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))):
            config = ScaffoldLoopConfig(
                max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
                stagnation_feedback=feedback,
                stagnation_tau=_TAU if feedback else None,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    shown, hidden = run(True), run(False)
    assert shown.cost["calls_by_tier"] == hidden.cost["calls_by_tier"]


def test_stagnation_feedback_composable_with_stagnation_escalation() -> None:
    """Increment 2026-12-18 §2: 'a run can set either, both, or neither' -- setting both must not
    raise and must not change `stagnation_escalation`'s own call-count behavior. The stubbed
    revision-1 reply is stagnant (D=0.0 < tau), so with both flags on, `stagnation_escalation`
    still forces exactly one frontier regeneration for it -- identical to `stagnation_escalation`
    alone, per `test_stagnation_escalation_fires_on_a_candidate_identical_to_its_parent`."""

    def run(*, feedback: bool) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
        with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))):
            config = ScaffoldLoopConfig(
                max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0,
                stagnation_escalation=True, stagnation_tau=_TAU, stagnation_feedback=feedback,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    escalation_only, both = run(feedback=False), run(feedback=True)
    assert escalation_only.cost["calls_by_tier"] == both.cost["calls_by_tier"]
    assert escalation_only.cost["stagnation_fired_at_revisions"] == both.cost["stagnation_fired_at_revisions"]


# ---------------------------------------------------------------------------------------------
# Increment 2026-12-20 -- component-targeted stagnation feedback.
# ---------------------------------------------------------------------------------------------


def test_stagnation_component_feedback_requires_stagnation_feedback() -> None:
    """Increment 2026-12-20 §2: this flag has nothing to attach to when `stagnation_feedback` is
    `False` -- must fail fast, before any model call, same pattern as the `stagnation_tau` check."""

    config = ScaffoldLoopConfig(
        stagnation_component_feedback=True, stagnation_feedback=False, stagnation_tau=_TAU,
    )
    with patch.object(scaffold_loop, "_invoke", side_effect=AssertionError("must not be called")):
        with pytest.raises(ValueError, match="stagnation_component_feedback"):
            run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)


def test_stagnation_component_feedback_false_preserves_existing_behavior() -> None:
    """At the default (`False`), today's change must be byte-for-byte inert relative to
    `stagnation_feedback` alone, including the exact prompt text, even with a stagnant revision
    that would otherwise trigger the new component breakdown."""

    captured_prompts: list[str] = []

    def run(component_feedback: bool) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]

        def fake_invoke(provider_model: str, prompt: str) -> str:
            captured_prompts.append(prompt)
            return json.dumps(calls.pop(0))

        with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
            config = ScaffoldLoopConfig(
                max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
                stagnation_feedback=True, stagnation_tau=_TAU,
                stagnation_component_feedback=component_feedback,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    default_result = run(False)
    default_prompts = list(captured_prompts)
    captured_prompts.clear()
    enabled_result = run(True)

    assert default_result.status == enabled_result.status == "completed"
    assert default_result.cost["calls_by_tier"] == enabled_result.cost["calls_by_tier"]
    assert all("Component breakdown of that D" not in p for p in default_prompts)
    assert any("Component breakdown of that D" in p for p in captured_prompts)


def test_stagnation_component_feedback_lists_every_component_when_all_are_flat() -> None:
    """The stubbed revision-1 reply is structurally identical to the initial scaffold (D=0.0), so
    all four components are at jaccard/weight distance 0.0 -- the breakdown must name all four as
    not having moved, not just the aggregate."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]):
        config = ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
            stagnation_feedback=True, stagnation_tau=_TAU, stagnation_component_feedback=True,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    second_revision_prompt = captured_prompts[2]
    assert "Component breakdown of that D" in second_revision_prompt
    assert '"term_names": 0.0' in second_revision_prompt
    assert '"symbol_set": 0.0' in second_revision_prompt
    assert '"termination_causes": 0.0' in second_revision_prompt
    assert '"weight_distance": 0.0' in second_revision_prompt
    assert "term_names and symbol_set and termination_causes and weight_distance did not move at all" in second_revision_prompt


def test_stagnation_component_feedback_names_only_the_truly_flat_components() -> None:
    """The stubbed revision-1 reply moves only `weight_distance` (a tiny weight nudge, still below
    tau in aggregate) -- the breakdown must name `term_names`/`symbol_set`/`termination_causes` as
    flat and must NOT include `weight_distance` in that list, proving the mechanism distinguishes
    which components moved rather than reporting all-or-nothing."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json_with_tiny_weight_nudge(), _revision_reply_json()]
    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]):
        config = ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
            stagnation_feedback=True, stagnation_tau=_TAU, stagnation_component_feedback=True,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    second_revision_prompt = captured_prompts[2]
    assert "BELOW tau" in second_revision_prompt  # sanity: this fixture is still a stagnant edit
    assert "Component breakdown of that D" in second_revision_prompt
    assert '"term_names": 0.0' in second_revision_prompt
    assert '"symbol_set": 0.0' in second_revision_prompt
    assert '"termination_causes": 0.0' in second_revision_prompt
    assert '"weight_distance": 0.005' in second_revision_prompt
    assert "term_names and symbol_set and termination_causes did not move at all" in second_revision_prompt
    assert "weight_distance did not move" not in second_revision_prompt


def test_stagnation_component_feedback_absent_when_the_prior_edit_was_above_tau() -> None:
    """The breakdown is only actionable in the below-tau branch (the above-tau branch already says
    the edit worked) -- a real, non-stagnant edit must not render it even with both flags on."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json_with_different_names(), _revision_reply_json()]
    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]):
        config = ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
            stagnation_feedback=True, stagnation_tau=_TAU, stagnation_component_feedback=True,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    second_revision_prompt = captured_prompts[2]
    assert "This is above tau" in second_revision_prompt
    assert "Component breakdown of that D" not in second_revision_prompt


def test_stagnation_component_feedback_adds_zero_model_calls() -> None:
    """Mirrors `stagnation_feedback`'s own 2026-12-18 proof: fattens the existing revision prompt,
    never adds a call."""

    def run(component_feedback: bool) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
        with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))):
            config = ScaffoldLoopConfig(
                max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
                stagnation_feedback=True, stagnation_tau=_TAU,
                stagnation_component_feedback=component_feedback,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    shown, hidden = run(True), run(False)
    assert shown.cost["calls_by_tier"] == hidden.cost["calls_by_tier"]


# --- increment 2026-12-22: uncovered-entity-targeted nudge on a flat symbol_set ------------------


def test_stagnation_uncovered_nudge_requires_stagnation_component_feedback() -> None:
    """Increment 2026-12-22 §2: this flag has nothing to attach to (no `flat` list) when
    `stagnation_component_feedback` is `False`, even with `show_uncovered_entities=True` -- must
    fail fast, before any model call, same pattern as every other eager-validation check in this
    file."""

    config = ScaffoldLoopConfig(
        stagnation_uncovered_nudge=True,
        stagnation_component_feedback=False,
        show_uncovered_entities=True,
        stagnation_feedback=True,
        stagnation_tau=_TAU,
    )
    with patch.object(scaffold_loop, "_invoke", side_effect=AssertionError("must not be called")):
        with pytest.raises(ValueError, match="stagnation_uncovered_nudge"):
            run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)


def test_stagnation_uncovered_nudge_requires_show_uncovered_entities() -> None:
    """Increment 2026-12-22 §2: this flag has nothing to attach to (no `uncovered` dict in scope
    as ground truth the model is told about) when `show_uncovered_entities` is `False`, even with
    `stagnation_component_feedback=True` -- must fail fast, before any model call."""

    config = ScaffoldLoopConfig(
        stagnation_uncovered_nudge=True,
        stagnation_component_feedback=True,
        show_uncovered_entities=False,
        stagnation_feedback=True,
        stagnation_tau=_TAU,
    )
    with patch.object(scaffold_loop, "_invoke", side_effect=AssertionError("must not be called")):
        with pytest.raises(ValueError, match="stagnation_uncovered_nudge"):
            run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)


def test_stagnation_uncovered_nudge_false_preserves_existing_behavior() -> None:
    """At the default (`False`), today's change must be byte-for-byte inert relative to
    `stagnation_component_feedback` alone, including the exact prompt text, even with a stagnant,
    `symbol_set`-flat revision that would otherwise trigger the new clause."""

    captured_prompts: list[str] = []

    def run(uncovered_nudge: bool) -> scaffold_loop.ScaffoldLoopResult:
        calls = [
            _initial_reply_json(),
            _revision_reply_json_with_tiny_weight_nudge(),
            _revision_reply_json(),
        ]

        def fake_invoke(provider_model: str, prompt: str) -> str:
            captured_prompts.append(prompt)
            return json.dumps(calls.pop(0))

        with patch.object(scaffold_loop, "_invoke", side_effect=fake_invoke):
            config = ScaffoldLoopConfig(
                max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
                stagnation_feedback=True, stagnation_tau=_TAU,
                stagnation_component_feedback=True, show_uncovered_entities=True,
                stagnation_uncovered_nudge=uncovered_nudge,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    default_result = run(False)
    default_prompts = list(captured_prompts)
    captured_prompts.clear()
    enabled_result = run(True)

    assert default_result.status == enabled_result.status == "completed"
    assert default_result.cost["calls_by_tier"] == enabled_result.cost["calls_by_tier"]
    assert all("not yet referenced by any reward term or termination" not in p for p in default_prompts)
    assert any("not yet referenced by any reward term or termination" in p for p in captured_prompts)


def test_stagnation_uncovered_nudge_names_uncovered_entities_when_symbol_set_is_flat() -> None:
    """The stubbed revision-1 reply (`_revision_reply_json_with_tiny_weight_nudge`) leaves
    `symbol_set` at jaccard distance 0.0 while staying below tau overall (only `weight_distance`
    moves, and only slightly) -- exactly the precondition this increment targets. The nudge must
    name the real, mechanically-computed uncovered set (dev-a's seven joints, `grip_center`, all
    six actuators, and the two sensors this fixture never references), not a self-report."""

    captured_prompts: list[str] = []
    calls = [
        _initial_reply_json(),
        _revision_reply_json_with_tiny_weight_nudge(),
        _revision_reply_json(),
    ]
    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]):
        config = ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
            stagnation_feedback=True, stagnation_tau=_TAU,
            stagnation_component_feedback=True, show_uncovered_entities=True,
            stagnation_uncovered_nudge=True,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    _, entities = load_model_and_entities(DEV_A_SCHEMA)
    assert result.status == "completed"
    second_revision_prompt = captured_prompts[2]
    assert '"symbol_set": 0.0' in second_revision_prompt  # sanity: this fixture keeps it flat
    assert "not yet referenced by any reward term or termination" in second_revision_prompt
    assert "Prefer referencing one of these over swapping" in second_revision_prompt
    nudge_clause = second_revision_prompt.split("not yet referenced")[1][:2000]
    for joint in entities.joints:
        assert joint in nudge_clause
    assert '"grip_center"' in nudge_clause
    assert '"s_payload_pos"' in nudge_clause
    assert '"s_target_pos"' in nudge_clause
    assert '"payload_center"' not in nudge_clause  # referenced already -- must not be listed


def test_stagnation_uncovered_nudge_absent_without_the_flag() -> None:
    """Same stagnant, `symbol_set`-flat, coverage-incomplete fixture as the positive test above,
    but with `stagnation_uncovered_nudge=False` (and both parent flags still `True`) -- the plain
    component-breakdown sentence must render exactly as 2026-12-20 left it, with no uncovered-entity
    clause appended."""

    captured_prompts: list[str] = []
    calls = [
        _initial_reply_json(),
        _revision_reply_json_with_tiny_weight_nudge(),
        _revision_reply_json(),
    ]
    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]):
        config = ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
            stagnation_feedback=True, stagnation_tau=_TAU,
            stagnation_component_feedback=True, show_uncovered_entities=True,
            stagnation_uncovered_nudge=False,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    second_revision_prompt = captured_prompts[2]
    assert "Component breakdown of that D" in second_revision_prompt
    assert "not yet referenced by any reward term or termination" not in second_revision_prompt


def test_stagnation_uncovered_nudge_absent_when_the_prior_edit_was_above_tau() -> None:
    """Mirrors `stagnation_component_feedback`'s own above-tau test: `component_feedback_line`
    itself is empty outside the below-tau branch, so the uncovered-entity clause built on top of it
    must be absent too, even with every flag on."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json_with_different_names(), _revision_reply_json()]
    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]):
        config = ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
            stagnation_feedback=True, stagnation_tau=_TAU,
            stagnation_component_feedback=True, show_uncovered_entities=True,
            stagnation_uncovered_nudge=True,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    second_revision_prompt = captured_prompts[2]
    assert "This is above tau" in second_revision_prompt
    assert "Component breakdown of that D" not in second_revision_prompt
    assert "not yet referenced by any reward term or termination" not in second_revision_prompt


def test_stagnation_uncovered_nudge_adds_zero_model_calls() -> None:
    """Mirrors `stagnation_component_feedback`'s own 2026-12-20 proof: fattens the existing
    revision prompt, never adds a call, flag on or off."""

    def run(uncovered_nudge: bool) -> scaffold_loop.ScaffoldLoopResult:
        calls = [
            _initial_reply_json(),
            _revision_reply_json_with_tiny_weight_nudge(),
            _revision_reply_json(),
        ]
        with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))):
            config = ScaffoldLoopConfig(
                max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
                stagnation_feedback=True, stagnation_tau=_TAU,
                stagnation_component_feedback=True, show_uncovered_entities=True,
                stagnation_uncovered_nudge=uncovered_nudge,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    shown, hidden = run(True), run(False)
    assert shown.cost["calls_by_tier"] == hidden.cost["calls_by_tier"]


# --- increment 2026-12-24: saturation-prioritized uncovered-entity nudge -----------------------


def _stub_saturated_batch(joint_saturation: dict, *, batch_id: str) -> "RolloutBatch":
    from packages.research.loop_research.scaffold import RolloutBatch

    return RolloutBatch(
        batch_id=batch_id,
        scaffold_id="sc_stub",
        episodes=4,
        step_budget=40,
        success_rate=0.0,
        termination_histogram={"timeout": 4},
        contact_events={},
        joint_saturation=joint_saturation,
        seed=0,
        wall_clock_s=0.01,
    )


def test_stagnation_uncovered_nudge_prioritize_saturated_requires_stagnation_uncovered_nudge() -> None:
    """Increment 2026-12-24 §2: this flag has nothing to attach to (no base `uncovered_nudge` text)
    when `stagnation_uncovered_nudge` is `False`, even with every other flag `True` -- must fail
    fast, before any model call, same pattern as every other eager-validation check in this file."""

    config = ScaffoldLoopConfig(
        stagnation_uncovered_nudge_prioritize_saturated=True,
        stagnation_uncovered_nudge=False,
        stagnation_component_feedback=True,
        show_uncovered_entities=True,
        stagnation_feedback=True,
        stagnation_tau=_TAU,
    )
    with patch.object(scaffold_loop, "_invoke", side_effect=AssertionError("must not be called")):
        with pytest.raises(ValueError, match="stagnation_uncovered_nudge_prioritize_saturated"):
            run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)


def test_stagnation_uncovered_nudge_prioritize_saturated_names_the_saturated_joint() -> None:
    """The fixture leaves every joint uncovered after the tiny-weight-nudge revision (candidate 1
    still references no `joint.*` symbol, same as the 2026-12-22 positive test). The second
    `run_batch` call is stubbed to report `j_wrist` -- one of those uncovered joints -- as spending
    part of the batch at its limit. With the flag on, the resulting nudge must call that joint out
    by name, on top of (not instead of) 2026-12-22's own base sentence."""

    captured_prompts: list[str] = []
    calls = [
        _initial_reply_json(),
        _revision_reply_json_with_tiny_weight_nudge(),
        _revision_reply_json(),
    ]
    call_count = {"n": 0}

    def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
        call_count["n"] += 1
        if call_count["n"] == 2:
            return _stub_saturated_batch({"j_wrist": 0.42}, batch_id=batch_id)
        return _stub_saturated_batch({}, batch_id=batch_id)

    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
        config = ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
            stagnation_feedback=True, stagnation_tau=_TAU,
            stagnation_component_feedback=True, show_uncovered_entities=True,
            stagnation_uncovered_nudge=True,
            stagnation_uncovered_nudge_prioritize_saturated=True,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    second_revision_prompt = captured_prompts[2]
    assert "not yet referenced by any reward term or termination" in second_revision_prompt  # base
    assert "already flagged ['j_wrist']" in second_revision_prompt
    assert "prefer one of these over the rest of the uncovered set" in second_revision_prompt


def test_stagnation_uncovered_nudge_prioritize_saturated_absent_without_the_flag() -> None:
    """Same stubbed saturated-and-uncovered joint as the positive test above, but with
    `stagnation_uncovered_nudge_prioritize_saturated=False` -- the base 2026-12-22 sentence must
    render exactly as before, with no saturated-joint clause appended."""

    captured_prompts: list[str] = []
    calls = [
        _initial_reply_json(),
        _revision_reply_json_with_tiny_weight_nudge(),
        _revision_reply_json(),
    ]
    call_count = {"n": 0}

    def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
        call_count["n"] += 1
        if call_count["n"] == 2:
            return _stub_saturated_batch({"j_wrist": 0.42}, batch_id=batch_id)
        return _stub_saturated_batch({}, batch_id=batch_id)

    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
        config = ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
            stagnation_feedback=True, stagnation_tau=_TAU,
            stagnation_component_feedback=True, show_uncovered_entities=True,
            stagnation_uncovered_nudge=True,
            stagnation_uncovered_nudge_prioritize_saturated=False,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    second_revision_prompt = captured_prompts[2]
    assert "not yet referenced by any reward term or termination" in second_revision_prompt
    assert "already flagged" not in second_revision_prompt


def test_stagnation_uncovered_nudge_prioritize_saturated_renders_nothing_when_no_uncovered_joint_is_saturated() -> None:
    """The flag degrades to a no-op (increment §2) when `joint_saturation` is empty, i.e. no
    uncovered joint happened to saturate this revision -- the exact case the increment's own §5
    names as the common one. Text must be byte-for-byte identical to the flag being off."""

    def run(prioritize: bool) -> tuple[scaffold_loop.ScaffoldLoopResult, list[str]]:
        captured_prompts: list[str] = []
        calls = [
            _initial_reply_json(),
            _revision_reply_json_with_tiny_weight_nudge(),
            _revision_reply_json(),
        ]

        def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
            return _stub_saturated_batch({}, batch_id=batch_id)  # no joint ever saturates

        with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
            captured_prompts.append(prompt), json.dumps(calls.pop(0))
        )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
            config = ScaffoldLoopConfig(
                max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
                stagnation_feedback=True, stagnation_tau=_TAU,
                stagnation_component_feedback=True, show_uncovered_entities=True,
                stagnation_uncovered_nudge=True,
                stagnation_uncovered_nudge_prioritize_saturated=prioritize,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config), captured_prompts

    off_result, off_prompts = run(False)
    on_result, on_prompts = run(True)

    assert off_result.status == on_result.status == "completed"
    assert off_prompts[2] == on_prompts[2]


def test_stagnation_uncovered_nudge_prioritize_saturated_adds_zero_model_calls() -> None:
    """Mirrors every prior flag in this chain's own cost proof: fattens the existing revision
    prompt, never adds a call, flag on or off, saturated joint present or not."""

    def run(prioritize: bool) -> scaffold_loop.ScaffoldLoopResult:
        calls = [
            _initial_reply_json(),
            _revision_reply_json_with_tiny_weight_nudge(),
            _revision_reply_json(),
        ]
        call_count = {"n": 0}

        def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
            call_count["n"] += 1
            if call_count["n"] == 2:
                return _stub_saturated_batch({"j_wrist": 0.42}, batch_id=batch_id)
            return _stub_saturated_batch({}, batch_id=batch_id)

        with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))), \
                patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
            config = ScaffoldLoopConfig(
                max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
                stagnation_feedback=True, stagnation_tau=_TAU,
                stagnation_component_feedback=True, show_uncovered_entities=True,
                stagnation_uncovered_nudge=True,
                stagnation_uncovered_nudge_prioritize_saturated=prioritize,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    shown, hidden = run(True), run(False)
    assert shown.cost["calls_by_tier"] == hidden.cost["calls_by_tier"]


def _stub_reward_batch(mean_reward: float, breakdown: dict, *, batch_id: str) -> "RolloutBatch":
    from packages.research.loop_research.scaffold import RolloutBatch

    return RolloutBatch(
        batch_id=batch_id,
        scaffold_id="sc_stub",
        episodes=4,
        step_budget=40,
        success_rate=0.0,
        termination_histogram={"timeout": 4},
        contact_events={},
        joint_saturation={},
        seed=0,
        wall_clock_s=0.01,
        mean_reward=mean_reward,
        mean_reward_breakdown=breakdown,
    )


def test_show_reward_feedback_renders_mean_and_breakdown_when_set() -> None:
    """Increment 2026-12-26: an independent mechanism, not nested under any `stagnation_*` flag --
    needs only `batch`, always in scope by the second revision's prompt, exactly like
    `show_uncovered_entities`."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json()]

    def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
        return _stub_reward_batch(
            -0.1234, {"progress__payload_center": -0.08, "contact__s_touch_left": -0.0434},
            batch_id=batch_id,
        )

    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
        config = ScaffoldLoopConfig(
            max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0,
            show_reward_feedback=True,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    revision_prompt = captured_prompts[1]
    assert "reward_feedback" in revision_prompt
    assert "mean_total=-0.1234" in revision_prompt
    assert '"progress__payload_center": -0.08' in revision_prompt
    assert '"contact__s_touch_left": -0.0434' in revision_prompt
    assert "never used to choose actions" in revision_prompt


def test_show_reward_feedback_absent_without_the_flag() -> None:
    """`False` (the default) must leave `_REVISION_PROMPT` byte-for-byte identical to every
    existing call site -- same stub batch, only the flag differs."""

    def run(show: bool) -> tuple[scaffold_loop.ScaffoldLoopResult, list[str]]:
        captured_prompts: list[str] = []
        calls = [_initial_reply_json(), _revision_reply_json()]

        def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
            return _stub_reward_batch(-0.1234, {"progress__payload_center": -0.08}, batch_id=batch_id)

        with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
            captured_prompts.append(prompt), json.dumps(calls.pop(0))
        )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
            config = ScaffoldLoopConfig(
                max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0,
                show_reward_feedback=show,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config), captured_prompts

    off_result, off_prompts = run(False)
    assert off_result.status == "completed"
    assert "reward_feedback" not in off_prompts[1]

    on_result, on_prompts = run(True)
    assert off_prompts[1] != on_prompts[1]
    # The only difference between the two prompts is the reward_feedback bullet itself.
    assert off_prompts[1] == on_prompts[1].replace(
        "\n- reward_feedback (mean per-step value of this scaffold's own reward terms over the "
        "batch, never used to choose actions -- diagnostic only, not a training signal): "
        'mean_total=-0.1234, by_term={"progress__payload_center": -0.08}',
        "",
    )


def test_show_reward_feedback_adds_zero_model_calls() -> None:
    """Mirrors every prior flag in this chain's own cost proof: fattens the existing revision
    prompt, never adds a call, flag on or off."""

    def run(show: bool) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json()]

        def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
            return _stub_reward_batch(-0.1234, {"progress__payload_center": -0.08}, batch_id=batch_id)

        with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))), \
                patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
            config = ScaffoldLoopConfig(
                max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0,
                show_reward_feedback=show,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    shown, hidden = run(True), run(False)
    assert shown.cost["calls_by_tier"] == hidden.cost["calls_by_tier"]


def test_reward_feedback_flag_smallest_term_requires_show_reward_feedback() -> None:
    """Increment 2026-12-27: this flag has nothing to attach to (no base `reward_feedback_line`
    text) when `show_reward_feedback` is `False`, even with everything else at default -- must
    fail fast, before any model call, same pattern as every other eager-validation check in this
    file."""

    config = ScaffoldLoopConfig(
        reward_feedback_flag_smallest_term=True,
        show_reward_feedback=False,
    )
    with patch.object(scaffold_loop, "_invoke", side_effect=AssertionError("must not be called")):
        with pytest.raises(ValueError, match="reward_feedback_flag_smallest_term"):
            run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)


def test_reward_feedback_flag_smallest_term_names_the_smallest_magnitude_term() -> None:
    """Three terms, smallest absolute value is `contact__s_touch_left` (-0.0434) -- smaller in
    magnitude than both `progress__payload_center` (-0.08) and `smoothness__j_elbow` (0.15)."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json()]

    def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
        return _stub_reward_batch(
            -0.1234,
            {
                "progress__payload_center": -0.08,
                "contact__s_touch_left": -0.0434,
                "smoothness__j_elbow": 0.15,
            },
            batch_id=batch_id,
        )

    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
        config = ScaffoldLoopConfig(
            max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0,
            show_reward_feedback=True, reward_feedback_flag_smallest_term=True,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    revision_prompt = captured_prompts[1]
    assert "'contact__s_touch_left' contributed the least in magnitude" in revision_prompt
    assert "(-0.0434)" in revision_prompt
    assert "progress__payload_center" not in revision_prompt.split("contributed the least")[1].split(".")[0]


def test_reward_feedback_flag_smallest_term_breaks_ties_alphabetically() -> None:
    """Two terms tied at the same absolute value (-0.05, 0.05) -- the alphabetically-first name
    must win deterministically, not depend on dict insertion order."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json()]

    def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
        return _stub_reward_batch(
            -0.1234,
            {"zeta__term": 0.05, "alpha__term": -0.05},
            batch_id=batch_id,
        )

    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
        config = ScaffoldLoopConfig(
            max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0,
            show_reward_feedback=True, reward_feedback_flag_smallest_term=True,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    assert "'alpha__term' contributed the least" in captured_prompts[1]


def test_reward_feedback_flag_smallest_term_absent_without_the_flag() -> None:
    """`False` (the default) must leave `_REVISION_PROMPT` byte-for-byte identical to
    2026-12-26's own `show_reward_feedback=True` text -- same stub batch, only this flag differs."""

    def run(flag: bool) -> tuple[scaffold_loop.ScaffoldLoopResult, list[str]]:
        captured_prompts: list[str] = []
        calls = [_initial_reply_json(), _revision_reply_json()]

        def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
            return _stub_reward_batch(
                -0.1234, {"progress__payload_center": -0.08}, batch_id=batch_id,
            )

        with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
            captured_prompts.append(prompt), json.dumps(calls.pop(0))
        )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
            config = ScaffoldLoopConfig(
                max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0,
                show_reward_feedback=True, reward_feedback_flag_smallest_term=flag,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config), captured_prompts

    off_result, off_prompts = run(False)
    assert off_result.status == "completed"
    assert "contributed the least" not in off_prompts[1]

    on_result, on_prompts = run(True)
    assert off_prompts[1] != on_prompts[1]
    assert off_prompts[1] == on_prompts[1].replace(
        " Of these, 'progress__payload_center' contributed the least in magnitude this batch "
        "(-0.08) -- consider reweighting or removing it rather than leaving it unchanged by "
        "default.",
        "",
    )


def test_reward_feedback_flag_smallest_term_adds_zero_model_calls() -> None:
    """Mirrors every prior flag in this chain's own cost proof: fattens the existing revision
    prompt, never adds a call, flag on or off."""

    def run(flag: bool) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json()]

        def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
            return _stub_reward_batch(-0.1234, {"progress__payload_center": -0.08}, batch_id=batch_id)

        with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))), \
                patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
            config = ScaffoldLoopConfig(
                max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0,
                show_reward_feedback=True, reward_feedback_flag_smallest_term=flag,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    shown, hidden = run(True), run(False)
    assert shown.cost["calls_by_tier"] == hidden.cost["calls_by_tier"]


def test_reward_feedback_show_trend_requires_show_reward_feedback() -> None:
    """Increment 2026-12-28: this flag has nothing to attach to (no base `reward_feedback_line`
    text) when `show_reward_feedback` is `False`, even with everything else at default -- must
    fail fast, before any model call, same pattern as every other eager-validation check in this
    file."""

    config = ScaffoldLoopConfig(
        reward_feedback_show_trend=True,
        show_reward_feedback=False,
    )
    with patch.object(scaffold_loop, "_invoke", side_effect=AssertionError("must not be called")):
        with pytest.raises(ValueError, match="reward_feedback_show_trend"):
            run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)


def test_reward_feedback_show_trend_absent_on_first_batch() -> None:
    """No previous batch exists when the *second* prompt (first revision) is built -- the trend
    clause must not render there even with the flag on, only from the third prompt onward."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json()]

    def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
        return _stub_reward_batch(-0.1234, {"progress__payload_center": -0.08}, batch_id=batch_id)

    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
        config = ScaffoldLoopConfig(
            max_revisions=1, episodes_per_batch=2, step_budget=40, seed=0,
            show_reward_feedback=True, reward_feedback_show_trend=True,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    assert "Relative to the previous revision's batch" not in captured_prompts[1]


def test_reward_feedback_show_trend_names_increase_and_decrease() -> None:
    """Three revisions: batch0 mean_reward=-0.5, batch1=-0.2 (increased, delta 0.3) -- the third
    prompt (built from batches[-2]=batch0, batches[-1]=batch1) must say "increased" with that
    delta. A second, independent run with batch1=-0.8 (decreased from -0.5) must say
    "decreased"."""

    def run(second_mean: float) -> list[str]:
        captured_prompts: list[str] = []
        calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
        means = [-0.5, second_mean]

        def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
            return _stub_reward_batch(means.pop(0), {"progress__payload_center": -0.08}, batch_id=batch_id)

        with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
            captured_prompts.append(prompt), json.dumps(calls.pop(0))
        )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
            config = ScaffoldLoopConfig(
                max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
                show_reward_feedback=True, reward_feedback_show_trend=True,
            )
            result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)
        assert result.status == "completed"
        return captured_prompts

    increased_prompts = run(-0.2)
    third_prompt = increased_prompts[2]
    assert "Relative to the previous revision's batch (mean_total=-0.5000)" in third_prompt
    assert "mean reward increased by 0.3000" in third_prompt

    decreased_prompts = run(-0.8)
    assert "mean reward decreased by 0.3000" in decreased_prompts[2]


def test_reward_feedback_show_trend_absent_without_the_flag() -> None:
    """`False` (the default) must leave `_REVISION_PROMPT` byte-for-byte identical to
    2026-12-26's own `show_reward_feedback=True` text -- same stub batches, only this flag
    differs."""

    def run(flag: bool) -> tuple[scaffold_loop.ScaffoldLoopResult, list[str]]:
        captured_prompts: list[str] = []
        calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
        means = [-0.5, -0.2]

        def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
            return _stub_reward_batch(means.pop(0), {"progress__payload_center": -0.08}, batch_id=batch_id)

        with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
            captured_prompts.append(prompt), json.dumps(calls.pop(0))
        )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
            config = ScaffoldLoopConfig(
                max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
                show_reward_feedback=True, reward_feedback_show_trend=flag,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config), captured_prompts

    off_result, off_prompts = run(False)
    assert off_result.status == "completed"
    assert "Relative to the previous revision's batch" not in off_prompts[2]

    on_result, on_prompts = run(True)
    assert off_prompts[2] != on_prompts[2]
    assert off_prompts[2] == on_prompts[2].replace(
        " Relative to the previous revision's batch (mean_total=-0.5000), this batch's mean "
        "reward increased by 0.3000.",
        "",
    )


def test_reward_feedback_show_trend_adds_zero_model_calls() -> None:
    """Mirrors every prior flag in this chain's own cost proof: fattens the existing revision
    prompt, never adds a call, flag on or off."""

    def run(flag: bool) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
        means = [-0.5, -0.2]

        def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
            return _stub_reward_batch(means.pop(0), {"progress__payload_center": -0.08}, batch_id=batch_id)

        with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))), \
                patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
            config = ScaffoldLoopConfig(
                max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
                show_reward_feedback=True, reward_feedback_show_trend=flag,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    shown, hidden = run(True), run(False)
    assert shown.cost["calls_by_tier"] == hidden.cost["calls_by_tier"]


def test_reward_feedback_show_trend_composes_independently_with_smallest_term() -> None:
    """Both sibling flags on together: both clauses must appear, in trend-then-smallest-term
    order, and neither flag's own test-proven text changes shape from being combined with the
    other."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
    means = [-0.5, -0.2]

    def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
        return _stub_reward_batch(
            means.pop(0),
            {"progress__payload_center": -0.08, "contact__s_touch_left": -0.0434},
            batch_id=batch_id,
        )

    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
        config = ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
            show_reward_feedback=True,
            reward_feedback_show_trend=True,
            reward_feedback_flag_smallest_term=True,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    third_prompt = captured_prompts[2]
    assert "mean reward increased by 0.3000" in third_prompt
    assert "'contact__s_touch_left' contributed the least in magnitude" in third_prompt
    assert third_prompt.index("mean reward increased") < third_prompt.index("contributed the least")


def test_reward_feedback_show_term_trend_requires_show_reward_feedback() -> None:
    """Increment 2026-12-31: same eager-validation pattern as every other sibling flag under
    show_reward_feedback -- must fail fast, before any model call."""

    config = ScaffoldLoopConfig(
        reward_feedback_show_term_trend=True,
        show_reward_feedback=False,
    )
    with patch.object(scaffold_loop, "_invoke", side_effect=AssertionError("must not be called")):
        with pytest.raises(ValueError, match="reward_feedback_show_term_trend"):
            run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)


def test_reward_feedback_show_term_trend_names_most_regressed_and_most_improved() -> None:
    """Two shared terms across batch0/batch1: 'lift' moves -0.08 -> -0.20 (regressed by -0.12),
    'grip' moves -0.02 -> 0.01 (improved by +0.03). The third prompt (built from batches[-2]=
    batch0, batches[-1]=batch1) must name 'lift' as most-regressed and 'grip' as most-improved,
    with their signed deltas."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
    breakdowns = [
        {"lift": -0.08, "grip": -0.02},
        {"lift": -0.20, "grip": 0.01},
    ]

    def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
        breakdown = breakdowns.pop(0)
        return _stub_reward_batch(sum(breakdown.values()), breakdown, batch_id=batch_id)

    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
        config = ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
            show_reward_feedback=True, reward_feedback_show_term_trend=True,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    third_prompt = captured_prompts[2]
    assert "'lift' moved most in the negative direction (-0.1200)" in third_prompt
    assert "'grip' moved most in the positive direction (+0.0300)" in third_prompt


def test_reward_feedback_show_term_trend_absent_on_first_batch_and_without_flag() -> None:
    """No previous batch exists for the second prompt (first revision) -- must not render there
    even with the flag on. `False` (the default) must leave the prompt byte-for-byte identical."""

    def run(flag: bool) -> tuple[scaffold_loop.ScaffoldLoopResult, list[str]]:
        captured_prompts: list[str] = []
        calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
        breakdowns = [{"lift": -0.08, "grip": -0.02}, {"lift": -0.20, "grip": 0.01}]

        def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
            breakdown = breakdowns.pop(0)
            return _stub_reward_batch(sum(breakdown.values()), breakdown, batch_id=batch_id)

        with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
            captured_prompts.append(prompt), json.dumps(calls.pop(0))
        )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
            config = ScaffoldLoopConfig(
                max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
                show_reward_feedback=True, reward_feedback_show_term_trend=flag,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config), captured_prompts

    off_result, off_prompts = run(False)
    assert off_result.status == "completed"
    assert "moved most in the" not in off_prompts[1]
    assert "moved most in the" not in off_prompts[2]

    on_result, on_prompts = run(True)
    assert "moved most in the" not in on_prompts[1]  # first batch: no previous batch to compare
    assert off_prompts[2] != on_prompts[2]
    assert off_prompts[2] == on_prompts[2].replace(
        " Per-term change vs the previous revision's batch: 'lift' moved most in the negative "
        "direction (-0.1200); 'grip' moved most in the positive direction (+0.0300).",
        "",
    )


def test_reward_feedback_show_term_trend_adds_zero_model_calls() -> None:
    """Mirrors every prior flag in this chain's own cost proof."""

    def run(flag: bool) -> scaffold_loop.ScaffoldLoopResult:
        calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
        breakdowns = [{"lift": -0.08, "grip": -0.02}, {"lift": -0.20, "grip": 0.01}]

        def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
            breakdown = breakdowns.pop(0)
            return _stub_reward_batch(sum(breakdown.values()), breakdown, batch_id=batch_id)

        with patch.object(scaffold_loop, "_invoke", side_effect=lambda *_: json.dumps(calls.pop(0))), \
                patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
            config = ScaffoldLoopConfig(
                max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
                show_reward_feedback=True, reward_feedback_show_term_trend=flag,
            )
            return run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    shown, hidden = run(True), run(False)
    assert shown.cost["calls_by_tier"] == hidden.cost["calls_by_tier"]


def test_reward_feedback_show_term_trend_composes_independently_with_aggregate_trend() -> None:
    """Both the aggregate trend_line (2026-12-28) and this term-level clause on together: both
    must appear, in trend-then-term-trend order, neither changing the other's own proven text."""

    captured_prompts: list[str] = []
    calls = [_initial_reply_json(), _revision_reply_json(), _revision_reply_json()]
    breakdowns = [{"lift": -0.08, "grip": -0.02}, {"lift": -0.20, "grip": 0.01}]

    def fake_run_batch(candidate, model, compiled_factory, policy, *, batch_id, episodes, max_steps, seed):
        breakdown = breakdowns.pop(0)
        return _stub_reward_batch(sum(breakdown.values()), breakdown, batch_id=batch_id)

    with patch.object(scaffold_loop, "_invoke", side_effect=lambda p, prompt: (
        captured_prompts.append(prompt), json.dumps(calls.pop(0))
    )[1]), patch.object(scaffold_loop, "run_batch", side_effect=fake_run_batch):
        config = ScaffoldLoopConfig(
            max_revisions=2, episodes_per_batch=2, step_budget=40, seed=0,
            show_reward_feedback=True,
            reward_feedback_show_trend=True,
            reward_feedback_show_term_trend=True,
        )
        result = run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=config)

    assert result.status == "completed"
    third_prompt = captured_prompts[2]
    assert "mean reward decreased by 0.0900" in third_prompt
    assert "'lift' moved most in the negative direction (-0.1200)" in third_prompt
    assert third_prompt.index("mean reward decreased") < third_prompt.index("moved most in the negative")
