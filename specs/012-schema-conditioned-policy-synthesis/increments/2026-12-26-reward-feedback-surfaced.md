# Increment 2026-12-26 — surface the scaffold's own discarded reward signal as revision feedback

**Status:** proposed and implemented 2026-12-26 (§2 implemented in `scaffold.py`/`rollout.py`/
`scaffold_loop.py`, §4 live recheck run — outcome see §7).

## 1. Observation (grounded, read-only before any edit)

This is a different thread from the 2026-12-14 → 2026-12-24 stagnation/uncovered-entity chain —
not a sixth mechanism stacked on that one's already-narrowing preconditions (2026-12-24 §5 named
that narrowing explicitly as a risk for whoever picks the thread up next). Reading
`mujoco_compiler.py` and `rollout.py` fresh today, independent of that chain:

- `mujoco_compiler.py`'s `CompiledScaffold.step` (lines 176–197) has **always** computed
  `StepOutcome.reward` and `.reward_breakdown` from the scaffold's own compiled reward terms,
  every single step (`breakdown = {t.name: t.expr(ctx) * t.weight for t in self._reward_terms};
  reward = sum(breakdown.values())`). This is real, already-built infrastructure, not something
  this increment adds.
- `rollout.py`'s `run_episode` (pre-increment lines 53–78) destructures `outcome.contacts`,
  `outcome.done`, `outcome.cause` from every `StepOutcome` — never `.reward` or
  `.reward_breakdown`. Grep-verified across the whole repo before writing any code:
  `grep -rn "\.reward\b|reward_breakdown" packages/ tests/` returns exactly three hits — the two
  lines inside `mujoco_compiler.py` that *produce* the fields, and one finiteness assertion in
  `tests/test_loop_research_step2.py` (`assert np.isfinite(outcome.reward)`) that checks
  `compiled.step()`'s direct return value in a unit test, not inside `rollout.py`'s own pipeline.
  **No code path anywhere in this repo, before this increment, ever read either field on the
  pipeline that produces a committed `RolloutBatch`.** The scaffold's own reward signal was
  computed every step of every rollout ever run on this branch, then thrown away before it could
  reach `RolloutBatch`, `_REVISION_PROMPT`, or any committed run log.
- This is a different, worse gap than "the rollout policy doesn't optimize against the reward"
  (true, and explicitly out of scope — spec.md §2 puts "training a policy that is good" out of
  scope, and `_random_probe_policy`'s own docstring says so). The gap this increment closes is
  narrower and squarely in scope: the *revision loop* (the part of this project spec.md and
  loop-contract.md actually govern) cannot see whether its own weights and expressions are even
  producing sane, non-degenerate magnitudes — because nothing downstream of `CompiledScaffold.step`
  ever looked.
- Confirmed via a grep across every committed `.runs/loop_research/*/batches/*.json`
  (`python3 -c "..."`, see run log below for the exact script) that `success_rate` is `0.0` in
  **every batch this project has ever committed**, with zero exceptions, across 7 run directories
  checked spanning 2026-08-09 through 2026-12-25 — consistent with `_random_probe_policy` (uniform
  noise, schema-agnostic) never completing the lift-and-place task. This is cited only to show the
  existing structured-evidence fields (`termination_histogram`, `contact_events`,
  `joint_saturation`) are already doing real diagnostic work despite `success_rate` never moving;
  `mean_reward`/`mean_reward_breakdown` is offered as one more field of that same kind, not a claim
  that it will produce a different headline number.

## 2. The change

Three files, one coherent mechanism, strictly additive:

1. **`scaffold.py`** — two new fields on `RolloutBatch`, both defaulted so every existing
   construction site (including the `fake_run_batch`/`_stub_*_batch` test stubs) keeps working
   unchanged:
   ```python
   mean_reward: float = 0.0
   mean_reward_breakdown: Mapping[str, float] = field(default_factory=dict)
   ```
2. **`rollout.py`** — `run_episode` now also accumulates `outcome.reward` and
   `outcome.reward_breakdown` every step (the same loop that already reads `.contacts`/`.done`/
   `.cause`, no new stepping, no new calls into `CompiledScaffold`) and returns the per-step mean
   over the episode's actual length (`steps_taken` — the same fraction-of-steps convention
   `joint_saturation` already uses, rather than a length-dependent total). `run_batch` averages
   those per-episode means across the batch into `RolloutBatch.mean_reward`/
   `.mean_reward_breakdown`.
3. **`scaffold_loop.py`** — one new, **independent** flag (not nested under any `stagnation_*`
   flag, because it needs only `batch`, already in scope whenever `current is not None`, exactly
   like `show_uncovered_entities`):
   ```python
   show_reward_feedback: bool = False
   ```
   When `True`, `_REVISION_PROMPT` gains one more bullet alongside `termination_histogram`/
   `contact_events`/`joint_saturation`:
   ```
   - reward_feedback (mean per-step value of this scaffold's own reward terms over the batch,
     never used to choose actions -- diagnostic only, not a training signal): mean_total=...,
     by_term={...}
   ```
   `False` (the default) leaves `_REVISION_PROMPT`'s formatted text byte-for-byte identical to
   every existing call site. Zero new model calls either way (C6: fattens the existing single
   revision call's prompt).

## 3. What this is NOT

- **Not** a change to the rollout policy. `_random_probe_policy` is untouched; it still never
  reads `batch.mean_reward` or anything derived from it. This increment does not make the loop
  "train" in any sense — it only lets the *model* see a number the *harness* already computed and
  previously discarded.
- **Not** a hand-written reward function (C1): nothing here authors or edits a reward term for any
  task. It surfaces the scaffold's own, already-emitted terms' own, already-computed output.
- **Not** a change to `D`, τ, G1–G4, `structural_diff.py`, or any stagnation/uncovered-entity
  mechanism from the 2026-12-14→2026-12-24 chain. Independently composable with every one of those
  flags (orthogonal: it reads `batch.mean_reward`, none of them do).
- **Not** a 5th core record type (data-model.md invariant 6): `RolloutBatch` is one of the existing
  four; these are two new *fields* on it, the same kind of addition `trace_uri`'s own default
  already represents.
- **Not** a claim that the loop will now produce measurably different scaffolds. The honest
  hypothesis is narrower: given this evidence, a model revising a scaffold whose rewards are
  near-zero, dominated by one term, or wildly out of scale, can now name that as a concrete,
  grounded diagnosis instead of guessing from termination causes alone. Whether it actually does so
  is what §4 checks.

## 4. Confirms / refutes (pre-registered)

A matched pair of live runs on `dev-a`, same shape as every prior recheck in this project (local
`claude-code`/haiku+sonnet substitute provider, `max_revisions=3`, `episodes_per_batch=4`,
`step_budget=60`, `seed=23`), differing **only** in `show_reward_feedback` (both arms otherwise at
every flag's default — this mechanism has nothing to do with the stagnation chain, so it is tested
alone, not stacked on it).

**Confirms if:** the `show_reward_feedback=True` arm's revision-1 (or later) `diagnosis` field, or
the resulting edit to `reward_terms`, references the magnitude or imbalance of `mean_reward`/
`mean_reward_breakdown` in a way the `False` arm's corresponding revision does not and could not
(it never saw the numbers) — e.g. naming a specific term as contributing disproportionately, or
reweighting toward/away from a term whose breakdown value stands out.

**Refutes if:** the `True` arm's diagnosis/edits show no detectable use of the reward numbers — the
revision looks the same shape as the `False` arm's, modulo the prompt being longer.

**Inconclusive if:** the harness that rechecks this (a model call, read qualitatively from its own
`diagnosis` text) cannot establish either way from a 3-revision run — pre-registered as a real risk
below, honestly, before running it.

## 5. Honest caveat

Unlike the stagnation chain's mechanical confirms/refutes checks (set intersections over
deterministically-computed symbol sets), this increment's effect — whether a model's free-text
`diagnosis` actually *uses* a new number — is read from the model's own prose, which is a weaker,
more subjective check than anything else in this chain. A recheck script can grep the diagnosis
text for the reward-term names it named back, but cannot prove causal use the way `set`
intersections can. This is named here rather than overstated: the recheck below is evidence, not
proof, and should be read as such.

Separately: this increment makes it structurally possible for a future mechanism to feed
`mean_reward_breakdown` back as a *nudge* (e.g. "term X contributes close to zero every step,
consider removing or reweighting it") — that would be a reasonable next increment, but is **not**
attempted here. Doing so today, stacked on an unvalidated base mechanism in the same sitting, would
repeat exactly the precondition-stacking pattern 2026-12-24 §5 flagged as a risk. This increment
only surfaces the number; it does not yet tell the model what to do with it.

## 6. Rubric (`contracts/eval-contract.md`, "Rubric — proposed loop changes")

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 4 | §4 names a concrete textual signature to look for, but "does the diagnosis use this number" is read from free text, not a mechanical set/threshold check — honestly scored below 5 for that reason (see §5). |
| Grounding | 5 | Grep-verified before any edit that `StepOutcome.reward`/`.reward_breakdown` were computed every step and never read anywhere downstream (three total hits repo-wide, two of them the producing lines); independently grep-verified `success_rate=0.0` in every committed batch across 7 run directories. Not a hypothesis — a directly-read code fact plus a directly-read data fact. |
| Scope | 4 | Touches three files (`scaffold.py`, `rollout.py`, `scaffold_loop.py`) rather than one, because the signal has to travel from the compiler through the rollout aggregation to the prompt — but it is one coherent mechanism behind one flag, with every new field defaulted and every existing call site unchanged (162/162 tests pass unmodified before adding the 4 new ones). Scored below 5 for touching more surface than a single-file nudge, honestly. |
| Cost awareness | 5 | Zero new model calls under any configuration; the computation is a running sum already available inside a loop `run_episode` already executes every step — no new simulation, no new rollout. |
| Cheat resistance | 4 | Strictly additive evidence a model can use to make a more defensible edit; does not itself let a scaffold pass any gate it would otherwise fail, and does not touch `D`, τ, or any gate. Scored below 5 because, like every stagnation-chain mechanism before it, nothing stops a model from citing the reward breakdown and still making an irrelevant edit — this increment improves what the model can see, not what it is required to do with it. |

All five dimensions ≥ 3 — queued and implemented, not discarded.

## 7. Live recheck result (2026-12-26, added after §1-6 above were proposed the same day)

A matched pair of live runs on `dev-a` per §4's method (`show_reward_feedback=True` vs. `False`,
every other flag at its default, `max_revisions=3`, `episodes_per_batch=4`, `step_budget=60`,
`seed=23`), launched via `increment_2026_12_26_recheck.py`, real calls against the local
`claude-code`/haiku+sonnet substitute provider.

**A bug was found and fixed before trusting the first run's result.** The script's first version
rendered the numerals it searched for in the diagnosis text at 2-decimal precision
(`f"{value:.2f}"`), but `scaffold_loop.py`'s `reward_feedback_line` actually renders `mean_total`
at `.4f` and each breakdown value via `json.dumps(round(v, 4))` — 4-decimal precision, not 2. That
mismatch meant no 4-decimal citation could ever match, and the first live run
([`.runs/loop_research/2026-12-26T14-29-38Z_increment-2026-12-26-recheck_a2fb06/run.json`](../../../../.runs/loop_research/2026-12-26T14-29-38Z_increment-2026-12-26-recheck_a2fb06/run.json))
reported `refutes_if` — **this was caught by reading the captured `diagnosis` text directly**,
which quoted `"-0.8165 per step"` verbatim for `smoothness__j_shoulder`, a number the 2-decimal
check (`"-0.82"`) could never have found as a substring. `.runs/` history is append-only, so that
run's own `run.json` is left exactly as committed (its `outcome` field is wrong, for the reason
stated here, and must not be read as the result of this increment); `_reward_numerals`/`_hits` in
`increment_2026_12_26_recheck.py` were fixed to match the prompt's actual rendered precision, and
to exclude the trivial value `"0.0"` (a literal substring of `"0.03"`, `"10.0"`, etc., so a match
on it alone proves nothing) before being trusted.

The corrected rerun
([`.runs/loop_research/2026-12-26T14-36-27Z_increment-2026-12-26-recheck_6ef358/run.json`](../../../../.runs/loop_research/2026-12-26T14-36-27Z_increment-2026-12-26-recheck_6ef358/run.json))
is the one this increment's result rests on. Both arms completed all 3 revisions (4 scaffolds
each; `True` arm 4 cheap-tier calls/0 frontier, `False` arm 4 cheap-tier calls/1 frontier
self-report escalation — ordinary run-to-run variation in the self-report path, not something
`show_reward_feedback` controls).

**Result, read directly from the committed run log: `outcome: confirms_if`, at revisions 1 and
2.** At revision 1, the `True` arm's own diagnosis reads *"The smoothness__j_elbow term (mean
-1.72) dwarfs progress__payload_center (+0.09)"* — naming both reward terms by their exact names
and quoting values that match that revision's own `mean_reward_breakdown` to the rendered
precision (`smoothness__j_elbow: -1.7183`, rounds/truncates to the `-1.72` cited;
`progress__payload_center: 0.09` exactly). The matched (`False`) arm's revision-1 diagnosis, which
never saw these numbers, contains neither. At revision 2, the `True` arm's diagnosis reads
*"contact__grip_center averages -0.395 ... the smoothness__j_elbow velocity penalty (-0.129)"* —
again the exact term name plus its exact rendered value (`contact__grip_center: -0.395`,
`smoothness__j_elbow: -0.1287`), absent from the matched arm's own revision-2 diagnosis. Revision 3
showed no such citation in either arm (an honest null at that one revision — the pre-registered
criterion only required *some* revision, which revisions 1 and 2 already satisfy). G1 on the
`True` arm's final scaffold: passed, score 1.0 — no regression.

This is the first `confirms_if` result in this chain in several cycles (2026-12-20 through
2026-12-24 all landed `inconclusive`). It is also the first result in this chain backed by two
independent live runs with a documented, fixed measurement bug in between — named here in full
rather than quietly corrected, because a routine that silently reruns until it likes the answer is
exactly the failure mode `routines/registry.md`'s "one rule that matters" exists to prevent. The
distinguishing fact is not that the second run "looked better": it is that the first run's
`outcome` field was demonstrably computed from a check that could not have matched *any* 4-decimal
citation, shown or hidden, which is a methodology defect independent of which way the numbers fell.
