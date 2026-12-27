# Increment 2026-12-27 — name the least-contributing reward term, not just its number

**Status:** proposed and implemented 2026-12-27 (§2 implemented in `scaffold_loop.py`, §4 live
recheck run — outcome see §7).

## 1. Observation (grounded, read-only before any edit)

A different, narrower gap from the 2026-12-14 → 2026-12-24 stagnation/uncovered-entity chain —
this extends 2026-12-26's `show_reward_feedback` mechanism directly, which named its own residual
on itself before any result was in (§5): *"this increment makes it structurally possible for a
future mechanism to feed `mean_reward_breakdown` back as a nudge (e.g. 'term X contributes close
to zero every step, consider removing or reweighting it') — that would be a reasonable next
increment, but is not attempted here... it only surfaces the number; it does not yet tell the model
what to do with it."*

Read `scaffold_loop.py` fresh today: `reward_feedback_line` (lines ~800-810 before this increment)
renders `mean_total` and the full `by_term` breakdown as one JSON blob, but names no term as more
or less significant than any other — the model sees eight decimal-precision numbers and has to do
its own arithmetic to notice that one of them is comparatively inert. Grep-verified
(`grep -n "mean_reward_breakdown" packages/research/loop_research/*.py`) that no code anywhere
computes a rank or extremum over `mean_reward_breakdown`'s own values before this increment — the
dict is rendered as-is and nothing else.

## 2. The change

One file, one independent flag, strictly additive — same C6 pattern as every flag before it.

**`scaffold_loop.py`** — new `ScaffoldLoopConfig.reward_feedback_flag_smallest_term: bool = False`,
requiring `show_reward_feedback=True` (eager validation, same fail-fast pattern as every other
flag-requires-its-parent check in this file: raises before any model call if this is `True` while
`show_reward_feedback` is `False`). When both are `True` and `batch.mean_reward_breakdown` is
non-empty, `reward_feedback_line` gains one further sentence:

```
Of these, '<name>' contributed the least in magnitude this batch (<value>) -- consider
reweighting or removing it rather than leaving it unchanged by default.
```

`<name>`/`<value>` come from `min(breakdown.items(), key=lambda kv: (abs(kv[1]), kv[0]))` — a
**relative rank over the batch's own numbers**, ties broken alphabetically for determinism. This is
deliberately not a hand-picked magnitude threshold (no new constant is introduced, nothing here
resembles a second `tau`): it only ever names whichever term the scaffold's own evidence already
ranks lowest this batch, so it cannot be "miscalibrated" the way an absolute cutoff could be.
Renders nothing when `mean_reward_breakdown` is empty. `False` (the default) leaves
`_REVISION_PROMPT` byte-for-byte identical to every existing call site; zero new model calls either
way.

## 3. What this is NOT

- **Not** a hand-written reward function (C1): nothing here authors, edits, or removes a reward
  term for any task. It only names which of the scaffold's *own, already-emitted* terms the
  scaffold's *own, already-computed* evidence ranks lowest. The model decides what to do with that,
  if anything.
- **Not** a change to `D`, τ, G1–G4, `structural_diff.py`, or any stagnation/uncovered-entity
  mechanism. Independently composable with every flag in this chain; reuses no state from any of
  them (only `batch.mean_reward_breakdown`, already bound when `show_reward_feedback` is on).
- **Not** a claim that removing or reweighting the named term improves anything on the task. The
  honest hypothesis is narrower: given a specific name and value instead of an undifferentiated
  JSON blob, a model revising the scaffold is more likely to act on that specific term than it
  would by chance alone. §4 checks exactly this, mechanically, against the scaffold's own
  structured output rather than free text.
- **Not** a fifth core record type (data-model.md invariant 6): no new field on any of the four
  records. `RolloutBatch.mean_reward_breakdown` (2026-12-26) is read, never written.

## 4. Confirms / refutes (pre-registered)

Unlike 2026-12-26's own recheck (free-text diagnosis matching, named in that increment's §5 as a
weaker check than this project's mechanical set/threshold checks), this mechanism's effect can be
read directly off the **structured** `TrainingScaffold.reward_terms` the loop actually produces,
not off prose — closer to the stagnation chain's own style of check.

A matched pair of live runs on `dev-a`, `show_reward_feedback=True` on both arms (required),
differing only in `reward_feedback_flag_smallest_term` (True vs False), every other flag at
default, same `max_revisions=3`/`episodes_per_batch=4`/`step_budget=60`/`seed=23` shape every prior
recheck in this project has used.

For **each** arm independently, at every revision `r` (`1 <= r <= max_revisions`) where
`batches[r-1].mean_reward_breakdown` is non-empty: compute that batch's own smallest-magnitude term
(same `min(..., key=lambda kv: (abs(kv[1]), kv[0]))` the mechanism itself uses — computed for the
`False` arm too, even though it is never shown to that arm's model, purely so both arms have a
comparable "candidate term" per revision). Check whether `scaffolds[r]` (the very next candidate)
**reconsiders** that term relative to `scaffolds[r-1]`: either the term is no longer present by
name, or it is present with `abs(weight)` strictly smaller than before.

**confirms_if:** the `True` arm reconsiders its own *named* smallest term in a strictly greater
fraction of eligible revisions than the matched `False` arm reconsiders its own *unnamed* smallest
term (same definition of "eligible" and "reconsiders" applied identically to both arms) —
i.e. naming the term causes it to be acted on more often than chance/generic revision alone would.

**refutes_if:** the `True` arm reconsiders its named term in a fraction of eligible revisions no
greater than the matched arm's unnamed one — naming it produced no detectable difference.

**inconclusive if:** neither arm produces a single eligible revision (e.g. both abort before any
revision, or every batch's breakdown is empty) — mirrors every prior recheck's own unmet-precondition
branch.

## 5. Honest caveat

The "reconsiders" check (term removed, or its weight's magnitude strictly shrunk) is a coarse
proxy for "the model used the nudge": a model could also *increase* a term's weight in direct
response to being told it contributes little (overcorrecting the other way, which this check would
miss as a non-reconsideration), or reconsider a *different* term for reasons unrelated to the
nudge entirely, which this check cannot distinguish from a true positive. This is named here rather
than overstated — the check is directional evidence about whether naming a specific term changes
editing behavior around that term, not proof of why.

Separately: this mechanism still only ever points at the single most-inert term per revision. If a
scaffold has two near-equally-small terms, only the alphabetically-first of a tie is named; the
other gets no nudge that revision, same honest limitation 2026-12-24's own uncovered-entity nudge
had for anything outside its own named set.

## 6. Rubric (`contracts/eval-contract.md`, "Rubric — proposed loop changes")

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | §4's check is structural (reward-term presence/weight on the actual `TrainingScaffold`, not free text) — a strict improvement in mechanical falsifiability over 2026-12-26's own diagnosis-text check, which that increment's own §5 flagged as weaker. |
| Grounding | 5 | Grep-verified before any edit that no code computed a rank or extremum over `mean_reward_breakdown` before this increment, and directly cites 2026-12-26's own §5 as the motivating, pre-registered residual — not a fresh hypothesis. |
| Scope | 5 | One file, one flag, one new sentence appended to an already-existing line; no new `RolloutBatch` field, no new state, no new model call. |
| Cost awareness | 5 | Zero new model calls under any configuration; the computation is a single `min()` over a dict already in scope. |
| Cheat resistance | 4 | Strictly additive evidence; does not itself let a scaffold pass any gate it would otherwise fail, and does not touch `D`, τ, or any gate. Scored below 5 for the same reason every flag in this chain has been: nothing stops a model from reconsidering the named term in a way that does not actually improve the scaffold (e.g. reweighting it to an equally arbitrary value), or from ignoring the nudge and editing something else entirely while technically "passing" §4's check by coincidence on a later revision. |

All five dimensions ≥ 3 — queued and implemented, not discarded.

## 7. Live recheck result (2026-12-27, added after §1-6 above were proposed the same day)

A matched pair of live runs on `dev-a` per §4's method (`reward_feedback_flag_smallest_term=True`
vs. `False`, `show_reward_feedback=True` on both, every other flag at default, `max_revisions=3`,
`episodes_per_batch=4`, `step_budget=60`, `seed=23`), launched via
`increment_2026_12_27_recheck.py`, real calls against the local `claude-code`/haiku+sonnet
substitute provider. Both arms completed all 3 revisions (named arm: 4 cheap-tier calls, 1
frontier self-report escalation; matched arm: 4 cheap-tier calls, 0 frontier — ordinary run-to-run
variation in the self-report path, not something this flag controls).

**Result, read directly from the committed run log: `outcome: refutes_if`.** The named arm
reconsidered its own named smallest term at revisions 1-3
([`bonus__shelf_target`, `bonus__shelf_target`, `contact__s_touch_left`]), reconsidering in 1 of 3
eligible revisions (rate 0.333). The matched arm, independently, reconsidered its own unnamed
smallest term at revisions 1-3
([`contact__s_touch_left`, `effort__m_finger_right`, `effort__m_finger_right`]), also in 1 of 3
eligible revisions (rate 0.333). The rates are tied, not `named > matched`, so §4's `confirms_if`
condition is not met; per §4 this is `refutes_if`, not `inconclusive` (both arms had eligible
revisions). Evidence:
[`run.json`](../../../../.runs/loop_research/2026-12-27T14-28-38Z_increment-2026-12-27-recheck_ccd88f/run.json).
G1 on the named arm's final scaffold: passed, score 1.0 (no regression).

**Honest observation beyond the pre-registered check:** every "smallest term" identified in both
arms this run had a value of either exactly `0.0` or within two orders of magnitude of it
(`-0.00096`, `-0.0009`) — these are near-dead terms (e.g. a contact bonus that never fires within
a 60-step budget, or an effort penalty on a joint the policy barely moves), not merely the
*relatively* smallest of several substantial terms. A dead term is cheap to "reconsider" by
accident on any ordinary edit regardless of any nudge, which is a plausible, honest explanation for
why naming it specifically added no detectable lift here: there was little room left for naming to
matter when the un-nudged arm was already about as likely to touch a term contributing nothing.
This is named here rather than quietly absorbed into "no effect" — a cleaner test of this
mechanism would need a scaffold whose smallest term is still a meaningfully-sized, non-degenerate
contributor, which `dev-a`'s current baseline/revision trajectory did not produce within this
budget on this run. Not rerun with a different seed to try for a cleaner pair, which would be
cherry-picking against this project's own anti-cheat ethic (routines/registry.md, 2026-12-25
entry).

A real, honestly-reported negative result — the second `refutes_if`/`inconclusive`-shaped outcome
in a row after 2026-12-26's `confirms_if`, and a valid, publishable one per spec.md §7: "a negative
result satisfies these criteria."
