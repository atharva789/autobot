# Increment 2026-12-16 — ground-truth entity-coverage feedback

**Status:** implemented and executed 2026-12-17 — outcome `confirms_if` (§7). Same propose/execute
split 2026-11-09/2026-12-02/2026-12-04/2026-12-06/2026-12-08/2026-12-10/2026-12-12/2026-12-14 used.
**Targets:** loop structure — "what feedback it sees" (routine prompt §5 / v2 §"Decide what
today is"). Follows up directly on 2026-12-15's own closing note: "this redirects the next
structural proposal toward the revision prompt/constraint shape, not tier-selection logic."

## 1. Observation (grounded, read-only, no model calls)

`_INITIAL_PROMPT` (`scaffold_loop.py:278-302`) asks the model for a `self_check` field: "one
sentence naming any actuated joint, site, or sensor in the entity table above that this
scaffold's reward_terms and terminations do NOT reference, and why." `_REVISION_PROMPT`
(`scaffold_loop.py:304-339`) also has a field called `self_check`, but it asks a *different*
question — "confirming every symbol referenced below appears in the entity table above," i.e.
resolution, not coverage. So the coverage self-report is asked exactly once, at revision 0, and
never again as the scaffold changes across revisions.

Neither self-report is ever read back by the loop. `_parse_scaffold_json` (`smoke.py:70`) returns
the whole reply dict, but `_build_candidate` (`scaffold_loop.py:431-460`) only consumes
`reward_terms`/`terminations`/`curriculum`/`randomization` from it, and `TrainingScaffold`
(`scaffold.py:63-125`) has no `self_check` field at all — confirmed by reading the dataclass
definition directly. The model's coverage claim is parsed, then dropped on the floor. It is never
checked against the actual entity table, never stored in any committed scaffold JSON, and never
fed back into a later revision. G1 does not catch this either: G1 (`g1.py`, eval-contract.md)
checks that every symbol a scaffold *does* reference resolves to a real entity — it says nothing
about entities the scaffold leaves out.

This is not hypothetical. Using the already-committed entity table and symbol-parsing code
(`entity_table.py`, `symbols.py` — read-only, no model call, the same machinery G1 itself uses) to
compute the *actual* uncovered-entity set against the most recent full step-7 run
(`.runs/loop_research/2026-12-02T14-17-59Z_step7_b77f5f/`):

| Schema | Scaffold | Uncovered joints | Uncovered sites | Uncovered actuators | Uncovered sensors |
| --- | --- | --- | --- | --- | --- |
| `dev-a` | `sc_b38afd5d0473.json` (G1 passed, `score=1.0`, `26/26` resolved — `gates.json`) | `j_finger_left`, `j_finger_right`, `j_payload_free` (3/7) | none (0/3) | none (0/6) | **`s_payload_pos`, `s_target_pos`, `s_touch_left` (3/3)** |
| `dev-b` | `sc_851a6d86dce4.json` | `j_payload_free` (1/5) | none (0/3) | none (0/4) | `s_payload_pos`, `s_target_pos` (2/3) |

(Computed by loading each schema via `entity_table.load_model_and_entities`, loading each
committed scaffold JSON, and taking `entities.names(kind) - {parse_symbol(s).entity for every
symbol s in that scaffold's reward_terms + terminations}` for `kind` in `{joint, site, actuator,
sensor}` — the exact set `_check_name_anchoring` already derives a single leaf from, just not
subtracted from the full entity table anywhere today.)

Every sensor the robot schema defines is unreferenced on `dev-a`'s scaffold despite G1 passing at
a perfect score, and two of three are unreferenced on `dev-b`'s. `s_touch_left` and
`s_payload_pos` read directly as grip/contact signals for a payload lift-and-place task — the
kind of entity the task description itself would point a human engineer toward. The loop has never
been told this gap exists in a way it can act on, because the one self-report that asks about it
is asked once, unchecked, and discarded.

## 2. The change

Compute the uncovered-entity set **mechanically** — reusing `entity_table.py`'s `EntityTable` and
`symbols.py`'s `parse_symbol`, the same functions `_check_name_anchoring` already calls, not a new
heuristic — and show it to the model every revision as ground truth, replacing reliance on an
unverified self-report:

```python
def _uncovered_entities(
    candidate: TrainingScaffold, entities: EntityTable
) -> dict[str, list[str]]:
    referenced: dict[str, set[str]] = {"joint": set(), "site": set(), "actuator": set(), "sensor": set()}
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
```

Add one new, **opt-in** field to `ScaffoldLoopConfig`:

```python
show_uncovered_entities: bool = False   # False preserves exact current behavior
```

In `run_scaffold_loop`, where the `_REVISION_PROMPT` is formatted (`scaffold_loop.py:638-650`),
compute `_uncovered_entities(current, entities)` and, only when `config.show_uncovered_entities`
is `True`, add one more evidence line to the prompt alongside `termination_histogram`/
`contact_events`/`joint_saturation`:

```
- uncovered_entities (ground truth, computed from the schema — not a self-report; empty means
  full coverage): {uncovered_entities}
```

With the field left at its default (`False`), the prompt string is byte-for-byte unchanged from
today and every existing call site — including every committed G1-G4 gate run and every recheck
script — behaves identically, since the new line is never added. This is the same
preserve-default-behavior shape every prior opt-in flag in this file uses
(`success_stop_threshold`, `stagnation_escalation`).

This is zero-cost to enable: unlike `stagnation_escalation` (2026-12-14, `refutes_if`), this adds
no model call. It fattens the single existing revision call's prompt with already-computed data —
exactly the kind of change C6/loop-contract.md's "evidence-dense requests" asks for, not a
violation of it. It does not touch `_INITIAL_PROMPT`'s existing self-report (left as-is, still
asked once at revision 0 — this increment adds a second, independent, truthful channel at every
later revision rather than replacing or redesigning the first one, keeping scope to one isolated
addition).

## 3. What this is NOT

- Not a hand-written reward function. The computed field only lists entity *names*; it assigns no
  weight, no expression, no behavior — the model still decides what, if anything, to do about an
  uncovered sensor.
- Not a new gate. G1-G4, `structural_diff.py`, and τ are untouched. If a future recheck wants a
  formal "coverage gate," that is a separate proposal requiring its own contract version bump —
  explicitly out of scope here.
- Not a claim that referencing more entities is automatically better for the task. A scaffold that
  ignores `s_touch_left` might be a deliberate, correct design choice for some tasks. This change
  only makes the gap visible and truthful; it does not instruct the model to close it.
- Not a redesign of the existing `self_check` self-report in either prompt. Both are left exactly
  as they are; this adds a second, verified channel alongside the unverified one.

## 4. Confirms / refutes (pre-registered, for whoever executes this)

A recheck must use a schema/config pair where `_REVISION_PROMPT` actually fires at least once —
unlike 2026-12-10's mechanism, this one does *not* require `max_revisions > 1`: `_REVISION_PROMPT`
is already exercised at `max_revisions=1` (the existing G3 config), since the loop runs revision 0
(initial) then revision 1 (one revision step) before breaking. Run two matched arms, same seed,
same schema, same `max_revisions=1`: `show_uncovered_entities=False` (today's exact behavior) vs.
`True`.

**Confirms if:** on a schema/arm where revision 0's scaffold left at least one actuated
joint/site/actuator/sensor uncovered (true of both `dev-a` and `dev-b` today, per §1's table), the
`show_uncovered_entities=True` arm's revision-1 scaffold has a strictly smaller total uncovered
count than revision 0's, **and** G1 does not regress on the revised scaffold, **and** the matched
`False` arm's revision-1 uncovered count is not also strictly smaller by the same amount (i.e. the
effect is attributable to the new evidence, not to revision happening at all).

**Refutes if:** the uncovered count does not shrink with the new evidence present, or shrinks by
the same amount in both arms (meaning ordinary revision already closes the gap without needing
this field — self-report or not), or G1 regresses on the revised scaffold in the `True` arm. Any
of these is a valid, publishable negative result and does not by itself mean the computed field is
wrong — only that this particular revision step didn't need it to do what it already does.

## 5. Honest caveat

`run_batch`'s rollout policy is uniform random actuator noise (spec.md §2 puts policy quality out
of scope), so the *rollout evidence* (`termination_histogram`/`contact_events`/`joint_saturation`)
driving the revision is not informative about whether an uncovered sensor actually matters for
task success — 2026-12-10's own recheck already found this policy never produces a nonzero
`success_rate` on `dev-a` within its step budget. This increment's evidence is schema-derived, not
rollout-derived, so it is not subject to that specific failure mode, but a revision that newly
references `s_touch_left` still can't be validated as *helpful* within this spec's scope (training
a good policy is explicitly out of scope, spec.md §2) — only that the model engaged with ground
truth it was given, which is what G2/G3's whole premise already rests on.

A second caveat: `dev-a`'s `j_payload_free` and `dev-b`'s `j_payload_free` are *free joints* on the
payload body, not actuated joints the robot drives — they appear in `EntityTable.joints` (which
has no actuated/unactuated distinction, confirmed by reading `entity_table.py`) but are not the
kind of gap `_INITIAL_PROMPT`'s own self-report wording ("any **actuated** joint") was asking
about. This increment's `_uncovered_entities` does not make that distinction either (computing it
would need actuator-to-joint transmission data this module doesn't currently parse) — so
`uncovered_entities["joint"]` will include unactuated joints like `j_payload_free` as a known,
named imprecision, not silently. A future increment could narrow this by cross-referencing
`model.actuator_trnid`; out of scope for this one isolated change.

## 6. Rubric (`contracts/eval-contract.md`, "Rubric — proposed loop changes")

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | §4 names the exact observation (uncovered-count delta between matched arms, plus a G1 non-regression check) that would confirm or refute it. |
| Grounding | 5 | Cites exact code locations (`scaffold_loop.py:278-339`, `smoke.py:70`, `scaffold.py:63-125`) showing the existing self-report is discarded, and a concrete, freshly-computed table (§1) of real uncovered entities on both dev schemas' most recent committed scaffolds — not estimated, computed today from `entity_table.py`/`symbols.py` against already-committed files. |
| Scope | 5 | One new pure function, one new opt-in config field, one new conditional prompt line; inert at the default; no other file touched. |
| Cost awareness | 5 | Adds zero model calls (fattens an existing call's prompt, per C6) and is free to leave off; every existing script's behavior is unchanged at the default. |
| Cheat resistance | 5 | Replaces an unverified self-report with a mechanically computed ground truth the model cannot misreport — strictly harder to fake coverage than before, where a false "every entity is referenced" claim had zero consequence. |

All ≥ 3 — queued, not discarded.

## 7. Execution (2026-12-17) — outcome `confirms_if`

Implemented exactly as scoped in §2: `_uncovered_entities` added to `scaffold_loop.py` (pure
function, reuses `entity_table.py`/`symbols.py`, no new heuristic), `ScaffoldLoopConfig.
show_uncovered_entities: bool = False` added, `_REVISION_PROMPT` gained one conditional evidence
line. Verified byte-for-byte: with the flag at its default, the formatted revision prompt is
identical, character for character, to the pre-increment template (computed by formatting both
template strings with the same kwargs and diffing the output — not eyeballed). 5 new tests in
`tests/test_loop_research_step7.py` (pure-function coverage math, prompt-identity at the default,
the new line appearing only in the revision prompt and only when the flag is on, zero added model
calls either way); full suite 133/133 passing (up from 128 before this change).

Executed per §4's pre-registered method via
[`increment_2026_12_16_recheck.py`](../../../packages/research/loop_research/increment_2026_12_16_recheck.py):
two matched live arms against `dev-a`, `step7_run.py`'s own `_CONFIG_G3` shared config
(`max_revisions=1, episodes_per_batch=4, step_budget=60, seed=7`), differing only in
`show_uncovered_entities`. Committed result:
[`.runs/loop_research/2026-12-17T14-29-29Z_increment-2026-12-16-recheck_f31ce5/run.json`](../../../.runs/loop_research/2026-12-17T14-29-29Z_increment-2026-12-16-recheck_f31ce5/run.json).

| Arm | Revision-0 uncovered | Revision-1 uncovered | Delta |
| --- | --- | --- | --- |
| `show_uncovered_entities=True` | 1 (`sensor.s_target_pos`) | 0 | −1 |
| `show_uncovered_entities=False` (matched) | 7 (4 joints, 1 actuator, 2 sensors) | 7 (identical set) | 0 |

G1 on the `True` arm's final scaffold: passed, `score=1.0`, `26/26` resolved
(`gates.json` in the run directory).

**Outcome: `confirms_if`.** The `True` arm's uncovered count shrank strictly (the pre-registered
bar); the matched `False` arm's did not shrink at all under an otherwise-identical revision step —
so the effect is attributable to the new evidence line, not to revision happening at all, which is
exactly what `confirms_if` requires to rule out.

**Honest caveat, read before over-interpreting this:** the two arms' revision-0 scaffolds started
from different uncovered counts (1 vs. 7). `show_uncovered_entities` only touches
`_REVISION_PROMPT`, never `_INITIAL_PROMPT`, so this difference is ordinary live-provider
stochasticity across two independent initial calls, not a bug in the harness and not something the
pre-registered criterion depends on — it compares each arm's own revision-0-to-revision-1 delta,
never the two arms' absolute starting counts against each other. Still: **one firing, one seed, one
schema.** This is not a claim that the mechanism reliably closes gaps of any size, that it
generalizes to `dev-b`, or that a `True`-arm run starting from a 7-entity gap (like this run's
`False` arm) would close it in one revision. A future recheck matching the starting uncovered count
between arms (e.g. by fixing the initial scaffold rather than generating it live) would be a
stronger version of this test; out of scope for today's execution, which followed the
pre-registered method as written.
