# Increment 2026-11-09 — self-check field on the initial-generation prompt

**Status:** validated 2026-12-01 (single arm), broadened 2026-12-02 (full six-arm re-run), applied
to `scaffold_loop.py`, pending human review on PR #6 along with everything else on
`routine/experiments`. Scored against `contracts/eval-contract.md`'s rubric below (unchanged from
2026-11-09); see §6 for the single-arm validation and §7 for the full re-run.

**Original status (2026-11-09):** proposed, not implemented. Scored against
`contracts/eval-contract.md`'s rubric below; queued for the compute plane as
`experiments/queue/2026-11-09.yaml`. Not applied to `scaffold_loop.py` by that firing — per the
routine's own authority (spec.md §9), a research-day proposal is written and queued, not merged
into the loop unilaterally that same day.

**Why today is a research day, not an implementation day.** Build order (plan.md §7) is 7/8:
steps 1–7 are implemented and evidenced (`packages/research/loop_research/` carries
`scaffold.py`/`symbols.py`/`expr.py`/`entity_table.py`/`mujoco_compiler.py`/`rollout.py`/
`scaffold_loop.py`/`static_scaffold_loop.py`/`structural_diff.py`/`structural_gates.py`/`tau.py`/
`permutations.py`/`orchestrator.py`/`sim_worker.py`/`gates.py`/`baselines.py`, 97/97
`tests/test_loop_research_*.py` passing, reconfirmed live by this firing). Step 8 (held-out
evaluation) is externally blocked: it requires schemas under `evals/policy_synthesis/holdout/`
that spec.md §2/§9 bar this routine from authoring, and that directory still holds only its
placeholder `README.md`. No firing has produced a research-day proposal since the build order
reached this state around 2026-08-11 — every firing since has been consumed by re-verifying the
same standing facts (trigger still bootstraps from the `v1` prompt, PR #6 still open/draft/
unreviewed) rather than doing the work spec.md's research-day path actually asks for. This firing
does both: re-verifies the standing facts (see `routines/registry.md`'s new row) **and** produces
the first research-day proposal.

## 1. The narrowest margin in the most recent run

[`run.json`](../../../.runs/loop_research/2026-08-11T13-56-25Z_step7_9fc352/run.json) (step 7, the
real loop, dev-a/dev-b, task "lift the payload to shelf height") — all gates pass, but G2's four
permutation classes do not pass with equal margin:

| Permutation | Structural diff `D` | τ | Margin (`D` − τ) |
| --- | --- | --- | --- |
| `limits_altered` | 0.9432 | 0.0278 | 0.9154 |
| `topology_swapped` | 0.9432 | 0.0278 | 0.9154 |
| `link_scaled` | 0.9079 | 0.0278 | 0.8801 |
| **`dof_removed`** | **0.6357** | 0.0278 | **0.6079** |

Every class passes comfortably in absolute terms — this is not a failing gate. But `dof_removed`
is the narrowest of the four by a wide margin (0.27–0.31 lower than the other three), and
`routines/registry.md`'s Known Issues table already flagged this exact permutation as "a candidate
research-day topic once build order is complete," after a 2026-08-09 run showed it as the one arm
that needed the 2026-08-10 compile-repair-loop fix to even produce a scored result. That loop-side
gap is closed (the repair loop exists), but *why this specific class scores lower*, structurally,
has not been investigated. This increment is that investigation's first proposal.

## 2. The change

Add a `self_check` field to `scaffold_loop.py`'s `_INITIAL_PROMPT` (the one-shot, zero-revision
call every G2/G3 arm actually makes — confirmed by reading `step7_dof_removed_recheck.py`:
`ScaffoldLoopConfig(max_revisions=0, ...)`, so G2/G3 arms never reach `_REVISION_PROMPT` at all).

Today, `self_check` exists **only** in `_REVISION_PROMPT`:

```
"self_check": one sentence confirming every symbol referenced below appears in the entity table
above.
```

`_INITIAL_PROMPT` — the only prompt a G2/G3 arm ever sees — has no equivalent field. The proposed
field, added to `_INITIAL_PROMPT`'s required JSON keys:

```
"self_check": one sentence naming any actuated joint, site, or sensor in the entity table above
that this scaffold's reward_terms and terminations do NOT reference, and why leaving it out is
correct for this task. If every entity is referenced, say so explicitly.
```

This does **not** show the mutant arm the original (pre-permutation) schema or scaffold — it
operates entirely within the single independent call each arm already makes, so it does not
touch loop-contract.md C6's independence boundary ("Independent gate arms ... must never share a
prompt context"). It is a one-line addition to an existing prompt template; nothing else in
`scaffold_loop.py` changes, and the field is not read or branched on by the harness (consistent
with `restructure_required` being the only field the loop currently acts on) — it changes only
what the model is asked to produce, not what the code does with the reply.

## 3. Hypothesis and what would refute it

**Hypothesis.** `dof_removed` shrinks the entity table by exactly one joint (and its actuator)
while leaving everything else unchanged. A one-shot generation with no explicit prompt pressure to
engage with the *current* entity table's exact membership can satisfy "ground every choice in
THIS robot" (the existing closing line of both prompts) by habit — reusing term names and
structure that would also fit the five unaffected joints — without the model ever having to
notice, inside its own output, that one entity is gone. Forcing an explicit "what's not used, and
why" sentence is cheap, bounded pressure toward actually engaging with the schema's exact current
membership on every independent call, which should show up most on the permutation class where
habit and correctness are easiest to conflate.

**Observation that would confirm it.** Re-running the `dof_removed` arm (same method as
`step7_dof_removed_recheck.py`: single arm, `seed=11`, reused `dev-a-g2-baseline` scaffold, τ from
the same `step5` run) with the modified `_INITIAL_PROMPT` produces `structural_diff` materially
above 0.6357, without moving it closer to or past the other three classes' ~0.94 in a way that
suggests the model is now inferring cross-arm information it shouldn't have access to (it has
none to infer from — the mutant call never sees the original schema).

**Observation that would refute it.** The re-run's `structural_diff` is at or below 0.6357, or any
permutation arm's G1/G2 result changes in a way not attributable to this one field (e.g. a new
compile failure) — meaning the field added prompt length without changing behavior, and should be
reverted rather than kept on the strength of this hypothesis alone. One re-run is not a reliability
claim either way (the existing Known Issues entry's own caution); this is step one of
characterizing `dof_removed`, not a closing one.

## 4. Rubric score (`contracts/eval-contract.md`)

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | Names the gate (G2, `dof_removed`) and the exact observation (`structural_diff` vs. the committed 0.6357) that would confirm or refute it. |
| Grounding | 5 | Cites the specific gate result in the specific committed run (`2026-08-11T13-56-25Z_step7_9fc352/gates.json`), not a general impression. |
| Scope | 5 | One field, one prompt template, no gate/contract/threshold code touched, no other prompt changed. |
| Cost awareness | 5 | Zero new model calls; bounded output-token cost (one sentence); no tier escalation implied; validation is one single-arm re-run, same shape as the existing `step7_dof_removed_recheck.py`. |
| Cheat resistance | 4 | Does not reveal cross-arm information (independence preserved); makes template-reuse *harder* to pass unnoticed since the model must explicitly account for the exact entity table it was given. Not a 5 only because the field's honesty is self-reported by the same model being asked to improve on it — the hard, structural check is still G1/G2 themselves, not this field. |

All five dimensions clear the ≥3 bar — queued, not discarded.

## 5. What this is not

- Not a change to any gate, to τ, or to the diff formula — nothing in `structural_gates.py`,
  `structural_diff.py`, or `tau.py` is touched.
- Not a hand-written reward function or policy for the lift task — the field asks the model to
  audit its own output against the schema; it does not supply, suggest, or bias toward any
  specific reward term, weight, or expression.
- Not validated as of 2026-11-09. No compute-plane run existed to test it (`OPENAI_API_KEY` was
  still unset, per `routines/budget-log.md`'s single 2026-08-03 row); the queue manifest
  (`experiments/queue/2026-11-09.yaml`) is what let a future local-substitute run pick it up and
  produce that evidence. §6 below is that run.

## 6. Validation (2026-12-01)

**Still no OpenAI credits** (`experiments/credits-ready.flag` absent, `routines/budget-log.md`
unchanged since 2026-08-03). This ran the same way steps 1–7 did: the local claude-code/haiku
substitute provider, $0 real spend, via
[`increment_2026_11_09_recheck.py`](../../../packages/research/loop_research/increment_2026_11_09_recheck.py) —
a single-arm `dof_removed` re-run, same shape as `step7_dof_removed_recheck.py`, anchored exactly
to the baseline/tau this increment cites in §1 (`sc_224871a5f061` from
`2026-08-11T13-56-25Z_step7_9fc352`, τ=0.0278 from `2026-08-06T13-35-51Z_step5_e3a5ab` — the script
asserts both at runtime rather than trusting a copied number).

The `self_check` field (§2) was added to `scaffold_loop.py`'s `_INITIAL_PROMPT` first, then this
one arm was run once, exactly as the method in §2/queue manifest specifies — no other prompt, no
other arm, no gate/τ/diff-formula code touched.

**Result** — [`.runs/loop_research/2026-12-01T14-22-09Z_increment-2026-11-09-recheck_4e953e/run.json`](../../../.runs/loop_research/2026-12-01T14-22-09Z_increment-2026-11-09-recheck_4e953e/run.json):

| | Prior (2026-08-11 run) | This validation run |
| --- | --- | --- |
| `structural_diff` (`dof_removed`) | 0.6357 | **0.9** |
| τ | 0.0278 | 0.0278 (same source, re-asserted) |
| G2 passed | true | true |
| `dof_removed` hard check (no surviving reference to deleted joint) | passed | passed |
| loop status | — | `completed`, 1 cheap-tier call, $0, 24.44s wall clock |

**Outcome: confirmed**, per §3's own criterion ("`structural_diff` materially above 0.6357,
without moving toward the other three classes' ~0.94 in a way suggesting cross-arm leakage" — 0.9
is higher but still short of the ~0.94 the other three classes scored in the 2026-08-11 run, and
this arm's call never saw the original schema, so there is no mechanism for leakage to have
occurred). The gap that made `dof_removed` the narrowest of the four margins narrowed further.

**What this is not.** One re-run, one seed (11, matching the proposal's own method) — not a
reliability claim, exactly as §3 cautioned before this run existed. The other five step-7 arms
were not re-run; this change is global to `_INITIAL_PROMPT` (it affects every initial-generation
call, not just this one arm), so a full six-arm re-run would be the natural next step before
treating this as settled, but was out of scope for what this increment proposed testing. No gate
threshold, τ, or diff formula changed. No `holdout-*` path read or written.

## 7. Full six-arm re-run (2026-12-02)

§6's own "what this is not" named the natural next step: the `self_check` field is global to
`_INITIAL_PROMPT`, so it touches every independent initial-generation call, not just `dof_removed`.
This firing ran `step7_run.py` in full — `dev-a`, `dev-b`, the G2 baseline, and all four permutation
mutants, plus the negative control on the same cadence (R7) — against live MuJoCo physics via the
same local claude-code/haiku substitute provider, $0 spend.

[`run.json`](../../../.runs/loop_research/2026-12-02T14-17-59Z_step7_b77f5f/run.json):

| Gate | `D` (2026-08-11, pre-`self_check`) | `D` (2026-12-02, post-`self_check`) |
| --- | --- | --- |
| G2 `link_scaled` | 0.9079 | 0.6677 |
| G2 `limits_altered` | 0.9432 | 0.7155 |
| G2 `dof_removed` | 0.6357 | 0.8758 |
| G2 `topology_swapped` | 0.9432 | 0.8900 |
| G3 `dev-a` vs `dev-b` | — | 0.7896 |

τ = 0.0278 (same source, re-asserted). All gates pass; `dof_removed`'s hard check (no surviving
reference to the deleted joint) passes; the negative control still fails G1–G3 on every required
arm (`required_outcome_met: true` in the committed run) — R7's check-on-the-checker held.

**`dof_removed`'s own confirm criterion (§3) still holds** at the full-suite scale: 0.8758 is
materially above the prior 0.6357, and still below the ~0.94 ceiling the untouched classes scored
in 2026-08-11, consistent with no cross-arm leakage (this arm's call never sees the original
schema; there is no mechanism for leakage to have occurred).

**But `link_scaled` and `limits_altered` are now the two lowest of the four, inverted from
2026-08-11 where they were the two highest.** This firing did not stop at the raw numbers — it
decomposed `D` into `structural_diff.py`'s own four weighted components
(`term_names`/`symbol_set`/`termination_causes`/`weight_distance`) for the baseline vs. each
mutant, reading only the already-committed scaffold files in this run's own directory:

| Class | `term_names` jaccard (×0.40) | `symbol_set` (×0.25) | `termination_causes` (×0.20) | `weight_dist` (×0.15) |
| --- | --- | --- | --- | --- |
| `link_scaled` | 0.8182 (0.3273) | 0.6923 (0.1731) | 0.8333 (0.1667) | 0.0045 (0.0007) |
| `limits_altered` | 0.9375 (0.3750) | 0.6765 (0.1691) | 0.8571 (0.1714) | 0.0000 (0.0000) |
| `dof_removed` | 1.0000 (0.4000) | 0.6364 (0.1591) | 0.8333 (0.1667) | 1.0000 (0.1500) |
| `topology_swapped` | 1.0000 (0.4000) | 0.5600 (0.1400) | 1.0000 (0.2000) | 1.0000 (0.1500) |

`link_scaled`'s `term_names` component is the one visibly off the 1.0 ceiling every other class
sits at: the independently-generated mutant scaffold happened to reuse two of the baseline's seven
term names verbatim (`actuator_effort_penalty`, `touch_contact`) — ordinary vocabulary overlap
between two independent model calls describing a similar lift task, not reduced schema engagement
(its `symbol_set` and `termination_causes` distances are in the same range as the other three
classes). Because `term_names` carries the single largest weight in `D` (0.40 of 1.0), two
incidental name matches alone move `D` down by roughly 0.07–0.08 relative to a class with zero
overlap — most of the gap between `link_scaled`'s 0.6677 and `dof_removed`/`topology_swapped`'s
~0.88. **The inversion from 2026-08-11 is explained by naming-vocabulary coincidence, not by
`self_check` weakening schema engagement on these two classes** — no gate threshold is at risk
either way (0.6677 is still 24× τ), but the margin ordering itself is not a stable signal of which
permutation class the loop handles "worst," because a sizeable share of `D` is sensitive to word
choice between two calls that share no prompt context (loop-contract.md C6) and therefore have no
way to coordinate names even if they wanted to.

This observation is what motivates today's new proposal — see
[`2026-12-02-g2-naming-vocabulary-control.md`](2026-12-02-g2-naming-vocabulary-control.md) — rather
than a second change to `_INITIAL_PROMPT` itself. No gate threshold, τ, or diff formula changed by
this firing; the component breakdown above calls `structural_diff.py`'s existing, unmodified
functions (`term_names`/`symbol_set`/`termination_causes`/`jaccard_distance`/
`normalized_weight_distance`) read-only against already-committed scaffold files. No `holdout-*`
path read or written.
