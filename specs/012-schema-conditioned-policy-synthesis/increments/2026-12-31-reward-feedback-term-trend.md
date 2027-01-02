# Increment 2026-12-31 — show which reward term moved, not just the aggregate

**Status:** proposed and implemented 2026-12-31 (§2 implemented in `scaffold_loop.py`, 83/83
`test_loop_research_step7.py` tests pass; §4 live recheck run — outcome `refutes_if`, see §7).

## 1. Observation (grounded, read-only before any edit)

2026-12-28's own increment (§5, "honest caveat") named this exact gap on itself, before any
result of its own was in:

> `mean_reward` is a weighted sum across every reward term (2026-12-26's own design); a
> "recovery" here says nothing about whether the specific term that regressed is the one that
> improved, only that the total did. A sharper version of this check would look at which *term*
> regressed and whether that same term specifically improved next revision — not attempted here,
> and named as the natural next residual if this increment's result invites one.

2026-12-28's own live recheck then came back `inconclusive` for an unrelated, structural reason
(§7 of that increment: with `max_revisions=3`, the run's only reward regression in either arm
landed at the final batch index, which can never be *eligible* under that check's own definition
— there is no `batches[i+1]` to observe a recovery against). That is a property of the *aggregate*
check having exactly one observable event per run; it does not by itself tell us whether the
per-term idea named above is worth building. This increment builds it anyway, on its own merits,
and — as a side effect, not the point of the change — it also happens to produce many more
observable events from the same run budget, because there are several terms where the aggregate
check only had one sum.

Grep-verified before any edit (`grep -n "mean_reward_breakdown" packages/research/loop_research/scaffold_loop.py`):
`mean_reward_breakdown` (added 2026-12-26) is read by `reward_feedback_flag_smallest_term`
(2026-12-27, a static "smallest contributor this batch" rank) and nowhere else — no existing code
compares the breakdown dict *across* batches, only within one.

## 2. The change

One file, one further independent sibling flag under `show_reward_feedback` (same nesting pattern
as `reward_feedback_flag_smallest_term` and `reward_feedback_show_trend`; orthogonal to both —
composes with either or both in any combination, reads none of their state).

**`scaffold_loop.py`** — new `ScaffoldLoopConfig.reward_feedback_show_term_trend: bool = False`,
requiring `show_reward_feedback=True` (eager validation, raising before any model call, same
fail-fast pattern as every flag before it). When both are `True`, a previous batch exists
(`len(batches) >= 2`), and the current and previous `mean_reward_breakdown` dicts share at least
one key, `reward_feedback_line` gains one further clause:

```
Per-term change vs the previous revision's batch: '<most_regressed_term>' moved most in the
negative direction (<signed delta>); '<most_improved_term>' moved most in the positive direction
(<signed delta>).
```

`<most_regressed_term>`/`<most_improved_term>` are `min`/`max` over `{k: curr[k] - prev[k] for k
in shared_keys}`, ties broken alphabetically for determinism — the same "relative rank over the
batch's own numbers, no hand-picked threshold" shape `reward_feedback_flag_smallest_term` already
uses. Zero new `RolloutBatch` field (reuses `mean_reward_breakdown`, already bound on both
`batches[-1]` and `batches[-2]` whenever the parent flag is on), zero new state, zero new model
call. Renders nothing on the first batch, when there are no shared terms to compare, or when
`show_reward_feedback` is `False`. `False` (the default) leaves `_REVISION_PROMPT`'s formatted
text byte-for-byte identical to every existing call site.

## 3. What this is NOT

- **Not** a hand-written reward function (C1): nothing here authors, edits, or removes a reward
  term, or decides what a term's weight *should* be. It only tells the model, in more specific
  terms than 2026-12-28's aggregate, which of its own already-compiled terms moved and in which
  direction since the last revision.
- **Not** a change to `D`, τ, G1–G4, `structural_diff.py`, the stagnation chain, or any existing
  reward-feedback clause's own rendered text when this flag is off.
- **Not** a claim that per-term specificity improves task performance by itself. The hypothesis is
  the natural term-level refinement of every prior increment in this chain: a model shown exactly
  which term regressed is more able to act on that signal — because it knows where to look — than
  a model shown only that the total went down. §4 checks this mechanically, at the same per-term
  granularity the model is actually shown, not by reusing the aggregate check's definition.
- **Not** a bigger `max_revisions`. The 2026-12-28 residual named a measurement artifact in the
  *recheck script's* budget; this increment does not touch that budget (same
  `max_revisions=3`/`episodes_per_batch=4`/`step_budget=60`/`seed=23` shape every prior recheck in
  this project has used, for direct comparability) and does not claim to fix 2026-12-28's own
  check. It fixes event-starvation a different way: observing regressions per-term instead of only
  on one aggregate sum gives the same 3-batch run several independent chances for an eligible
  event (one per shared term at the one interior transition, `batch[1]` vs `batch[0]`), rather than
  exactly one. That is a consequence of the per-term idea being correct to pursue on its own
  merits (§1), not a hyperparameter change proposed to manufacture a result.

## 4. Confirms / refutes (pre-registered)

A matched pair of live runs on `dev-a`, `show_reward_feedback=True` on both arms (required),
differing only in `reward_feedback_show_term_trend` (`True` vs `False`), every other flag at
default, same `max_revisions=3`/`episodes_per_batch=4`/`step_budget=60`/`seed=23` shape as every
prior recheck.

For **each** arm independently and for **each** term `k` present in both `batches[i].breakdown`
and `batches[i-1].breakdown` (`1 <= i < len(batches)`), define a **term-regression event** at
`(i, k)` as `batches[i].breakdown[k] < batches[i-1].breakdown[k]`. Computed identically and
post-hoc for both arms (the `False` arm's model never sees this signal, but the script still
computes the same bookkeeping on that arm's own batches to have a comparable event set). A
term-regression event at `(i, k)` is **eligible** if `batches[i+1]` exists and also carries `k`.
An eligible event **recovers** if `batches[i+1].breakdown[k] > batches[i].breakdown[k]`.

**confirms_if:** the `True` arm recovers from its own eligible term-regression events, pooled
across all terms, in a strictly greater fraction than the matched `False` arm recovers from its
own.

**refutes_if:** the `True` arm's pooled recovery fraction is no greater than the matched arm's.

**inconclusive if:** neither arm produces a single eligible term-regression event.

## 5. Honest caveat

Pooling across terms means one arm could "recover" more often than the other simply because its
scaffold happened to carry more terms, or terms whose values move more often, independent of
whether the model used the signal at all — the same shape of caveat every increment in this chain
has carried about recovery-by-coincidence, now one level more granular. A term "recovering" also
says nothing about *why* — the model could edit an unrelated term that happens to push the total
(or that one term) back up. `max_revisions=3` still caps how many interior transitions exist
(exactly one, `batch[1]` vs `batch[0]`, since `batch[2]` is always the terminal, ineligible index)
— §1 claims only that per-term decomposition gives *more* independent chances at that one
transition than the aggregate check had, not that it removes the ceiling entirely. Not rerun at a
different seed or budget looking for a cleaner result if this one is inconclusive or negative,
per this project's own anti-cheat ethic (routines/registry.md, 2026-12-25 entry).

## 6. Rubric (`contracts/eval-contract.md`, "Rubric — proposed loop changes")

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | §4's check is structural (`RolloutBatch.mean_reward_breakdown` comparisons on the actual batches a run produced, pooled per-term) with a pre-registered confirms/refutes/inconclusive split before any run. |
| Grounding | 5 | Directly answers 2026-12-28's own named residual (§5 of that increment); grep-verified before any edit that no existing code compares `mean_reward_breakdown` across batches. |
| Scope | 5 | One file, one flag, one further clause appended to an already-existing line; no new `RolloutBatch` field, no new state, no new model call, no change to any other flag's rendered text. |
| Cost awareness | 5 | Zero new model calls under any configuration; same recheck budget as every prior comparison in this project, not inflated to chase an eligible event. |
| Cheat resistance | 4 | Strictly additive evidence; does not let a scaffold pass any gate it would otherwise fail and does not touch `D`, τ, or any gate. Scored below 5 for the same structural reason as every flag in this chain: nothing stops a "recovery" by coincidence or by editing an unrelated term. |

All five dimensions ≥ 3 — queued and implemented, not discarded.

## 7. Live recheck result (2026-12-31, added after §1–6 above were proposed the same day)

A matched pair of live runs on `dev-a` per §4's method (`reward_feedback_show_term_trend=True` vs.
`False`, `show_reward_feedback=True` on both, every other flag at default, `max_revisions=3`,
`episodes_per_batch=4`, `step_budget=60`, `seed=23`), launched via
`increment_2026_12_31_recheck.py`, real calls against the local `claude-code`/haiku+sonnet
substitute provider. Both arms completed all 3 revisions (4 cheap-tier calls each, 0 frontier
escalations in either arm).

**§1's side-effect claim held**: per-term decomposition did produce far more observable events
than 2026-12-28's aggregate check. The named arm produced 3 eligible term-regression events (at
batch index 1 — `effort__m_shoulder`, `smoothness__j_finger_left`, `stability__j_base_yaw`), where
2026-12-28's aggregate check produced zero eligible events in either arm, for exactly the reason
§1 anticipated: several independent terms can regress at the one interior transition even though
the aggregate sum does not, or regresses only at the terminal, ineligible index.

**Result, read directly from the committed run log: `outcome: refutes_if`.** Named arm's pooled
recovery rate: 2/3 eligible events recovered (0.667) — `smoothness__j_finger_left` and
`stability__j_base_yaw` recovered, `effort__m_shoulder` did not (kept regressing,
-0.000479 → -0.000496). Matched arm's pooled recovery rate: 1/1 eligible event recovered (1.000)
— `alignment__grip_center` recovered even though that arm's model never saw which term regressed.
The matched arm's single eligible event recovering at a higher rate than the named arm's three is
sufficient, per §4's pre-registered criterion, to refute rather than confirm: showing which
specific term regressed did not cause more frequent recovery than ordinary revision produced
anyway. Evidence:
[`run.json`](../../../../.runs/loop_research/2026-12-31T14-30-22Z_increment-2026-12-31-recheck_9acb66/run.json).
G1 on the named arm's final scaffold: passed, score 1.0 (no regression).

**Honest observation beyond the pre-registered check:** the matched arm's N=1 and the named arm's
N=3 are both small; a single non-recovery in either arm would have flipped the comparison (if the
matched arm's one event had not recovered, outcome would have been `confirms_if`). This is not
grounds to discard the result or look for a cleaner seed — per this project's own anti-cheat
ethic (routines/registry.md, 2026-12-25 entry) — only grounds to report the result as narrow
rather than decisive. A real, honestly-reported negative result — a valid, publishable outcome per
spec.md §7.
