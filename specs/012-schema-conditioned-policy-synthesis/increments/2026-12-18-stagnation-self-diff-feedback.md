# Increment 2026-12-18 — stagnation self-diff feedback

**Status:** proposed, not implemented. Queued as
[`experiments/queue/2026-12-18.yaml`](../../../experiments/queue/2026-12-18.yaml) for a future
firing to implement + recheck.
**Targets:** loop structure — "what feedback it sees" (routine prompt v2 §"Decide what today is";
loop-contract.md C3). Picks up exactly where
[2026-12-14's increment](2026-12-14-stagnation-triggered-tier-escalation.md) left off: its own §4a
redirected "the next structural proposal toward the revision prompt/constraint shape ... rather
than toward tier-selection logic." This is that next proposal.

## 1. Observation (grounded, read-only, no model calls)

2026-12-14 added `ScaffoldLoopConfig.stagnation_escalation`: when a cheap-tier revision's
candidate differs from its own parent by less than `stagnation_tau` under `structural_diff.py`'s
`structural_diff()` — the same function G2/G3 are graded with — it forces one frontier-tier
regeneration, logged in `calls_by_tier["frontier_stagnation"]`
(`packages/research/loop_research/scaffold_loop.py:721-750`). Executed 2026-12-15 against a real
`claude-code/haiku`+`sonnet` run (`dev-a`, `max_revisions=3`): the mechanism fired at every
revision offered the chance (`stagnation_fired_at_revisions=[1, 2, 3]` of 3), but the
frontier-forced replacement's own `D(parent, child)` stayed **below** τ=0.0278 at all three
(`[0.0133, 0.0, 0.0]`) — while a matched run with the flag off produced *larger* diffs at the same
three indices (`[0.035, 0.0821, 0.0429]`), all above τ. Evidence:
[`.runs/loop_research/2026-12-15T14-37-37Z_increment-2026-12-14-recheck_ee66d1/run.json`](../../../.runs/loop_research/2026-12-15T14-37-37Z_increment-2026-12-14-recheck_ee66d1/run.json).
Read today, unchanged.

That increment's own conclusion (§4a, quoted above) is the premise here: switching *which model*
answers a stagnant revision did not help, in the only two instances this chain has ever measured
(the one historical self-report escalation and this recheck's three forced ones). What has never
been tried is telling the model, as evidence, that its own last edit was measured as
structurally near-identical to what came before it — the exact number the gates would grade it on
— and asking the cheap tier to try again with that fact in view, instead of routing the step to a
different model.

Confirmed today, reading the code fresh rather than reusing 2026-12-14's line numbers (this
branch has moved on since): `run_scaffold_loop`'s revision loop (`scaffold_loop.py:671-795`) always
has `scaffolds[-2]` and `scaffolds[-1]` available by the time it is about to build the *next*
revision's prompt, because `scaffolds.append(candidate); current = candidate`
(`scaffold_loop.py:772-773`) runs every iteration and `current` is never reassigned any other way —
`current` **is** `scaffolds[-1]` at loop-top, always. So `structural_diff(scaffolds[-2],
scaffolds[-1])` — zero new state, zero new model call — is exactly "how different was the scaffold
I am about to revise from its own parent," available for free at the same point
`_uncovered_entities(current, entities)` is already computed unconditionally
(`scaffold_loop.py:685`, increment 2026-12-16's convention).

## 2. The change

One new, **opt-in** field, following 2026-12-14/2026-12-16's exact pattern:

```python
stagnation_feedback: bool = False   # False preserves exact current behavior
```

`run_scaffold_loop`'s eager-validation check (`scaffold_loop.py:623-630`) widens from
`config.stagnation_escalation and config.stagnation_tau is None` to
`(config.stagnation_escalation or config.stagnation_feedback) and config.stagnation_tau is None` —
both mechanisms share one tau, read from `tau.py`'s derivation or a run log, never a second
hand-typed literal.

In the `else:` branch that builds `_REVISION_PROMPT` (`scaffold_loop.py:681-705`), alongside the
existing `uncovered_entities_line` computation, add a second line computed the same way —
unconditionally (cheap, no model call), rendered only when the flag is set:

```python
own_diff = structural_diff(scaffolds[-2], scaffolds[-1]) if len(scaffolds) >= 2 else None
stagnation_feedback_line = (
    f"\n- stagnation_notice: your last edit changed this scaffold from its own parent by "
    f"D={own_diff:.4f} under the same structural-diff metric G2/G3 are graded with "
    f"(tau={config.stagnation_tau:.4f} is the threshold the gates use to call a change real). "
    + (
        "This is BELOW tau -- the last edit did not register as a real structural change. "
        "Make a larger change this revision: a different reward term, a different termination "
        "cause, a removed or added curriculum stage -- not a weight or wording tweak."
        if own_diff < config.stagnation_tau
        else "This is above tau -- the last edit registered as a real structural change."
    )
    if config.stagnation_feedback and own_diff is not None
    else ""
)
```

`_REVISION_PROMPT`'s evidence bullet (`scaffold_loop.py:371`) gains the new placeholder exactly
where `uncovered_entities_line` already sits:
`success_rate ...: {success_rate}{uncovered_entities_line}{stagnation_feedback_line}`, and the
`.format(...)` call (`scaffold_loop.py:692-705`) gains the matching keyword. With the flag at its
default `False`, `own_diff` is still computed (cheap) but `stagnation_feedback_line` is always
`""`, so every existing call site's formatted prompt is byte-for-byte unchanged — the same
guarantee 2026-12-14 and 2026-12-16 each verified by diffing formatted strings, not eyeballing.

This is independent of, and composable with, `stagnation_escalation`: a run can set either, both,
or neither. Setting both would let `stagnation_escalation` replace a stagnant candidate via forced
frontier *and* still show the next revision's prompt whatever `D` the final accepted candidate
carries — the two are not mutually exclusive, and this increment does not change
`stagnation_escalation`'s existing (refuted-as-a-standing-default, but not reverted) behavior at
all.

## 3. What this is NOT

- Not a redesign of `structural_diff.py`, τ, G1–G4, or the rubric. `structural_diff()` and
  `config.stagnation_tau` are read, never recomputed or adjusted.
- Not a second escalation policy. `stagnation_escalation` is untouched; this adds a different,
  independently-flagged mechanism that never forces a different model tier.
- Not a hand-written reward function or a task-text branch (C1): the fed-back number is computed
  from the scaffold objects via the existing contract-grade function, not from `task_text`, and
  the mechanism is identical for every schema and task.
- Not a claim that this will work. §4's `refutes_if` branch is a live possibility this increment
  takes seriously — see the cheat-resistance discussion in §6, which is the reason this is scored
  below 5 on that dimension rather than assumed safe by analogy to 2026-12-16's clean result.

## 4. Confirms / refutes (pre-registered, for whoever executes this)

Mirrors 2026-12-14's method: a matched pair of live runs on `dev-a`, `max_revisions >= 3` (feedback
needs at least one revision after a stagnant one to have anything to act on), identical seed and
config apart from `stagnation_feedback`, τ read from the same committed calibration run
(`.runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json`, τ=0.0278).

**Confirms if:** at revision indices where the scaffold being revised was itself flagged stagnant
(`D(scaffolds[-2], scaffolds[-1]) < tau`), the `True` arm's *next* revision produces a
`D(parent, child)` that exceeds τ more often, or by a larger margin, than the matched `False` arm
at the same index — **and** the increase is not concentrated entirely in the two components of
`D` that are cheapest to move without a real behavioral change: `term_names`
(`structural_diff.py`'s 0.40 weight) and `normalized_weight_distance` (0.15 weight). The recheck
must report the four-component breakdown for any revision it cites as evidence
(`term_names`/`symbol_set`/`termination_causes`/`weight_distance`, via `structural_diff.py`'s own
`term_names()`, `symbol_set()`, `termination_causes()`, `jaccard_distance()`,
`normalized_weight_distance()` — the same decomposition the 2026-12-12 g3-naming-recheck already
did, not a new analysis method), not just the aggregate `D` — see §6's cheat-resistance caveat for
why aggregate `D` alone would not be enough to call this a clean confirmation.

**Refutes if:** the fed-back number does not change the next revision's `D(parent, child)`
relative to the matched no-feedback arm at the same indices — i.e., telling the model the number
does not help it act on the number, the same failure shape 2026-12-14 found for switching tiers.
That would be a stronger and more concerning finding than 2026-12-14's: it would mean the
bottleneck is not which model answers, nor whether it is shown the fact of stagnation, but
something about the revision prompt's framing or the task's actual structural ceiling at this
schema/step-budget — and would redirect the next proposal toward the *constraint* shape of the
prompt (what the model is asked to hold fixed vs. free) rather than its *evidence* shape, which is
what both this and 2026-12-14's increment tried.

## 5. Honest caveat

Like 2026-12-16's entry, the two arms' trajectories diverge starting at whichever revision first
has `len(scaffolds) >= 2` (i.e., as soon as the flag can render anything), so a stagnation event
at revision `k` in one arm is not guaranteed to line up with one at the same index in the other —
each arm's candidates are independent live-model outputs from that point on. The pre-registered
comparison in §4 is written to compare each arm's *own* subsequent diff against its *own* prior
stagnation event, not the two arms' absolute values at a fixed index, for exactly this reason, but
a recheck should still report both arms' full `consecutive_structural_diffs` list (the same field
2026-12-14's run.json already carries) so a human can see where the trajectories actually
diverged, not just the summary verdict.

This increment is also, by construction, a direct bet that 2026-12-14's own redirect was correctly
aimed (prompt/evidence shape, not tier). If this *also* refutes, the honest reading is that neither
of this chain's two attempts at fixing stagnation (switch tier; show the number) has worked, and
the next proposal should question the revision prompt's constraints more structurally — e.g.
whether `_REVISION_PROMPT` ever explicitly permits removing/replacing a term outright versus only
ever showing evidence and leaving the edit shape implicit — rather than trying a third variant of
"give it more information."

## 6. Rubric (`contracts/eval-contract.md`, "Rubric — proposed loop changes")

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | §4 names the exact observation (per-revision `D(parent, child)` at indices following a flagged-stagnant scaffold, compared arm-to-arm) and requires the four-component breakdown, not just the aggregate, before calling it confirmed. |
| Grounding | 5 | Built directly on 2026-12-14's own executed, committed recheck and its explicit §4a redirect; cites current line numbers re-verified today (`scaffold_loop.py:671-795`, `:721-750`, `:681-705`, `:685`, `:772-773`), not copied from an older increment. |
| Scope | 5 | One new optional boolean, one new conditional prompt line computed from an existing function, one widened (not new) validation check. Composable with, and independent of, `stagnation_escalation`; touches no gate/τ/contract file. |
| Cost awareness | 5 | Zero new model calls under any configuration — fattens an existing single revision call's prompt (C6), exactly as 2026-12-16's mechanism does. Zero cost at the `False` default. |
| Cheat resistance | **3** | This is the dimension this proposal is most exposed on, and it is scored honestly rather than copied from 2026-12-14/16's 5s. Telling a model "make a structurally larger change" risks inducing a cosmetically large but task-ungrounded edit purely to clear the notice — e.g. renaming every term or reshuffling weights, which moves `term_names` (0.40 weight) and `weight_distance` (0.15 weight) a lot while `symbol_set` and `termination_causes` move little or not at all. Unlike 2026-12-16's entity-coverage feedback (grounded in real, resolvable schema entities by construction) or 2026-12-14's forced-frontier replacement (a whole different model's output, not a nudge toward a specific kind of edit), this mechanism explicitly asks for "bigger," which is exactly the shape of request a model can satisfy superficially. §4's confirms_if is written to require the component breakdown for this reason — a clean confirmation on aggregate `D` alone would not be trustworthy here, and the recheck must check for this before calling the result confirmed. |

4 of 5 dimensions at 5, one honestly at 3 for a named, structural reason — all ≥ 3, queued, not
discarded. The low score is itself evidence for how the recheck must be read, not a defect to
paper over before queuing it.
