"""The real loop -- spec-012 build order step 7 (plan.md §7): "The real loop, cheap tier.
Gate: passes G1-G3 on dev schemas."

Implements contracts/loop-contract.md's `ScaffoldLoopRunner`: reads a schema and one task, and
revises a `TrainingScaffold` against the structured `RolloutBatch` a rollout of the *previous*
revision produced (never a bare scalar -- R3, C3). Every hard constraint from loop-contract.md is
enforced here, not just asserted by naming convention:

C1 - no task-text branching. `task_text` only ever flows into a prompt string and into
     `TrainingScaffold.task_text`; nothing in this module inspects its content to choose behavior.
     `tests/test_loop_research_step7.py` greps this module's own source for an `if`/`elif` line
     that references it, as a cheap static guard on top of G2/G3's behavioral one.
C2 - the schema is read via `entity_table.py` (MuJoCo's own parser), never a hardcoded name list.
C3 - the model sees the *whole* RolloutBatch every revision: termination histogram, contact
     events, joint saturation. `success_rate` is included for context only -- the prompt tells the
     model not to revise from that number alone, and the histogram is what actually explains it.
C4 - every revision after the first carries `motivating_batch_id`; `TrainingScaffold.__post_init__`
     already enforces this (R2), so a revision missing it fails at construction, not at review.
C5 - `usd_ceiling` is checked before every call; a breach returns `aborted_cost` with whatever
     scaffolds/batches were produced so far, and never raises.
C6 - one call per revision by default: the prompt carries the whole batch and the reply carries
     diagnosis + proposed edit + self-check together, never three separate calls. Escalation to
     `frontier_model` happens only when that call's own `restructure_required` field says so
     (a second call, for that revision only) -- logged in `cost["calls_by_tier"]`, never hidden.

Local substitute mode (routines/registry.md, standing arrangement while no OpenAI credits exist):
`cheap_model`/`frontier_model` default to local CLI-backed identifiers run through
`local_chat_models.make_chat_model` at $0 real spend, so the cost ceiling can't organically trip
under this provider -- the mechanism itself is proven directly in
`tests/test_loop_research_step7.py` against a stub that reports a non-zero cost, independent of
whether today's run happens to exercise it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

import mujoco
import numpy as np

from packages.research.local_chat_models import make_chat_model
from packages.research.loop_research.entity_table import EntityTable, load_model_and_entities
from packages.research.loop_research.expr import ExpressionError
from packages.research.loop_research.mujoco_compiler import CompilationError, compile_scaffold
from packages.research.loop_research.rollout import Policy, run_batch, sample_constants
from packages.research.loop_research.structural_diff import (
    jaccard_distance,
    normalized_weight_distance,
    structural_diff,
    symbol_set,
    term_names,
    termination_causes,
)
from packages.research.loop_research.symbols import SymbolSyntaxError, parse_symbol


class NamingConstraintError(ValueError):
    """A reward term's or termination's ``name`` fails its naming-anchor rule. A naming-format
    rejection, not a compile failure in the MuJoCo sense -- grouped into
    ``_SCAFFOLD_COMPILE_ERRORS`` below so it takes the same repair-retry path
    (``_REPAIR_PROMPT``) as any other reason a revision doesn't stick.

    Terminations: 2026-12-04's rule, unchanged -- ``name`` must END with the leaf entity name of
    ``symbols[0]``. Reward terms: tightened by 2026-12-06 -- ``name`` must equal, exactly,
    ``f"{role}__{leaf}"`` with ``role`` drawn from a small closed vocabulary
    (``_REWARD_TERM_ROLE_TOKENS``), because 2026-12-04's suffix-only rule left `term_names`
    (G2/G3's largest-weighted `D` component) free to vary on an unconstrained free-form prefix
    (specs/012-.../increments/2026-12-06-closed-vocabulary-reward-term-naming.md)."""


_REWARD_TERM_ROLE_TOKENS: tuple[str, ...] = (
    "progress",
    "effort",
    "stability",
    "contact",
    "safety",
    "smoothness",
    "alignment",
    "bonus",
)


# Every exception a model-authored scaffold can legitimately trigger while compiling against a
# schema: an unresolvable/malformed symbol (CompilationError, SymbolSyntaxError), an expression
# using anything outside the whitelisted grammar (ExpressionError, e.g. a function name not in
# {abs, clamp, max, min}), or a name that fails its naming-anchor rule (NamingConstraintError,
# increments 2026-12-04/2026-12-06). All are `ValueError` subclasses but siblings of each other,
# not a shared parent -- catching only `CompilationError` here missed `ExpressionError` outright
# and crashed the loop instead of recording "revision N failed to compile" (found running this
# live: a reply used a function name outside expr.py's whitelist).
_SCAFFOLD_COMPILE_ERRORS = (CompilationError, ExpressionError, SymbolSyntaxError, NamingConstraintError)


def _check_name_anchoring(candidate: TrainingScaffold) -> None:
    """specs/012-.../increments/{2026-12-04-symbol-anchored-term-naming,
    2026-12-06-closed-vocabulary-reward-term-naming}.md. Purely a naming-format check -- does not
    touch `expression`/`predicate` semantics, weights, or which symbols a term may reference.

    Reward terms (2026-12-06, tightening 2026-12-04): ``name`` must equal, exactly,
    ``f"{role}__{leaf}"`` with ``role`` one of ``_REWARD_TERM_ROLE_TOKENS`` and ``leaf`` the leaf
    entity of ``symbols[0]``.

    Terminations (2026-12-04, unchanged): ``name`` must END with the leaf entity of
    ``symbols[0]``. Left looser deliberately -- `structural_diff.py`'s `term_names()` reads only
    `scaffold.reward_terms`, so a termination's exact name has no effect on `D` and tightening it
    further would be scope with no corresponding effect on the metric."""

    for entry in candidate.reward_terms:
        if not entry.symbols:
            continue  # unreachable in practice: construction requires >=1 symbol per entry
        try:
            leaf = parse_symbol(entry.symbols[0]).entity
        except SymbolSyntaxError:
            continue  # a malformed symbol is reported by the compile step itself, not here
        if entry.name not in {f"{role}__{leaf}" for role in _REWARD_TERM_ROLE_TOKENS}:
            raise NamingConstraintError(
                f"reward term name {entry.name!r} must equal '<role>__{leaf}' exactly, with "
                f"<role> one of {_REWARD_TERM_ROLE_TOKENS} -- increment 2026-12-06 "
                f"(symbols[0]={entry.symbols[0]!r})"
            )

    for entry in candidate.terminations:
        if not entry.symbols:
            continue  # unreachable in practice: construction requires >=1 symbol per entry
        try:
            leaf = parse_symbol(entry.symbols[0]).entity
        except SymbolSyntaxError:
            continue  # a malformed symbol is reported by the compile step itself, not here
        if not entry.name.endswith(leaf):
            raise NamingConstraintError(
                f"termination name {entry.name!r} must end in {leaf!r}, the leaf entity of its "
                f"own first symbol ({entry.symbols[0]!r}) -- increment 2026-12-04"
            )


def _check_name_uniqueness(candidate: TrainingScaffold) -> None:
    """specs/012-.../increments/2026-12-08-reward-term-name-collision-guard.md.

    2026-12-06's closed-vocabulary rule left a risk it named but did not resolve: two reward terms
    whose ``symbols[0]`` share the same leaf entity can legitimately receive the same role token
    from ``_REWARD_TERM_ROLE_TOKENS``, producing an identical ``name`` on two structurally distinct
    terms. `structural_diff.py`'s `term_names()` collapses that into one `frozenset` element and
    `normalized_weight_distance()`'s `{t.name: t.weight ...}` dict comprehension silently keeps
    only the last-written weight -- 0.55 of `D`'s total weight (0.40 + 0.15) exposed to a collision
    this guard never lets reach compilation. Loop-level validation only: does not touch
    `TrainingScaffold.__post_init__` (scaffold.py) or `structural_diff.py` itself -- see the
    increment's §2 for why both are out of scope here."""

    names = [t.name for t in candidate.reward_terms]
    seen: set[str] = set()
    for name in names:
        if name in seen:
            raise NamingConstraintError(
                f"reward term name {name!r} is used by more than one reward term in this "
                f"scaffold -- every reward term's name must be unique within the scaffold "
                f"(increment 2026-12-08)"
            )
        seen.add(name)


def _uncovered_entities(
    candidate: TrainingScaffold, entities: EntityTable
) -> dict[str, list[str]]:
    """specs/012-.../increments/2026-12-16-ground-truth-entity-coverage-feedback.md.

    Which joint/site/actuator/sensor names the schema defines that no reward term or termination
    references -- computed mechanically, reusing `entity_table.py`'s `EntityTable` and
    `symbols.py`'s `parse_symbol` (the same functions `_check_name_anchoring` above already calls),
    never a new heuristic. G1 does not catch this: it only checks that referenced symbols resolve,
    never what was left out. Read-only; does not decide anything by itself -- a caller shows this
    to the model (or not, per `ScaffoldLoopConfig.show_uncovered_entities`) and the model decides
    what, if anything, to do about an uncovered entity."""

    referenced: dict[str, set[str]] = {
        "joint": set(), "site": set(), "actuator": set(), "sensor": set()
    }
    for entry in (*candidate.reward_terms, *candidate.terminations):
        for sym in entry.symbols:
            try:
                parsed = parse_symbol(sym)
            except SymbolSyntaxError:
                continue
            if parsed.kind in referenced:
                referenced[parsed.kind].add(parsed.entity)
    return {
        kind: sorted(entities.names(kind) - referenced[kind])
        for kind in ("joint", "site", "actuator", "sensor")
        if entities.names(kind) - referenced[kind]
    }


from packages.research.loop_research.scaffold import (
    ModelTier,
    Provenance,
    RolloutBatch,
    RunStatus,
    TrainingScaffold,
)
# Reused rather than duplicated: smoke.py (build-order step "smoke", not a numbered spec step)
# already implements the exact JSON-shape parsing this loop's replies use -- same reward_terms /
# terminations / curriculum / randomization keys, same symbol grammar taught in its prompt.
from packages.research.loop_research.smoke import (
    _curriculum as _parse_curriculum,
    _parse_scaffold_json,
    _randomization as _parse_randomization,
    _reward_terms as _parse_reward_terms,
    _terminations as _parse_terminations,
)

LOOP_NAME = "scaffold_v1"


class LoopCallError(RuntimeError):
    """A model call could not be resolved or produced no usable reply."""


@dataclass(frozen=True)
class ScaffoldLoopConfig:
    """contracts/loop-contract.md `ScaffoldLoopConfig` -- defaults match the contract exactly.
    A run harness may pass smaller `episodes_per_batch`/`step_budget` for local tractability (the
    same scaling step2_run.py/step5_run.py already do for their own rollouts); the *defaults*
    below are the contract's numbers and are not edited here.

    `max_compile_retries` is new (2026-08-10, closing step 7's remaining gap -- see module
    docstring's note on the dof_removed permutation): bounds a same-revision repair loop, not an
    extra contract field the loop-contract.md dataclass shape defines, so it defaults to a small,
    cheap number rather than mirroring a contract default that doesn't exist.

    `success_stop_threshold` is new (increment 2026-12-10): opt-in early stop on a produced
    batch's `success_rate`. `None` (the default) preserves exact current behavior for every
    existing call site -- the check in `run_scaffold_loop` can never fire, so no already-committed
    gate result changes meaning. When set, the revision loop breaks as soon as a batch meets or
    exceeds the threshold, before `max_revisions` is reached.

    `stagnation_escalation`/`stagnation_tau` are new (increment 2026-12-14): the self-report
    escalation path (`_generate_revision`'s `restructure_required` check) has never been checked
    against whether it actually produced a structurally different scaffold -- see the increment
    for the grounding (both historical escalations landed below tau). `stagnation_escalation`
    (default `False`, preserving exact current behavior for every existing call site -- the check
    in `run_scaffold_loop` can never fire) opts a run into an independent check: when a cheap-tier
    revision's candidate differs from its own parent by less than `stagnation_tau` under
    `structural_diff.py`'s `structural_diff()` (the same function G2/G3 are graded with), one
    frontier-tier regeneration is forced for that revision, replacing the stagnant candidate and
    logged in a new, separately-tracked `calls_by_tier["frontier_stagnation"]` bucket -- distinct
    from the existing self-report `"frontier"` count, so the two escalation paths stay
    distinguishable in every future `run.json`. `stagnation_tau` is deliberately not defaulted to
    a literal here: the increment is explicit that tau must come from `tau.py`'s derivation (or a
    run log that already recorded a derived value), never a second hand-typed `0.0278` living
    beside the one in eval-contract.md. `run_scaffold_loop` raises eagerly, before any model call,
    if `stagnation_escalation=True` and `stagnation_tau` is left `None`.

    `show_uncovered_entities` is new (increment 2026-12-16): `_INITIAL_PROMPT`'s `self_check` field
    asks the model to self-report uncovered entities once, at revision 0, and the claim is never
    checked or read back (`_build_candidate` only consumes reward_terms/terminations/curriculum/
    randomization; `TrainingScaffold` has no `self_check` field at all). This flag replaces that
    reliance with a mechanically computed ground truth (`_uncovered_entities` below, reusing
    `entity_table.py`/`symbols.py` -- the same functions `_check_name_anchoring` already calls, not
    a new heuristic) shown in `_REVISION_PROMPT` every revision after the first. `False` (the
    default) leaves `_REVISION_PROMPT`'s formatted text byte-for-byte identical to every existing
    call site; adds zero model calls either way (fattens the existing single revision call's
    prompt, per C6, rather than adding a new one).

    `stagnation_feedback` is new (increment 2026-12-18): a different, independently-flagged
    mechanism from `stagnation_escalation` above, which never forces a different model tier.
    `scaffolds[-2]`/`scaffolds[-1]` are always the current scaffold's parent/self by the time
    `run_scaffold_loop` is about to build the *next* revision's prompt (`scaffolds.append(candidate);
    current = candidate` runs every iteration and `current` is never reassigned any other way), so
    `structural_diff(scaffolds[-2], scaffolds[-1])` -- zero new state, zero new model call -- is
    "how different was the scaffold I am about to revise from its own parent," computed the same
    way `_uncovered_entities` already is: unconditionally, cheap, rendered into `_REVISION_PROMPT`
    only when the flag is set. Shares `stagnation_tau` with `stagnation_escalation` (one tau, read
    from `tau.py`'s derivation or a run log, never a second hand-typed literal); the eager
    validation below widens to require it whenever *either* flag is set. `False` (the default)
    leaves `_REVISION_PROMPT`'s formatted text byte-for-byte identical to every existing call site;
    adds zero model calls either way. Composable with `stagnation_escalation`: a run can set
    either, both, or neither, and this does not change `stagnation_escalation`'s own behavior at
    all.

    `stagnation_component_feedback` is new (increment 2026-12-20): extends `stagnation_feedback`
    rather than acting as an independent third mechanism -- the eager validation below raises if
    this is `True` while `stagnation_feedback` is `False`, since this flag has nothing to attach to
    otherwise. When both are `True` and the same `own_diff` that drives `stagnation_feedback_line`
    falls below `stagnation_tau`, the prompt gains one further sentence naming the four weighted
    components (`term_names`/`symbol_set`/`termination_causes`/`weight_distance`, via
    `structural_diff.py`'s own already-public component functions -- no new metric) and which, if
    any, moved not at all, rather than leaving the model to infer what "a larger change" means.
    `False` (the default) leaves `_REVISION_PROMPT`'s formatted text byte-for-byte identical to
    every existing call site; adds zero model calls either way (same C6 pattern as every flag
    above).

    `stagnation_uncovered_nudge` is new (increment 2026-12-22): extends
    `stagnation_component_feedback` rather than acting as an independent fourth mechanism -- the
    eager validation below raises if this is `True` while `stagnation_component_feedback` is
    `False` or `show_uncovered_entities` is `False`, since this flag has nothing to attach to
    without both parents' already-computed values (`flat` and `uncovered` respectively). When all
    three flags are `True`, `own_diff < stagnation_tau`, and `"symbol_set"` is one of that
    revision's own flat components, `component_feedback_line` gains one further clause naming the
    specific schema entities `_uncovered_entities` (line computed unconditionally every revision,
    reused exactly, not a second call) already found uncovered -- closing the narrower failure mode
    named in 2026-12-20's own increment §5, where a model could move `symbol_set`'s jaccard distance
    by swapping between two entities the scaffold already references instead of adding new schema
    engagement. Renders nothing when `symbol_set` is not flat or no entity kind has an uncovered
    name. `False` (the default) leaves `_REVISION_PROMPT`'s formatted text byte-for-byte identical
    to every existing call site; adds zero model calls either way (same C6 pattern as every flag
    above). Does not close the deeper gap that a model can still pick a schema-real but
    task-irrelevant uncovered entity -- see the increment's own §5.

    `stagnation_uncovered_nudge_prioritize_saturated` is new (increment 2026-12-24): extends
    `stagnation_uncovered_nudge` rather than acting as an independent fifth mechanism -- the eager
    validation below raises if this is `True` while `stagnation_uncovered_nudge` is `False`, since
    this flag has nothing to attach to without the parent's own `uncovered_nudge` text already
    being built. When the parent's three preconditions already hold and at least one of this
    revision's own `batch.joint_saturation` keys (a field R3/C3 already puts in every revision
    prompt) is also in `uncovered["joint"]`, `uncovered_nudge` gains one further sentence naming
    those specific joints as rollout-observed, not picked blind. `joint_saturation` is read, never
    written; no new `RolloutBatch` field, no new state, no new model call. Renders nothing when no
    uncovered joint happens to be saturated this revision, in which case `uncovered_nudge` is
    byte-for-byte identical to 2026-12-22's own text. Does not claim a saturated joint is relevant
    to lift-and-place-to-height specifically, only that it was observed moving during the attempt
    -- see the increment's own §5.

    `show_reward_feedback` is new (increment 2026-12-26): an independent mechanism, not nested
    under any `stagnation_*` flag -- it needs only `batch` (`RolloutBatch.mean_reward`/
    `.mean_reward_breakdown`, increment 2026-12-26), already in scope whenever `current is not
    None`, exactly like `show_uncovered_entities`. `mujoco_compiler.py`'s `CompiledScaffold.step`
    has always computed `StepOutcome.reward`/`.reward_breakdown` from the scaffold's own compiled
    reward terms every step; `rollout.py` previously discarded both unread (grep-verified: no call
    site anywhere in this repo read either field before this increment). This flag surfaces the
    already-computed, previously-thrown-away per-step mean reward (and its per-term breakdown) as
    one more structured-evidence bullet in `_REVISION_PROMPT`, alongside termination_histogram/
    contact_events/joint_saturation -- diagnostic only, exactly like those three: nothing in this
    repo chooses actions by this reward (`_random_probe_policy` is schema-agnostic uniform noise,
    unaffected by this flag), so this mechanism cannot and does not claim the loop now "trains"
    against its own reward; it only lets the model SEE whether its own weights and expressions are
    producing sane, non-degenerate magnitudes. `False` (the default) leaves `_REVISION_PROMPT`'s
    formatted text byte-for-byte identical to every existing call site; adds zero model calls
    either way (same C6 pattern as every flag above).

    `reward_feedback_flag_smallest_term` is new (increment 2026-12-27): extends
    `show_reward_feedback` rather than acting as an independent mechanism -- the eager validation
    below raises if this is `True` while `show_reward_feedback` is `False`, since this flag has
    nothing to attach to without the parent's own `mean_reward_breakdown` already being rendered.
    2026-12-26's own increment (§5) named this exact gap on itself before any result was in: it
    surfaces the per-term reward breakdown but tells the model nothing about what to do with it.
    When both flags are `True` and `batch.mean_reward_breakdown` is non-empty,
    `reward_feedback_line` gains one further clause naming the term whose mean contribution has
    the smallest absolute value this batch -- `min(breakdown.items(), key=lambda kv: (abs(kv[1]),
    kv[0]))`, ties broken alphabetically for determinism -- as a candidate the model should
    consider reweighting or removing, because it moved the total least. This is a relative rank
    over the batch's own numbers, not a hand-picked magnitude threshold: no new constant is
    introduced, and nothing here edits a reward term itself (C1) -- it only names which existing
    term, by the scaffold's own evidence, contributed least. Renders nothing when
    `mean_reward_breakdown` is empty (e.g. the scaffold has zero reward terms, or
    `show_reward_feedback` is off). `False` (the default) leaves `_REVISION_PROMPT`'s formatted
    text byte-for-byte identical to every existing call site; adds zero model calls either way
    (same C6 pattern as every flag above).

    `reward_feedback_show_trend` is new (increment 2026-12-28): an independent sibling of
    `reward_feedback_flag_smallest_term` under the same parent -- the eager validation below
    raises if this is `True` while `show_reward_feedback` is `False`, since this flag has nothing
    to attach to without the parent's own `reward_feedback_line` already being rendered. It does
    not touch, read, or depend on `reward_feedback_flag_smallest_term`; the two compose in any
    combination. `mean_reward` (2026-12-26) was previously read only as the current batch's own
    isolated snapshot -- grep-verified before this increment that no call site anywhere compared
    it against a previous batch, unlike `stagnation_feedback_line`'s own `scaffolds[-2]`/
    `scaffolds[-1]` structural-diff comparison on the same kind of ordered, append-only list.
    When both flags are `True` and a previous batch exists (`len(batches) >= 2`), the line gains a
    clause naming whether this batch's `mean_reward` increased, decreased, or stayed the same
    relative to `batches[-2].mean_reward`, and by how much -- `batches[-2]` is already bound and
    requires no new state or model call. Renders nothing on the first batch (no previous batch
    exists) or when `show_reward_feedback` is `False`. `False` (the default) leaves
    `_REVISION_PROMPT`'s formatted text byte-for-byte identical to every existing call site; adds
    zero model calls either way (same C6 pattern as every flag above).

    `reward_feedback_show_term_trend` is new (increment 2026-12-31): a further independent sibling
    under the same `show_reward_feedback` parent, alongside `reward_feedback_flag_smallest_term`
    and `reward_feedback_show_trend` -- composes with either or both in any combination, and reads
    none of their state. 2026-12-28's own increment (§5) named this exact gap on itself before any
    result was in: `reward_feedback_show_trend` compares `mean_reward` -- a sum across every term
    -- so a "recovery" there says nothing about whether the specific term that regressed is the
    one that improved, only that the total did. This flag answers that at the term level instead
    of the aggregate: when `len(batches) >= 2` and both `batch.mean_reward_breakdown` and
    `batches[-2].mean_reward_breakdown` are non-empty, it compares them key-by-key over their
    shared terms and names which term moved the most in each direction since the previous
    revision's batch -- `batches[-2]` and both breakdown dicts are already bound and read nowhere
    else in this flag's own clause; zero new `RolloutBatch` field, zero new state, zero new model
    call. Renders nothing when there are no terms shared between the two breakdowns to compare, or
    when `show_reward_feedback` is `False`. `False` (the default) leaves `_REVISION_PROMPT`'s formatted
    text byte-for-byte identical to every existing call site; adds zero model calls either way
    (same C6 pattern as every flag above)."""

    max_revisions: int = 8
    episodes_per_batch: int = 64
    step_budget: int = 2_000_000
    usd_ceiling: float = 5.0
    cheap_model: str = "claude-code/haiku"
    frontier_model: str = "claude-code/sonnet"
    seed: int = 42
    prompt_version: str = "v1"
    max_compile_retries: int = 1
    success_stop_threshold: float | None = None
    stagnation_escalation: bool = False
    stagnation_tau: float | None = None
    show_uncovered_entities: bool = False
    stagnation_feedback: bool = False
    stagnation_component_feedback: bool = False
    stagnation_uncovered_nudge: bool = False
    stagnation_uncovered_nudge_prioritize_saturated: bool = False
    show_reward_feedback: bool = False
    reward_feedback_flag_smallest_term: bool = False
    reward_feedback_show_trend: bool = False
    reward_feedback_show_term_trend: bool = False


@dataclass(frozen=True)
class ScaffoldLoopResult:
    """contracts/loop-contract.md `ScaffoldLoopResult`. Frozen dataclass and tuples: a revision
    history that can be mutated after the fact is not evidence (loop-contract.md)."""

    scaffolds: tuple[TrainingScaffold, ...]
    batches: tuple[RolloutBatch, ...]
    status: RunStatus
    cost: Mapping[str, Any]


_SYMBOL_GRAMMAR = """Symbol grammar — every "symbols" entry must be a dotted path in one of these exact forms:
- "joint.<name>" or "joint.<name>.qpos" or "joint.<name>.qvel" (scalar)
- "body.<name>.pos.x" / ".pos.y" / ".pos.z" (a body has no default; you must pick an axis)
- "site.<name>.pos.x" / ".pos.y" / ".pos.z" (same)
- "actuator.<name>" or "actuator.<name>.ctrl" or "actuator.<name>.force" (scalar)
- "sensor.<name>" (scalar, first channel)
- "const.<name>": DO NOT USE THIS unless "<name>" also appears as the "parameter" of an entry in
  "randomization" below, spelled exactly the same. An expression referencing "const.foo" with no
  "randomization" entry named "foo" will fail to compile and the whole revision will be discarded.
  For any fixed threshold or offset (a target height, a tolerance, a bonus) just write the number
  directly in the expression (e.g. "0.35", "0.03") instead of naming it "const.<name>".

Expressions may use ONLY: the symbols above, numeric literals, "+", "-", "*", "/", comparisons
(">", "<", ">=", "<=", "=="), and these four function calls: abs(x), min(a, b, ...), max(a, b, ...),
clamp(x, lo, hi). No other function name is permitted -- not sqrt, not pow, not round, not clip
(the clamping function is spelled "clamp", not "clip"). Using any function outside this exact list
of four will fail to compile and the whole revision will be discarded. If you need a square root
or a power, restructure the expression to avoid it (e.g. compare squared distances instead of
taking a square root).

Naming rule for reward terms: every reward term's "name" must equal, EXACTLY, "<role>__<leaf>"
where <leaf> is the leaf entity name of its own first listed "symbols" entry (symbols[0]) -- e.g.
symbols[0]="site.shelf_target.pos.z" has leaf entity "shelf_target" -- and <role> is ONE of these
eight fixed tokens, chosen for whichever best describes what the term is doing: "progress",
"effort", "stability", "contact", "safety", "smoothness", "alignment", "bonus". No other prefix,
suffix, or separator is allowed. Valid: "progress__shelf_target". Invalid: "lift_shelf_target"
(role not in the list), "progress_shelf_target" (wrong separator, must be a double underscore),
"progress__shelf_target_zone" (extra text after the leaf). A reward term name that does not match
this exactly will fail to compile and the whole revision will be discarded.

Naming rule for terminations: every termination's "name" must END with the leaf entity name of its
own first listed "symbols" entry (symbols[0]) -- e.g. "success_shelf_target" or
"shelf_target_reached" (any prefix you choose, joined to that exact leaf; no fixed vocabulary
required here). A termination name that does not end this way will fail to compile and the whole
revision will be discarded."""

_INITIAL_PROMPT = """You are designing an RL training scaffold for one specific robot.

Robot entities parsed from its schema (only these names exist; anything else will fail a static
resolution gate):
{entity_table}

Task: {task}

{grammar}

Return ONE JSON object, no prose, no code fences, with exactly these keys:
- "reward_terms": list of {{"name", "weight" (float), "expression" (Python-like, using only
  the symbols above, "+", "-", "*", "/", comparisons, and min/max/abs/clamp), "symbols" (list of
  every dotted ref used in "expression"), "rationale"}}
- "terminations": list of {{"name", "predicate" (boolean expression, same rules), "symbols",
  "cause_label"}}
- "curriculum": list of {{"stage" (int), "parameter", "range" ([lo, hi]), "advance_when"}}
- "randomization": list of {{"parameter", "range" ([lo, hi]), "distribution"}}
- "self_check": one sentence naming any actuated joint, site, or sensor in the entity table above
  that this scaffold's reward_terms and terminations do NOT reference, and why leaving it out is
  correct for this task. If every entity is referenced, say so explicitly.

Every reward term and every termination must reference at least one symbol from the entity table
above. Ground every choice in THIS robot's actuators, joints, sites and sensors — not a generic
template."""

_REVISION_PROMPT = """You are revising an RL training scaffold for one specific robot, using
rollout evidence from the previous revision. Read the evidence below before changing anything --
every edit must be traceable to something in it.

Robot entities parsed from its schema (only these names exist; anything else will fail a static
resolution gate):
{entity_table}

Task: {task}

{grammar}

Current scaffold (revision {revision}, about to become revision {next_revision}):
{current_scaffold_json}

Rollout evidence from running the current scaffold for {episodes} episodes -- this is why you are
being asked to revise it:
- termination_histogram (why episodes ended, keyed by the cause_label your own terminations
  declared): {termination_histogram}
- contact_events: {contact_events}
- joint_saturation (fraction of steps each limited joint spent at its limit): {joint_saturation}
- success_rate (context only -- do not revise from this number alone; the histogram above is why
  it is what it is): {success_rate}{reward_feedback_line}{uncovered_entities_line}{stagnation_feedback_line}{component_feedback_line}

Return ONE JSON object, no prose, no code fences, with exactly these keys:
- "diagnosis": one or two sentences on what the evidence above indicates is going wrong or right.
- "restructure_required": true only if the fix needs a larger rethink than a numeric/weight nudge
  can achieve -- most revisions should set this false.
- "self_check": one sentence confirming every symbol referenced below appears in the entity table
  above.
- "reward_terms", "terminations", "curriculum", "randomization": the revised scaffold, same shape
  as before. Keep a term unchanged if the evidence does not call for a change to it.

Every reward term and every termination must reference at least one symbol from the entity table
above. Ground every choice in THIS robot's actuators, joints, sites and sensors — not a generic
template."""


_REPAIR_PROMPT = """Your last reply for this robot failed to compile. Fix ONLY the problem named
below and return the corrected scaffold -- do not otherwise redesign it.

Robot entities parsed from its schema (only these names exist; anything else will fail a static
resolution gate):
{entity_table}

{grammar}

Your last reply:
{failed_json}

Compile error (fix exactly this):
{error}

Return ONE JSON object, no prose, no code fences, with exactly these keys: "reward_terms",
"terminations", "curriculum", "randomization" -- same shape as your last reply, corrected."""


def _entity_lines(entities: EntityTable) -> str:
    return "\n".join(
        f"  {kind}: {', '.join(sorted(names))}"
        for kind, names in (
            ("joint", entities.joints),
            ("body", entities.bodies),
            ("site", entities.sites),
            ("actuator", entities.actuators),
            ("sensor", entities.sensors),
        )
        if names
    )


def _scaffold_to_prompt_dict(scaffold: TrainingScaffold) -> dict:
    return {
        "reward_terms": [asdict(t) for t in scaffold.reward_terms],
        "terminations": [asdict(t) for t in scaffold.terminations],
        "curriculum": [asdict(c) for c in scaffold.curriculum],
        "randomization": [asdict(r) for r in scaffold.randomization],
    }


def _invoke(provider_model: str, prompt: str) -> str:
    provider, _, model_name = provider_model.partition("/")
    if not provider or not model_name:
        raise LoopCallError(f"expected 'provider/model', got {provider_model!r}")
    model = make_chat_model(model_name, provider=provider)
    if model is None:
        raise LoopCallError(f"provider {provider_model!r} did not resolve to a model")
    reply = model.invoke(prompt)
    if not getattr(reply, "content", None):
        raise LoopCallError(f"provider {provider_model!r} returned an empty reply")
    return reply.content


def _generate_revision(
    prompt: str, config: ScaffoldLoopConfig, *, allow_escalation: bool, force_frontier: bool = False
) -> tuple[dict, ModelTier, list[str]]:
    """One revision step (C6): a cheap-tier call, escalated to the frontier tier only if that
    call's own reply asks for it. Returns (parsed_json, tier_that_produced_the_accepted_edit,
    calls_made).

    `force_frontier` (increment 2026-12-14) skips the cheap call and the self-report check
    entirely, calling `config.frontier_model` directly -- used only by the stagnation-escalation
    retry in `run_scaffold_loop`, never by the happy path. Its call is logged as
    `"frontier_stagnation"`, not `"frontier"`, so the two escalation paths (self-report vs.
    structural-diff-triggered) stay distinguishable in `calls_by_tier`; the returned `tier` is
    still the real `ModelTier` ("frontier") since that is what actually produced the reply and is
    what `TrainingScaffold.provenance.model_tier` must record."""

    if force_frontier:
        content = _invoke(config.frontier_model, prompt)
        parsed = _parse_scaffold_json(content)
        return parsed, "frontier", ["frontier_stagnation"]

    content = _invoke(config.cheap_model, prompt)
    parsed = _parse_scaffold_json(content)
    calls: list[str] = ["cheap"]
    tier: ModelTier = "cheap"

    if allow_escalation and bool(parsed.get("restructure_required", False)):
        content = _invoke(config.frontier_model, prompt)
        parsed = _parse_scaffold_json(content)
        calls.append("frontier")
        tier = "frontier"

    return parsed, tier, calls


def _build_candidate(
    parsed: dict,
    tier: ModelTier,
    config: ScaffoldLoopConfig,
    *,
    schema_path: Path,
    schema_digest: str,
    task_text: str,
    parent_id: str | None,
    motivating_batch_id: str | None,
) -> TrainingScaffold:
    return TrainingScaffold(
        scaffold_id=f"sc_{uuid.uuid4().hex[:12]}",
        schema_id=schema_path.stem,
        schema_digest=schema_digest,
        task_text=task_text,
        reward_terms=_parse_reward_terms(parsed.get("reward_terms", [])),
        terminations=_parse_terminations(parsed.get("terminations", [])),
        curriculum=_parse_curriculum(parsed.get("curriculum", [])),
        randomization=_parse_randomization(parsed.get("randomization", [])),
        provenance=Provenance(
            prompt_version=config.prompt_version,
            model_id=config.cheap_model if tier == "cheap" else config.frontier_model,
            model_tier=tier,
            seed=config.seed,
            cost_usd=0.0,
        ),
        parent_scaffold_id=parent_id,
        motivating_batch_id=motivating_batch_id,
    )


def _dry_run_compile(candidate: TrainingScaffold, model: mujoco.MjModel, entities, config: ScaffoldLoopConfig):
    """Construction alone (mujoco_compiler.compile_scaffold) only compiles each expression's
    syntax tree -- it does not evaluate it, so a reward/termination expression that references a
    `const.*` symbol with no matching `randomization` entry (unbound at runtime) passes
    construction and only fails on the first real `.step()`, deep inside a rollout. A one-step dry
    run here catches that deterministically (the same expression tree fails on every step, not
    just some), so it counts as this revision failing to compile (spec.md §3) rather than crashing
    the loop the first time a rollout actually exercises it. Returns the compiled factory on
    success; raises one of `_SCAFFOLD_COMPILE_ERRORS` on failure."""

    compiled_factory = lambda c=candidate: compile_scaffold(c, model, entities)  # noqa: E731
    probe = compiled_factory()
    probe.reset()
    probe.step(np.zeros(model.nu), sample_constants(candidate, np.random.default_rng(config.seed)))
    return compiled_factory


def _produce_compiling_candidate(
    prompt: str,
    config: ScaffoldLoopConfig,
    model: mujoco.MjModel,
    entities,
    *,
    allow_escalation: bool,
    force_frontier: bool = False,
    schema_path: Path,
    schema_digest: str,
    task_text: str,
    parent_id: str | None,
    motivating_batch_id: str | None,
):
    """Generate a scaffold that actually compiles, with a bounded, same-revision repair loop
    (`config.max_compile_retries`) when it doesn't the first time.

    Added 2026-08-10 to close step 7's remaining exit-criterion-2 gap (routines/registry.md
    2026-08-09: the G2 `dof_removed` permutation aborted with no scaffold, twice, because the
    cheap-tier model referenced an unbound `const.target_height` and had no way to know it had --
    the loop discarded that information instead of showing it back. This is a loop-structure
    change in the sense loop-contract.md's "Expected shape of a revision step" diagram describes
    (what feedback the loop gives before deciding to abort a revision), not a hand-tuned fix for
    one permutation: the repair prompt below is generic over any `_SCAFFOLD_COMPILE_ERRORS`
    message, not specific to `dof_removed` or to `const.target_height`.

    Repair calls never escalate to the frontier tier (kept simple and cheap -- C6 already bounds
    the happy path to one call per revision; this only adds calls when the happy path failed) and
    are logged in the returned `calls` list like any other call, so cost accounting stays honest.

    Raises the last `_SCAFFOLD_COMPILE_ERRORS`/construction exception if every attempt fails.
    """

    parsed, tier, calls = _generate_revision(
        prompt, config, allow_escalation=allow_escalation, force_frontier=force_frontier
    )
    attempt = 0
    while True:
        candidate = _build_candidate(
            parsed,
            tier,
            config,
            schema_path=schema_path,
            schema_digest=schema_digest,
            task_text=task_text,
            parent_id=parent_id,
            motivating_batch_id=motivating_batch_id,
        )
        try:
            _check_name_anchoring(candidate)
            _check_name_uniqueness(candidate)
            compiled_factory = _dry_run_compile(candidate, model, entities, config)
            return candidate, compiled_factory, tier, calls, attempt
        except _SCAFFOLD_COMPILE_ERRORS as exc:
            if attempt >= config.max_compile_retries:
                raise
            attempt += 1
            repair_prompt = _REPAIR_PROMPT.format(
                entity_table=_entity_lines(entities),
                grammar=_SYMBOL_GRAMMAR,
                failed_json=json.dumps(
                    {k: parsed.get(k, []) for k in
                     ("reward_terms", "terminations", "curriculum", "randomization")},
                    indent=2,
                ),
                error=str(exc),
            )
            content = _invoke(config.cheap_model, repair_prompt)
            parsed = _parse_scaffold_json(content)
            tier = "cheap"
            calls = calls + ["cheap"]


def _random_probe_policy(model: mujoco.MjModel, seed: int) -> Policy:
    """A schema-agnostic rollout policy: bounded uniform noise per actuator, seeded. Not learned
    and not claimed to be good (spec.md §2 puts policy quality out of scope for this spec) -- it
    only needs to move the robot enough that rollout evidence is not universally the same
    termination cause every episode. Uses each actuator's own `ctrlrange` rather than a fixed
    per-schema constant, so it works unmodified whether it is driving dev-a, dev-b, or a G2
    permutation of either."""

    rng = np.random.default_rng(seed)
    limited = model.actuator_ctrllimited.astype(bool)
    lo = np.where(limited, model.actuator_ctrlrange[:, 0], -1.0)
    hi = np.where(limited, model.actuator_ctrlrange[:, 1], 1.0)

    def policy(constants: Mapping[str, float], step: int) -> np.ndarray:
        return rng.uniform(lo, hi)

    return policy


def run_scaffold_loop(
    schema_path: Path, task_text: str, *, config: ScaffoldLoopConfig
) -> ScaffoldLoopResult:
    """contracts/loop-contract.md `ScaffoldLoopRunner.__call__`. See the module docstring for
    where each hard constraint (C1-C6) is enforced."""

    if (config.stagnation_escalation or config.stagnation_feedback) and config.stagnation_tau is None:
        raise ValueError(
            "stagnation_tau must be set when stagnation_escalation=True or stagnation_feedback=True "
            "(increments 2026-12-14/2026-12-18) -- tau must come from tau.py's derivation or a run "
            "log that already recorded a derived value, never a second hand-typed literal beside "
            "eval-contract.md's. Failing fast, before any model call, rather than silently "
            "defaulting to a number that would disable the check while a flag reads as enabled."
        )

    if config.stagnation_component_feedback and not config.stagnation_feedback:
        raise ValueError(
            "stagnation_component_feedback=True has nothing to attach to when stagnation_feedback "
            "is False (increment 2026-12-20): it extends the existing stagnation_feedback_line "
            "rather than acting as an independent third mechanism. Failing fast on the nonsensical "
            "combination rather than letting it render as a silent no-op."
        )

    if config.stagnation_uncovered_nudge and not (
        config.stagnation_component_feedback and config.show_uncovered_entities
    ):
        raise ValueError(
            "stagnation_uncovered_nudge=True has nothing to attach to unless both "
            "stagnation_component_feedback=True and show_uncovered_entities=True (increment "
            "2026-12-22): it reuses component_feedback_line's own `flat` list and the "
            "unconditionally-computed `uncovered` dict, neither of which exists without both "
            "parent flags. Failing fast on the nonsensical combination rather than letting it "
            "render as a silent no-op."
        )

    if config.stagnation_uncovered_nudge_prioritize_saturated and not config.stagnation_uncovered_nudge:
        raise ValueError(
            "stagnation_uncovered_nudge_prioritize_saturated=True has nothing to attach to when "
            "stagnation_uncovered_nudge is False (increment 2026-12-24): it extends the parent "
            "flag's own uncovered_nudge text rather than acting as an independent fifth mechanism. "
            "Failing fast on the nonsensical combination rather than letting it render as a silent "
            "no-op."
        )

    if config.reward_feedback_flag_smallest_term and not config.show_reward_feedback:
        raise ValueError(
            "reward_feedback_flag_smallest_term=True has nothing to attach to when "
            "show_reward_feedback is False (increment 2026-12-27): it extends the parent flag's "
            "own reward_feedback_line rather than acting as an independent mechanism. Failing fast "
            "on the nonsensical combination rather than letting it render as a silent no-op."
        )

    if config.reward_feedback_show_trend and not config.show_reward_feedback:
        raise ValueError(
            "reward_feedback_show_trend=True has nothing to attach to when show_reward_feedback "
            "is False (increment 2026-12-28): it extends the parent flag's own "
            "reward_feedback_line rather than acting as an independent mechanism. Failing fast on "
            "the nonsensical combination rather than letting it render as a silent no-op."
        )

    if config.reward_feedback_show_term_trend and not config.show_reward_feedback:
        raise ValueError(
            "reward_feedback_show_term_trend=True has nothing to attach to when "
            "show_reward_feedback is False (increment 2026-12-31): it extends the parent flag's "
            "own reward_feedback_line rather than acting as an independent mechanism. Failing "
            "fast on the nonsensical combination rather than letting it render as a silent no-op."
        )

    schema_path = Path(schema_path)
    schema_digest = "sha256:" + hashlib.sha256(schema_path.read_bytes()).hexdigest()
    model, entities = load_model_and_entities(schema_path)
    entity_table_text = _entity_lines(entities)
    max_steps = min(config.step_budget, 500)  # see module docstring: step_budget is the
    # contract's much larger training-step field; this run-time cap is the same kind of scaling
    # step2_run.py/step5_run.py already apply to their own rollouts (max_steps=300), not a change
    # to the contract's own numbers.

    scaffolds: list[TrainingScaffold] = []
    batches: list[RolloutBatch] = []
    cost_usd_total = 0.0
    calls_by_tier = {"cheap": 0, "frontier": 0}
    # Diagnostic only (increment 2026-12-14): which revision indices actually forced a
    # stagnation-triggered regeneration. `calls_by_tier["frontier_stagnation"]` already says
    # *how many* times it fired; this says *which* revisions, so a recheck can attribute a
    # specific D(parent, child) to a specific firing rather than only a run-wide total. Additive
    # only -- no existing field's meaning changes, and it is always `[]` when the flag is off.
    stagnation_fired_at_revisions: list[int] = []

    parent_id: str | None = None
    motivating_batch_id: str | None = None
    current: TrainingScaffold | None = None

    def _aborted(status: RunStatus, **extra: Any) -> ScaffoldLoopResult:
        return ScaffoldLoopResult(
            scaffolds=tuple(scaffolds),
            batches=tuple(batches),
            status=status,
            cost={
                "usd_total": round(cost_usd_total, 6),
                "usd_ceiling": config.usd_ceiling,
                "ceiling_hit": status == "aborted_cost",
                "calls_by_tier": dict(calls_by_tier),
                "stagnation_fired_at_revisions": list(stagnation_fired_at_revisions),
                **extra,
            },
        )

    for revision in range(config.max_revisions + 1):
        # C5: checked before every call, not after -- a breach never starts a call it can't pay
        # for, and the abort carries whatever was already produced rather than raising.
        if cost_usd_total >= config.usd_ceiling:
            return _aborted("aborted_cost")

        if current is None:
            prompt = _INITIAL_PROMPT.format(
                entity_table=entity_table_text, task=task_text, grammar=_SYMBOL_GRAMMAR
            )
        else:
            batch = batches[-1]
            # Increment 2026-12-26: computed unconditionally (cheap, no model call, pure read of
            # fields run_batch already populates) so the line is available either way; only
            # rendered into the prompt when the flag is on, below.
            # Increment 2026-12-27: extends reward_feedback_line with the term whose mean
            # contribution has the smallest absolute value this batch -- a relative rank over the
            # batch's own numbers (ties broken alphabetically), not a hand-picked threshold. Zero
            # new state, zero new model call, computed only from batch.mean_reward_breakdown
            # (already bound above when the parent flag is on).
            smallest_term_line = ""
            if (
                config.show_reward_feedback
                and config.reward_feedback_flag_smallest_term
                and batch.mean_reward_breakdown
            ):
                smallest_name, smallest_value = min(
                    batch.mean_reward_breakdown.items(), key=lambda kv: (abs(kv[1]), kv[0])
                )
                smallest_term_line = (
                    f" Of these, '{smallest_name}' contributed the least in magnitude this batch "
                    f"({round(smallest_value, 4)}) -- consider reweighting or removing it rather "
                    "than leaving it unchanged by default."
                )
            # Increment 2026-12-28: an independent sibling of the smallest-term clause above,
            # under the same parent flag -- names whether this batch's own mean_reward moved up
            # or down relative to the *previous* batch, the same scaffolds[-2]/scaffolds[-1]-style
            # parent/child comparison stagnation_feedback_line already applies to structural diff,
            # applied here to a field (mean_reward) nothing in this module had compared across
            # revisions before. Zero new state, zero new model call: batches[-2] is already bound
            # by the time batches[-1] exists.
            trend_line = ""
            if config.show_reward_feedback and config.reward_feedback_show_trend and len(batches) >= 2:
                prev_mean = batches[-2].mean_reward
                delta = batch.mean_reward - prev_mean
                direction = "increased" if delta > 0 else ("decreased" if delta < 0 else "stayed the same")
                trend_line = (
                    f" Relative to the previous revision's batch (mean_total={prev_mean:.4f}), "
                    f"this batch's mean reward {direction} by {abs(delta):.4f}."
                )
            # Increment 2026-12-31: a further independent sibling under the same parent flag --
            # 2026-12-28's own aggregate trend_line compares mean_reward, a sum across every term;
            # this compares the breakdown dicts key-by-key over their shared terms and names which
            # specific term moved the most in each direction. Zero new state, zero new model call:
            # batches[-2] and both breakdown dicts are already bound whenever the parent flag is on.
            term_trend_line = ""
            if config.show_reward_feedback and config.reward_feedback_show_term_trend and len(batches) >= 2:
                prev_breakdown = batches[-2].mean_reward_breakdown
                shared = sorted(set(batch.mean_reward_breakdown) & set(prev_breakdown))
                term_deltas = {k: batch.mean_reward_breakdown[k] - prev_breakdown[k] for k in shared}
                if term_deltas:
                    most_regressed = min(term_deltas.items(), key=lambda kv: (kv[1], kv[0]))
                    most_improved = max(term_deltas.items(), key=lambda kv: (kv[1], kv[0]))
                    term_trend_line = (
                        " Per-term change vs the previous revision's batch: "
                        f"'{most_regressed[0]}' moved most in the negative direction "
                        f"({most_regressed[1]:+.4f}); '{most_improved[0]}' moved most in the "
                        f"positive direction ({most_improved[1]:+.4f})."
                    )
            reward_feedback_line = (
                "\n- reward_feedback (mean per-step value of this scaffold's own reward terms "
                "over the batch, never used to choose actions -- diagnostic only, not a training "
                f"signal): mean_total={batch.mean_reward:.4f}, by_term="
                f"{json.dumps({k: round(v, 4) for k, v in batch.mean_reward_breakdown.items()})}"
                f"{trend_line}{smallest_term_line}{term_trend_line}"
                if config.show_reward_feedback
                else ""
            )
            # Increment 2026-12-16: computed unconditionally (cheap, no model call) so the line is
            # available either way; only rendered into the prompt when the flag is on, below.
            uncovered = _uncovered_entities(current, entities)
            uncovered_entities_line = (
                "\n- uncovered_entities (ground truth, computed from the schema -- not a "
                f"self-report; empty means full coverage): {json.dumps(uncovered)}"
                if config.show_uncovered_entities
                else ""
            )
            # Increment 2026-12-18: `current` is always `scaffolds[-1]` at loop-top (set via
            # `current = candidate` every iteration, never reassigned any other way), so this is
            # "how different was the scaffold I am about to revise from its own parent" -- zero
            # new state, zero new model call, computed the same way as `uncovered` above.
            own_diff = structural_diff(scaffolds[-2], scaffolds[-1]) if len(scaffolds) >= 2 else None
            stagnation_feedback_line = (
                "\n- stagnation_notice: your last edit changed this scaffold from its own parent "
                f"by D={own_diff:.4f} under the same structural-diff metric G2/G3 are graded with "
                f"(tau={config.stagnation_tau:.4f} is the threshold the gates use to call a change "
                "real). "
                + (
                    "This is BELOW tau -- the last edit did not register as a real structural "
                    "change. Make a larger change this revision: a different reward term, a "
                    "different termination cause, a removed or added curriculum stage -- not a "
                    "weight or wording tweak."
                    if own_diff < config.stagnation_tau
                    else "This is above tau -- the last edit registered as a real structural change."
                )
                if config.stagnation_feedback and own_diff is not None
                else ""
            )
            # Increment 2026-12-20: extends stagnation_feedback_line's own "below tau" branch with
            # the four-component breakdown of the exact same scaffolds[-2]/scaffolds[-1] pair --
            # zero new state, zero new model call, computed via structural_diff.py's own existing
            # public component functions (no new metric).
            component_feedback_line = ""
            if (
                config.stagnation_component_feedback
                and own_diff is not None
                and own_diff < config.stagnation_tau
            ):
                parent, child = scaffolds[-2], scaffolds[-1]
                components = {
                    "term_names": jaccard_distance(term_names(parent), term_names(child)),
                    "symbol_set": jaccard_distance(symbol_set(parent), symbol_set(child)),
                    "termination_causes": jaccard_distance(
                        termination_causes(parent), termination_causes(child)
                    ),
                    "weight_distance": normalized_weight_distance(parent, child),
                }
                flat = [name for name, value in components.items() if value == 0.0]
                # Increment 2026-12-22: extends the flat-component branch with the specific
                # uncovered entities `uncovered` (computed unconditionally above, line ~730) found
                # -- zero new state, zero new model call, no second call to _uncovered_entities.
                uncovered_nudge = ""
                if (
                    config.stagnation_uncovered_nudge
                    and "symbol_set" in flat
                    and any(uncovered.values())
                ):
                    uncovered_nudge = (
                        " These schema entities are not yet referenced by any reward term or "
                        f"termination: {json.dumps(uncovered)}. Prefer referencing one of these "
                        "over swapping between entities this scaffold already references -- that "
                        "would move symbol_set without adding any new schema engagement."
                    )
                    # Increment 2026-12-24: extends the base uncovered_nudge text with whichever
                    # uncovered joints this revision's own rollout already drove to a limit --
                    # `batch` is already bound above (loop-top), `joint_saturation` is already
                    # rendered elsewhere in the same prompt. Zero new state, zero new model call.
                    saturated_uncovered_joints = sorted(
                        set(uncovered.get("joint", [])) & set(batch.joint_saturation)
                    )
                    if (
                        config.stagnation_uncovered_nudge_prioritize_saturated
                        and saturated_uncovered_joints
                    ):
                        uncovered_nudge += (
                            " Of those, this rollout's own joint_saturation already flagged "
                            f"{saturated_uncovered_joints} as spending part of the batch at their "
                            "limit -- that is observed behavior from this attempt, not a name "
                            "picked blind; prefer one of these over the rest of the uncovered set."
                        )
                component_feedback_line = (
                    " Component breakdown of that D: "
                    f"{json.dumps({k: round(v, 4) for k, v in components.items()})}. "
                    + (
                        f"{' and '.join(flat)} did not move at all -- a weight nudge or a renamed "
                        "term is not enough; change which schema entities or termination causes "
                        "this scaffold references."
                        if flat
                        else "Every component moved at least slightly, but not enough in "
                        "aggregate to clear tau."
                    )
                    + uncovered_nudge
                )
            prompt = _REVISION_PROMPT.format(
                entity_table=entity_table_text,
                task=task_text,
                grammar=_SYMBOL_GRAMMAR,
                revision=revision - 1,
                next_revision=revision,
                current_scaffold_json=json.dumps(_scaffold_to_prompt_dict(current), indent=2),
                episodes=batch.episodes,
                termination_histogram=json.dumps(dict(batch.termination_histogram)),
                contact_events=json.dumps(dict(batch.contact_events)),
                joint_saturation=json.dumps({k: round(v, 3) for k, v in batch.joint_saturation.items()}),
                success_rate=round(batch.success_rate, 3),
                reward_feedback_line=reward_feedback_line,
                uncovered_entities_line=uncovered_entities_line,
                stagnation_feedback_line=stagnation_feedback_line,
                component_feedback_line=component_feedback_line,
            )

        try:
            candidate, compiled_factory, tier, calls, repairs = _produce_compiling_candidate(
                prompt,
                config,
                model,
                entities,
                allow_escalation=current is not None,
                schema_path=schema_path,
                schema_digest=schema_digest,
                task_text=task_text,
                parent_id=parent_id,
                motivating_batch_id=motivating_batch_id,
            )

            # Increment 2026-12-14: an independent, structural check on top of the self-report
            # escalation above. `tier == "cheap"` excludes a revision that already escalated via
            # self-report this same revision -- never a second, redundant frontier call on top of
            # that one. The regenerated candidate REPLACES the stagnant one, not supplements it
            # (module docstring / ScaffoldLoopConfig docstring): at most one extra call for this
            # revision, the same shape the self-report path already has.
            if (
                config.stagnation_escalation
                and current is not None
                and tier == "cheap"
                and structural_diff(current, candidate) < config.stagnation_tau
            ):
                candidate, compiled_factory, tier, retry_calls, retry_repairs = (
                    _produce_compiling_candidate(
                        prompt,
                        config,
                        model,
                        entities,
                        allow_escalation=True,
                        force_frontier=True,
                        schema_path=schema_path,
                        schema_digest=schema_digest,
                        task_text=task_text,
                        parent_id=parent_id,
                        motivating_batch_id=motivating_batch_id,
                    )
                )
                calls = calls + retry_calls
                repairs = repairs + retry_repairs
                stagnation_fired_at_revisions.append(revision)
        except (LoopCallError, ValueError, json.JSONDecodeError, KeyError, TypeError) as exc:
            if isinstance(exc, _SCAFFOLD_COMPILE_ERRORS):
                kind = f"failed to compile (after {config.max_compile_retries} repair attempt(s))"
            elif isinstance(exc, (LoopCallError, json.JSONDecodeError)):
                kind = "call failed"
            else:
                kind = "produced an invalid scaffold"
            return _aborted("aborted_error", error=f"revision {revision} {kind}: {exc}")

        for call_tier in calls:
            # `.get(..., 0)` rather than a bare `calls_by_tier[call_tier] +=` (pre-2026-12-14: only
            # ever "cheap"/"frontier", both pre-seeded): a call label the dict doesn't already
            # have a key for -- "frontier_stagnation" being the first -- must not KeyError.
            calls_by_tier[call_tier] = calls_by_tier.get(call_tier, 0) + 1
        # Local substitute providers (routines/registry.md) report no per-call cost; a real
        # provider's per-call spend would accumulate into cost_usd_total here instead of the
        # literal 0.0 every local call reports today.
        cost_usd_total += 0.0
        if repairs:
            calls_by_tier["compile_repairs"] = calls_by_tier.get("compile_repairs", 0) + repairs

        scaffolds.append(candidate)
        current = candidate

        if revision == config.max_revisions:
            break

        batch = run_batch(
            candidate,
            model,
            compiled_factory,
            _random_probe_policy(model, config.seed + revision),
            batch_id=f"rb_{uuid.uuid4().hex[:12]}",
            episodes=config.episodes_per_batch,
            max_steps=max_steps,
            seed=config.seed + revision,
        )
        batches.append(batch)
        if (
            config.success_stop_threshold is not None
            and batch.success_rate >= config.success_stop_threshold
        ):
            break
        parent_id = candidate.scaffold_id
        motivating_batch_id = batch.batch_id

    return ScaffoldLoopResult(
        scaffolds=tuple(scaffolds),
        batches=tuple(batches),
        status="completed",
        cost={
            "usd_total": round(cost_usd_total, 6),
            "usd_ceiling": config.usd_ceiling,
            "ceiling_hit": False,
            "calls_by_tier": dict(calls_by_tier),
            "stagnation_fired_at_revisions": list(stagnation_fired_at_revisions),
        },
    )


__all__ = ["LOOP_NAME", "LoopCallError", "ScaffoldLoopConfig", "ScaffoldLoopResult", "run_scaffold_loop"]
