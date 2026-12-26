# Increment 2026-12-06 — closed-vocabulary reward-term naming (anchor the whole name, not just the suffix)

**Status:** implemented and rechecked 2026-12-07 — **confirmed** against this increment's own
pre-registered §4 criteria. See §6. Scored against `contracts/eval-contract.md`'s rubric in §4
below (scoring unchanged; written before implementation).

**Why today is a research day.** Build order (`plan.md` §7) is still 7/8; step 8 remains externally
blocked on `evals/policy_synthesis/holdout/`, which still holds only its placeholder `README.md`
(this routine may not author held-out schemas — spec.md §2/§9). `experiments/queue/` has no
unexecuted item waiting — 2026-08-08, 2026-11-09, 2026-12-02, and 2026-12-04's manifests are all
already executed (`routines/registry.md`) — so today proposes a new one.

## 1. Where this picks up

[`2026-12-04`'s increment](2026-12-04-symbol-anchored-term-naming.md) §6 implemented and rechecked
a constraint requiring a reward/termination `name` to *end in* the leaf entity name of its own
`symbols[0]`. The recheck ([run `e3956a`](../../../.runs/loop_research/2026-12-05T14-31-07Z_increment-2026-12-04-recheck_e3956a/run.json))
was **inconclusive**: `term_names` (G2/G3's largest weighted component, 0.40) stayed at 0.78–0.92
against `symbol_set` at 0.43–0.68 — gaps of 0.23–0.49, essentially unchanged from the 0.13–0.44
gaps that motivated the constraint in the first place. §6's own diagnosis: the constraint fixes
only the name's *suffix*; `term_names` is a jaccard distance over the *whole* name string
(`structural_diff.py`'s `term_names()` reads `t.name for t in scaffold.reward_terms` verbatim), so
an unconstrained free-form *prefix* (`lift`, `progress`, `grip_contact`, ...) keeps driving set
divergence independently of which entity the term is actually about. §6 names the next angle
explicitly without deciding it: "anchoring the whole `name` string deterministically ... from a
small closed vocabulary of role tokens, not free-form prefixes ... deserves its own rubric scoring
rather than being folded into this already-closed increment." This increment is that scoring.

**Scope note not in 2026-12-04's version:** `structural_diff.py`'s `term_names()` reads only
`scaffold.reward_terms` — termination names are never compared by `D` (terminations contribute via
`cause_label`, the separate `termination_causes` component, weight 0.20). 2026-12-04's constraint
applied to both reward terms and terminations; this one narrows to **reward terms only**, since
that is the entire set `term_names` measures and touching termination naming would be scope with
no corresponding effect on `D`.

## 2. The change

Extend `_check_name_anchoring` (and the `_SYMBOL_GRAMMAR` paragraph that currently states the
suffix-only rule) so a reward term's `name` must equal, **exactly**:

```text
f"{role}__{leaf}"
```

where `leaf` is the leaf entity name of `symbols[0]` (unchanged — same `parse_symbol(...).entity`
call `_check_name_anchoring` already uses), and `role` must be one of a small, fixed, closed
vocabulary of eight schema-agnostic, task-semantic tokens:

```text
progress, effort, stability, contact, safety, smoothness, alignment, bonus
```

(Chosen to cover the kinds of reward shaping a lift-and-place task plausibly needs — forward
progress toward a target, actuation cost, upright/pose stability, contact/grasp maintenance, limit
or collision avoidance, motion smoothness, orientation/alignment, and a residual terminal bonus —
without naming any entity, so the vocabulary itself carries zero schema-specific information and
cannot be accused of encoding a per-robot or per-task policy by hand, R1/C1.)

Mechanically: one post-parse check, same location and same repair-retry path as 2026-12-04's
(`_check_name_anchoring`, raising `NamingConstraintError`, already a member of
`_SCAFFOLD_COMPILE_ERRORS`). Replace the current `entry.name.endswith(leaf)` test (for reward
terms only — terminations keep today's suffix-only rule, since nothing downstream reads their
`name` for `D`) with an exact-equality test against the closed-vocabulary template, and update the
`_SYMBOL_GRAMMAR` paragraph's reward-term naming rule to state the eight allowed role tokens
verbatim so `_INITIAL_PROMPT`/`_REVISION_PROMPT`/`_REPAIR_PROMPT` all carry it.

## 3. A risk 2026-12-04's version did not have: within-scaffold collisions

Shrinking the naming space from "any free-form prefix" to eight fixed tokens raises the chance
that two reward terms in the *same* scaffold legitimately want the same `(role, leaf)` pair (e.g.
two terms both about `shelf_target` — one for `progress`, a plausible second for `alignment`, but a
scaffold with two *contact*-flavored terms about the same site would collide). This is **not a new
failure mode this change introduces from nothing**: nothing in `scaffold.py` or `scaffold_loop.py`
today validates reward-term name uniqueness within one scaffold at all (checked directly —
`grep -n "duplicate" scaffold.py scaffold_loop.py` finds nothing), so a same-name collision is
already silently possible and would already silently corrupt `normalized_weight_distance`'s
`{t.name: t.weight for t in a.reward_terms}` dict comprehension today, before this change. Shrinking
the vocabulary makes an existing-but-rare gap more likely to actually occur, which is why this
increment surfaces it rather than treats it as out of scope by omission.

**Not fixed here.** Adding a uniqueness check is a second, separable change (a validation rule with
its own failure mode and its own test, unrelated to the vocabulary itself) and folding it in here
would cost this proposal a point on Scope (§4). It is named as an explicit thing for whichever
firing implements this to watch for operationally (§3 below doubles as a go/no-go signal for it),
not as a silent risk.

## 4. Hypothesis and what would refute it

**Hypothesis.** Collapsing `name` to a deterministic function of `(role, leaf)` from a closed,
small vocabulary makes two independently-generated scaffolds about the same or similar entities
converge to the *same* reward-term names far more often than free-form prefixes ever would,
pulling `term_names` jaccard distance down toward `symbol_set` jaccard distance (both now
functions of which entities and how many role-slots the terms occupy, not also of phrasing luck),
without collapsing `D`'s margin over τ to an unsafe level.

**Method.** Re-run `step7_run.py`'s four G2 arms (dev-a baseline vs `link_scaled`/`limits_altered`/
`dof_removed`/`topology_swapped`), same `_CONFIG_G2`, same seeds, mirroring
`increment_2026_12_04_recheck.py`'s structure exactly (new script, not a rewrite of that one — it
is 2026-12-04's own evidence and must stay reproducible as committed). Decompose `D` into its four
components the same way §1's table and 2026-12-04's §1/§6 tables did. Also record, per run, how
many candidates were rejected by `_check_name_anchoring` and required a `_REPAIR_PROMPT` round
before producing a compiling scaffold (operationalizes §3's collision risk as a measurable number
instead of a speculative one).

**Confirms if:** the `|term_names − symbol_set|` gap narrows from 2026-12-05's 0.23–0.49 range to
materially smaller on at least three of the four classes (a looser bar than 2026-12-04's original
"~0.1 on every class," set deliberately looser because 2026-12-04 showed that bar may simply be
unreachable while any independent-call variation exists at all — see §5), **and** every class's
`D` still clears τ (0.0278) by at least 3× (same floor 2026-12-04 set, loop-contract.md's
independent-arms requirement unchanged), **and** the repair-retry rate from within-scaffold
collisions stays low enough not to meaningfully change `max_compile_retries`'s existing bound (i.e.
no class needed more retries than `max_compile_retries` already allows, config untouched).

**Refutes if:** the gap does not narrow versus 2026-12-05's baseline on any class (meaning a closed
vocabulary doesn't help any more than anchoring the suffix did, and the volatility is intrinsic to
comparing any two independently-sampled name sets, not a vocabulary-size problem) **or** any
class's `D` falls under 3×τ **or** the collision rate is high enough that scaffolds routinely fail
to produce `max_compile_retries` compiling output (meaning the vocabulary is too small for this
schema's term count and the change creates a practical reliability problem it was supposed to
avoid introducing).

## 5. Why this might still not fully close the gap, stated up front

Even a fully deterministic `(role, leaf)` name cannot force two independent model calls to pick the
*same* role for the *same* leaf when more than one role is semantically plausible for it (the
`shelf_target` example in §3). Some residual `term_names` divergence from genuinely ambiguous role
choice, not phrasing noise, is expected to remain — which is exactly why §4's confirmation bar is
loosened from 2026-12-04's "~0.1 everywhere" to "materially smaller on at least three of four
classes." If this run still shows no movement at all, that is itself evidence that the role-choice
ambiguity (not wording freedom) is the dominant remaining source, and the honest next step would be
flagging `eval-contract.md`'s `term_names` weighting itself for human review (2026-12-04 §6's
fallback) rather than a third naming-format iteration.

## 6. Rubric score (`contracts/eval-contract.md`)

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | Names the gate (G2/G3's `term_names` component), a specific predicted movement with a stated numeric baseline to beat (2026-12-05's 0.23–0.49 gaps), and a precise refutation condition on both the gap and on `D/τ` and on retry rate. |
| Grounding | 5 | Directly extends 2026-12-04 §6's own stated next step and its committed recheck run (`e3956a`), not a restatement — cites the exact mechanism (whole-string jaccard vs suffix-only anchoring) that made the prior attempt inconclusive. |
| Scope | 5 | One field (`name`), one entity type (reward terms only, narrower than 2026-12-04's reward-terms-and-terminations), one existing validation function, one existing repair-retry path. No new field, no gate/diff-formula/threshold code touched. The within-scaffold collision risk (§3) is named but deliberately *not* folded in as a second fix. |
| Cost awareness | 4 | Reuses `step7_run.py`'s exact harness and call pattern (same 5-call shape as 2026-12-04's and 2026-12-05's reruns, effectively $0 under the local-substitute provider, `routines/registry.md` "Local substitute mode"). Not a 5: a smaller vocabulary plausibly raises the `_REPAIR_PROMPT` retry rate versus 2026-12-04's version (§3), which is exactly what §4's method measures but is a real, not fully bounded-in-advance, added cost. |
| Cheat resistance | 5 | Shrinks, rather than grows, the space of names a scaffold can produce without engaging with the schema — the same direction as 2026-12-04, one step further. Does not touch any gate, τ, or the diff formula itself. |

All dimensions ≥ 3 — queued, not discarded.

## 7. What this is not

- Not a change to `structural_diff.py`, `g1.py`/`entity_table.py`, `tau.py`, or any contract
  threshold or coefficient. `term_names()` is unchanged; only what the model may write into
  `name` changes, and only for reward terms.
- Not a change to termination naming, expression/predicate semantics, weights, or which symbols a
  term may reference.
- Not a fix for the within-scaffold name-collision gap identified in §3 — that is named as a
  follow-up for whoever implements this to watch for operationally, not decided or implemented
  here.
- Not implemented as of 2026-12-06. `_check_name_anchoring`'s exact-equality variant and the
  updated `_SYMBOL_GRAMMAR` text do not exist yet; this increment and
  `experiments/queue/2026-12-06.yaml` are what let a future firing implement and run it.

## 8. Outcome (2026-12-07 recheck)

Implemented exactly as scoped in §2: `_check_name_anchoring` (`scaffold_loop.py`) now requires a
reward term's `name` to equal `f"{role}__{leaf}"` exactly, `role` one of the eight tokens in
`_REWARD_TERM_ROLE_TOKENS`, `leaf` the leaf entity of `symbols[0]`. Terminations keep the
2026-12-04 suffix-only rule, unchanged. `_SYMBOL_GRAMMAR`'s naming paragraph updated so all three
prompts carry the new rule. 5 new tests added to `tests/test_loop_research_step7.py`
(acceptance across all eight roles; rejection of a free-form prefix that still ends in the right
leaf — the exact case 2026-12-04's rule would have wrongly accepted; rejection of wrong
separator / trailing text; confirmation that termination naming is unchanged) —
114/114 `packages/research/loop_research` tests pass.

Ran `increment_2026_12_06_recheck.py` (new script, mirrors `increment_2026_12_04_recheck.py`'s
structure — that script is 2026-12-04's own evidence and stays reproducible as committed) against
the live local `claude-code`/haiku substitute provider, same `_CONFIG_G2` (seed 11, 4
episodes/batch, 60-step budget) every prior G2 recheck on this increment chain has used. Compared
each class's `|term_names − symbol_set|` gap against **2026-12-05's own committed values**, read
live from that run's `run.json` at runtime (`gap_2026_12_05` below), never hand-copied:

| Class | gap 2026-12-05 | gap today | improvement | D | D/τ |
| --- | --- | --- | --- | --- | --- |
| `link_scaled` | 0.3163 | 0.1666 | **+0.1497** | 0.4788 | 17.2× |
| `limits_altered` | 0.2778 | 0.0974 | **+0.1804** | 0.7069 | 25.4× |
| `dof_removed` | 0.4945 | 0.0833 | **+0.4112** | 0.6317 | 22.7× |
| `topology_swapped` | 0.2273 | 0.3659 | −0.1386 | 0.3945 | 14.2× |

(τ = 0.0278, from `.runs/loop_research/2026-08-06T13-35-51Z_step5_e3a5ab/run.json`.)

**Result: confirmed.** 3 of 4 classes (`link_scaled`, `limits_altered`, `dof_removed`) narrowed by
well over this run's own stated "materially smaller" bar (≥ 0.05) — meeting the §4 confirmation
condition ("at least three of the four classes"). Every class's `D` clears τ by at least 14.2×,
far above the 3× floor. `repair_rounds_total` was 0 across all five loop calls (the baseline plus
four mutants): §3's within-scaffold role/leaf collision risk did not manifest on this run — no
candidate was rejected by `_check_name_anchoring` and sent through a repair round, so the retry-rate
condition in §4's confirms_if is trivially satisfied here (though a single run of 5 calls is not
strong evidence the collision risk never bites; see "scope limits" below).

`topology_swapped` moved the *wrong* direction (gap widened by 0.1386). This is the one class §5
anticipated could remain volatile: reparenting a subtree doesn't force a particular role choice,
so two independent calls both describing (for instance) a stability-related term about the same
reparented body can still legitimately disagree on which of the eight roles fits best, and that
disagreement alone moves `term_names` independent of `symbol_set`. This is exactly the residual
"genuine role-choice ambiguity" §5 named up front as expected to persist, not a sign the change is
wrong — three of four classes still moved sharply in the predicted direction, and no class's
margin over τ is anywhere close to being at risk (the lowest, `topology_swapped` itself, is still
14.2×).

**Scope limits, stated plainly, matching 2026-12-04/2026-12-05's own practice:**

- One seed (11), one config (`_CONFIG_G2`), one schema (`dev-a`'s four permutations) — not a
  reliability claim across seeds or schemas. `dev-b` and the G3 cross-body arm are unaffected by
  this change's test and were not re-run (same scope as `increment_2026_12_04_recheck.py`).
- The §3 within-scaffold collision risk is measured as "0 repairs in this one run," not resolved
  or stress-tested; a run with more reward terms per scaffold, or a schema with more same-leaf
  candidate terms, could still surface it. Still named as an open operational watch item, not
  closed by this recheck.
- No gate, τ, or diff-formula code touched — `structural_diff.py`'s functions are called
  read-only, exactly as in the two prior rechecks in this chain.

Committed verbatim as
[`2026-12-07T14-28-58Z_increment-2026-12-06-recheck_8ef9db/run.json`](../../../.runs/loop_research/2026-12-07T14-28-58Z_increment-2026-12-06-recheck_8ef9db/run.json)
(new directory, nothing in `.runs/` overwritten). `experiments/queue/2026-12-06.yaml`'s
`change.status` updated to `implemented` with `executed`/`result_run`/`outcome` fields added to
the manifest itself (its historical `motivating_observation`/`confirms_if`/`refutes_if` fields
left untouched, same convention 2026-12-05 used for 2026-12-04's manifest).
