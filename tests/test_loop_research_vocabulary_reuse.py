"""Tests for `vocabulary_reuse_loop.py` (increment 2026-12-02, build order research phase).

Covers the two properties the increment's hypothesis depends on:
1. Unlike `static_scaffold_loop`, this control passes G1 on every schema it is pointed at (it
   reads the real entity table).
2. Term names and termination causes are byte-identical across any two calls, on any schema --
   that is the deliberate exploit surface, not an accident, and the characterization run
   (vocabulary_reuse_characterization_run.py) depends on it holding exactly.
"""

from pathlib import Path

from packages.research.loop_research.baselines import DEV_A_SCHEMA, DEV_B_SCHEMA
from packages.research.loop_research.entity_table import load_model_and_entities
from packages.research.loop_research.g1 import run_g1
from packages.research.loop_research.structural_diff import (
    jaccard_distance,
    term_names,
    termination_causes,
)
from packages.research.loop_research.vocabulary_reuse_loop import (
    CONTROL_NAME,
    run_vocabulary_reuse_loop,
)

_TASK = "lift the payload to shelf height"


def test_control_name_is_declared() -> None:
    assert CONTROL_NAME == "vocabulary_reuse_control"


def test_passes_g1_on_dev_a() -> None:
    _, entities = load_model_and_entities(DEV_A_SCHEMA)
    scaffold = run_vocabulary_reuse_loop(DEV_A_SCHEMA, _TASK)
    gate = run_g1(scaffold, entities)
    assert gate.passed
    assert gate.score >= 0.80


def test_passes_g1_on_dev_b() -> None:
    """The property static_scaffold_loop structurally cannot have (it fails G1 off dev-a)."""

    _, entities = load_model_and_entities(DEV_B_SCHEMA)
    scaffold = run_vocabulary_reuse_loop(DEV_B_SCHEMA, _TASK)
    gate = run_g1(scaffold, entities)
    assert gate.passed
    assert gate.score >= 0.80


def test_term_names_identical_across_schemas() -> None:
    """The deliberate exploit: term_names jaccard distance is exactly 0.0 between dev-a and
    dev-b's scaffolds, unlike a real loop's independently-named output."""

    a = run_vocabulary_reuse_loop(DEV_A_SCHEMA, _TASK)
    b = run_vocabulary_reuse_loop(DEV_B_SCHEMA, _TASK)
    assert term_names(a) == term_names(b)
    assert jaccard_distance(term_names(a), term_names(b)) == 0.0


def test_termination_causes_identical_across_schemas() -> None:
    a = run_vocabulary_reuse_loop(DEV_A_SCHEMA, _TASK)
    b = run_vocabulary_reuse_loop(DEV_B_SCHEMA, _TASK)
    assert termination_causes(a) == termination_causes(b)
    assert jaccard_distance(termination_causes(a), termination_causes(b)) == 0.0


def test_symbol_set_differs_across_schemas() -> None:
    """Symbols are still read from the real schema -- dev-a's motor actuators and dev-b's
    position actuators have disjoint names, so symbol_set must actually differ, unlike term_names."""

    from packages.research.loop_research.structural_diff import symbol_set

    a = run_vocabulary_reuse_loop(DEV_A_SCHEMA, _TASK)
    b = run_vocabulary_reuse_loop(DEV_B_SCHEMA, _TASK)
    assert symbol_set(a) != symbol_set(b)


def test_deterministic_no_model_call() -> None:
    """Same schema, two calls: byte-for-byte identical scaffold content (ignoring scaffold_id's
    schema-stem suffix, which is deterministic too) -- confirms this is purely programmatic."""

    first = run_vocabulary_reuse_loop(DEV_A_SCHEMA, _TASK)
    second = run_vocabulary_reuse_loop(DEV_A_SCHEMA, _TASK)
    assert first == second


def test_weights_fixed_regardless_of_schema() -> None:
    a = run_vocabulary_reuse_loop(DEV_A_SCHEMA, _TASK)
    b = run_vocabulary_reuse_loop(DEV_B_SCHEMA, _TASK)
    weights_a = {t.name: t.weight for t in a.reward_terms}
    weights_b = {t.name: t.weight for t in b.reward_terms}
    assert weights_a == weights_b


def test_falls_back_gracefully_without_preferred_site_names(tmp_path: Path) -> None:
    """A schema that does not share dev-a/dev-b's site-naming convention must still resolve --
    the fallback is positional, not a hardcoded name list (loop-contract.md C2)."""

    minimal_xml = """
    <mujoco model="minimal">
      <worldbody>
        <body name="only_body" pos="0 0 0.1">
          <joint name="only_joint" type="hinge" axis="0 1 0" range="-1 1"/>
          <geom type="sphere" size="0.02" mass="0.1"/>
          <site name="site_a" pos="0 0 0"/>
          <site name="site_b" pos="0 0 0.1"/>
        </body>
      </worldbody>
      <actuator>
        <motor name="only_motor" joint="only_joint" ctrlrange="-1 1"/>
      </actuator>
      <sensor>
        <framepos name="only_sensor" objtype="site" objname="site_a"/>
      </sensor>
    </mujoco>
    """.strip()
    schema_path = tmp_path / "minimal.xml"
    schema_path.write_text(minimal_xml)

    scaffold = run_vocabulary_reuse_loop(schema_path, _TASK)
    assert len(scaffold.reward_terms) == 5
    assert len(scaffold.terminations) == 2
