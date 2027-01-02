# Increment 2026-12-14 — stagnation-triggered tier escalation

**Status:** executed 2026-12-15 — **refutes_if**. `ScaffoldLoopConfig.stagnation_escalation` /
`stagnation_tau` implemented exactly as §2 describes (`packages/research/loop_research/scaffold_loop.py`,
38 passing tests including 8 new ones in `tests/test_loop_research_step7.py`). The pre-registered
recheck (`packages/research/loop_research/increment_2026_12_14_recheck.py`, real
`claude-code/haiku`+`sonnet` calls, `dev-a`, `max_revisions=3`) found the mechanism fires every
time it is given the chance (`frontier_stagnation` fired at all 3 of 3 revisions) but the
frontier-forced replacement's own `D(parent, child)` stayed *below* τ=0.0278 at every firing
(`[0.0133, 0.0, 0.0]`) — while a matched run with the flag off produced *larger* diffs at the same
revision indices without forcing anything (`[0.035, 0.0821, 0.0429]`). Evidence:
[`.runs/loop_research/2026-12-15T14-37-37Z_increment-2026-12-14-recheck_ee66d1/run.json`](../../../.runs/loop_research/2026-12-15T14-37-37Z_increment-2026-12-14-recheck_ee66d1/run.json).
See §4 (updated) for the full reading.
**Targets:** loop structure — "when model tiers escalate" (routine prompt §5 / v2
§"Decide what today is").

## 1. Observation (grounded, read-only, no model calls)

`_generate_revision` (`scaffold_loop.py:377-395`) decides whether to escalate to
`config.frontier_model` with exactly one signal:

```python
content = _invoke(config.cheap_model, prompt)
parsed = _parse_scaffold_json(content)
...
if allow_escalation and bool(parsed.get("restructure_required", False)):
    content = _invoke(config.frontier_model, prompt)
    ...
```

Escalation fires only if the cheap model's own single reply says, about itself, that it needed a
bigger rethink. Nothing independent of that self-report ever checks whether the revision the cheap
model actually produced was a real structural change or a cosmetic one. This is the same shape of
gap 2026-12-10's increment found one level up (revision *continuation* was a fixed policy, not
evidence-based); this one is one level down, inside a single accepted revision.

This is not hypothetical. `calls_by_tier` across every committed `.runs/loop_research/*/run.json`
(read today) shows frontier escalation has fired in exactly **two** of the many revisions this
chain has ever run: `2026-08-11T13-56-25Z_step7_9fc352` (`{"cheap": 10, "frontier": 1,
"compile_repairs": 1}`) and `2026-12-11T14-33-18Z_increment-2026-12-10-recheck_747085`'s
`control.matched_arm` (`{"cheap": 5, "frontier": 1}`); every other run shows `{"frontier": 0}`.

More importantly, the *one* case with an actual parent→child revision pair available
(`2026-08-11T13-56-25Z_step7_9fc352` has exactly two revision pairs on record, identified by
`parent_scaffold_id`/`motivating_batch_id` on the committed scaffold JSON) lets this question be
answered directly from committed files, with no new model call. Running
`structural_diff.py`'s own `structural_diff(a, b)` — the exact function G2/G3 are graded with —
against both pairs today:

| Parent → child | Tier that produced the child | `D(parent, child)` |
| --- | --- | --- |
| `sc_c300ff23f0ca` → `sc_ace0ad0d45b5` | the one that triggered frontier escalation via self-report | **0.0225** |
| `sc_f95611529645` → `sc_19681938aa7d` | cheap only, no escalation | **0.0** |

`τ = 0.0278` (source: `.runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json`, the
constant every G2/G3 result in this chain is graded against). **Both** revisions — including the
one that escalated via self-report — produced a child scaffold whose own diff from its parent is
*below τ*, the same bar the gates themselves use to mean "not a real change." The self-report
signal did not correlate with the revision actually being structurally different from what came
before it. The one historical instance of escalation is not evidence the mechanism catches
anything; it is evidence it escalated and then still produced a near-identical scaffold.

No increment in this chain has computed `structural_diff` between a revision and its own parent
before (`grep -rli "consecutive revision\|parent_scaffold_id.*structural_diff"
specs/012-schema-conditioned-policy-synthesis/increments/` returns nothing) — every prior use of
`structural_diff.py` outside gate code compared *independent* arms (G2 original-vs-mutant,
G3 dev-a-vs-dev-b), never a scaffold against its own parent.

## 2. The change

Add one new, **opt-in** field to `ScaffoldLoopConfig`:

```python
stagnation_escalation: bool = False   # False preserves exact current behavior
```

In `run_scaffold_loop`, after `_produce_compiling_candidate` returns a `candidate` but before it
is appended to `scaffolds` (`scaffold_loop.py:631`), add a check that runs only when `current is
not None` (there is a parent to compare against) and `config.stagnation_escalation` is set:

```python
if (
    config.stagnation_escalation
    and current is not None
    and tier == "cheap"
    and structural_diff(current, candidate) < TAU
):
    candidate, compiled_factory, tier, calls, repairs = _produce_compiling_candidate(
        prompt, config, model, entities, allow_escalation=True, force_frontier=True, ...
    )
```

(`force_frontier` is a new keyword threaded into `_generate_revision` that skips the self-report
check and calls `config.frontier_model` directly — the same call `_generate_revision` already
knows how to make, just invoked unconditionally instead of behind `restructure_required`.) The
regenerated candidate replaces, not supplements, the stagnant one — this run still makes at most
one extra call for this revision, the same shape the existing self-report path already has.

`calls_by_tier` gains a third bucket, `"frontier_stagnation"`, logged separately from the existing
`"frontier"` (self-report) count, so every future `run.json` can tell the two escalation paths
apart without ambiguity. `TAU` is imported from `tau.py`'s derived constant for this experiment
(threaded through config or passed explicitly by the caller — not hand-picked here, and not a
second place `0.0278` is typed as a literal).

With `stagnation_escalation=False` (the default), every existing call site — every committed
gate run, every recheck script — behaves byte-for-byte as today, because the new branch can never
execute. This is deliberate, same as 2026-12-10's `success_stop_threshold` and 2026-12-04/06's
naming changes: no already-committed gate result changes meaning.

The decision reads `structural_diff(current, candidate)`, a function that already exists, is
already contract-grade (`contracts/eval-contract.md`), and is schema- and task-agnostic (C1) —
not task text, not a hand-written reward function, not a per-schema branch.

## 3. What this is NOT

- Not a redesign of `structural_diff.py`, G1–G4, τ, or the rubric. `TAU` is read, never adjusted.
- Not a claim that the frontier tier is better at this task — §4's `refutes_if` branch is exactly
  the finding that it isn't, and that would itself be a useful, publishable result (the chain's
  stated standard: a null result is a complete answer).
- Not a hyperparameter sweep. One new boolean, one comparison already defined by a contract
  constant, no new numeric knob introduced.
- Not a second escalation *policy* replacing the first. Self-report escalation stays exactly as
  is; this is an additional, independently-logged trigger, auditable apart from it.

## 4. Confirms / refutes (pre-registered, for whoever executes this)

A recheck must use `max_revisions > 1` for the first time with this flag set (mirroring
2026-12-10's own requirement that its mechanism needs `max_revisions` raised to be exercised at
all), `stagnation_escalation=True`, on `dev-a`, compared against a matched run with the flag at
`False`.

**Confirms if:** the stagnation check fires at least once (visible in the new
`frontier_stagnation` bucket), and the regenerated candidate's `D(parent, child)` exceeds τ more
often than the cheap-only candidate it replaced would have — i.e., forcing the frontier tier on a
stagnant revision measurably produces a less-stagnant one.

**Refutes if:** the check fires but the frontier-produced replacement is *also* below τ (same
outcome §1 found for the one historical self-report escalation) — meaning the bottleneck is the
revision prompt/constraint shape itself, not which model tier answers it, and escalating tier
alone will not fix stagnant revisions. That would be informative in the same way 2026-12-10's
`refutes_if` was: it would redirect future structural proposals toward the prompt's feedback loop
rather than the tier-selection logic.

### 4a. Executed outcome — 2026-12-15, **refutes_if**

Run:
[`.runs/loop_research/2026-12-15T14-37-37Z_increment-2026-12-14-recheck_ee66d1/run.json`](../../../.runs/loop_research/2026-12-15T14-37-37Z_increment-2026-12-14-recheck_ee66d1/run.json)
(`packages/research/loop_research/increment_2026_12_14_recheck.py`, real `claude-code/haiku` +
`claude-code/sonnet` calls via the local-substitute provider, `dev-a`, `max_revisions=3`,
`episodes_per_batch=4`, `step_budget=60`, `seed=19`, τ=0.0278 read from the committed calibration
run `.runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json`, never a second hand-typed
literal).

| | revision 1 | revision 2 | revision 3 |
| --- | --- | --- | --- |
| escalation arm `D(parent, child)` (frontier-forced) | 0.0133 | 0.0 | 0.0 |
| matched arm `D(parent, child)` (cheap only, flag off) | 0.035 | 0.0821 | 0.0429 |
| τ | 0.0278 | 0.0278 | 0.0278 |

`frontier_stagnation` fired at **every** revision in the escalation arm
(`stagnation_fired_at_revisions=[1, 2, 3]`) — every cheap-tier candidate it produced was stagnant
by this measure. But forcing the frontier tier did not fix that: all three frontier-produced
replacements stayed below τ, two of them (`0.0`) structurally *identical* to their parent. The
matched arm, which never forced anything, produced larger diffs at every one of the same three
revision indices, all three above τ.

This is a clean, decisive instance of the pre-registered `refutes_if` branch — stronger than the
minimum bar, since the escalating arm did not just fail to beat τ, it underperformed the
non-escalating arm at the identical revision indices. `G1` on the escalation arm's final scaffold
still passed (`score=1.0`), so the frontier-produced scaffolds are not broken, just not more
structurally different from their parents than the cheap tier's own output already was.

**Reading, per §1/§6's own honest-caveat framing:** this is one seed, one schema, one task, three
revisions — not a claim that frontier-tier escalation never helps, and not a claim the opposite
direction ("cheap-only is better") generalizes. It is a second data point, independent of the
first (the one historical self-report escalation in §1), landing on the same side: in every
instance measured so far in this chain, forcing or allowing frontier-tier regeneration has not
produced a structurally larger revision than the cheap tier's own unforced output. Per §4's
pre-registration, that redirects the next structural proposal toward the revision
prompt/constraint shape (what evidence the model sees, how the prompt asks it to use it) rather
than toward tier-selection logic — `stagnation_escalation` itself is not reverted (it is `False`
by default, inert unless a future run opts in and sets `stagnation_tau`) but is not recommended
as a standing default without a different revision prompt to pair it with.

## 5. Honest caveat

§1's grounding computes `D` between a cheap→cheap pair and the one cheap→(self-report-escalated
frontier) pair that exists on record — two data points from one run, one seed. That is enough to
motivate building an independent, evidence-based check (the self-report signal has never once
been validated against an actual structural outcome), but it is not enough to predict what this
change's own `confirms_if`/`refutes_if` recheck will find. Whoever executes this should not treat
§1's numbers as a preview of the recheck's result — they motivate the mechanism, not its outcome.

## 6. Rubric (`contracts/eval-contract.md`, "Rubric — proposed loop changes")

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | §4 names the exact observation (new `frontier_stagnation` call bucket, `D(parent, child)` vs. τ for the replacement candidate) that would confirm or refute it. |
| Grounding | 5 | Cites the exact code path (`scaffold_loop.py:377-395`), every committed run's `calls_by_tier` (frontier fired twice, ever), and a structural-diff computation run today against the one historical revision pair that exists — showing even the self-report escalation's own output landed below τ. |
| Scope | 5 | One new optional config field, one new comparison using an already-existing function and an already-derived constant, one new `calls_by_tier` bucket; inert under every config used today. |
| Cost awareness | 5 | Adds at most one extra call per revision, only when the flag is set and the check fires — same cost shape the existing self-report path already has; zero cost/risk at the default. |
| Cheat resistance | 5 | Reuses the gate-grade `structural_diff`/τ machinery as the stagnation detector instead of a new hand-picked threshold; makes it *harder*, not easier, for a revision to look substantive by self-report alone while changing nothing structural — closes exactly the kind of self-report gaming the project's own negative control is designed to catch one level up. |

All ≥ 3 — queued, not discarded.
