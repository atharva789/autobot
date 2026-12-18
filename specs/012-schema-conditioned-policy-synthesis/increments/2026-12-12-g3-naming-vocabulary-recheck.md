# Increment 2026-12-12 — decompose G3 under closed-vocabulary naming (shared leaf names across dev-a/dev-b)

**Status:** proposed, not implemented (research day; propose/execute split, same convention
2026-11-09/2026-12-02/2026-12-04/2026-12-06/2026-12-08/2026-12-10 used — a future firing executes
this).
**Targets:** loop/graph structure question — whether a change already made for G2's benefit
(2026-12-06) has an unexamined side effect on G3, the gate spec.md §4 calls "the cheapest gate to
fail and the most important to keep."

**Why today is a research day.** Step 0 run first: `git fetch origin routine/experiments` +
`gh api repos/atharva789/autobot/pulls` (state=all, head=atharva789:routine/experiments) —
`routine/experiments` is 142 commits ahead of `master`, PR #6 open (draft, 0 reviews). Treated as
the repo's true state, not `master`, per step 0. Build order (`plan.md` §7) is still 7/8; step 8
remains externally blocked on `evals/policy_synthesis/holdout/`, which still holds only its
placeholder `README.md` (checked by directory listing only — `find`/`grep` on filenames, no file
content opened this firing; this routine may not author held-out schemas itself, spec.md §2/§9).
`experiments/queue/` has no unexecuted item waiting: `2026-08-08`, `2026-11-09`, `2026-12-02`,
`2026-12-04`, `2026-12-06`, and `2026-12-08`'s manifests are all already executed, and
`2026-12-10`'s manifest carries its own `executed: 2026-12-11` / `outcome: refutes_if` fields —
so today proposes a new one rather than executing an old one.

**This firing's own v1/v2 near-miss, recorded per every prior entry's convention.** The bootstrap
prompt delivered was `daily-loop-research.v1.md` verbatim (no step 0), as on essentially every
firing since 2026-08-05. Before running step 0, this firing read `spec.md`/`plan.md` §7 against a
bare `master` checkout (only `g1.py`, `records.py`, `smoke.py`, and a single `dev-a.xml` present —
no compiler, no negative control, no G2/G3 diff code), concluded step 1
("`TrainingScaffold` schema and compiler-to-MuJoCo") was the lowest incomplete build-order step,
and wrote a full duplicate: `packages/research/loop_research/{expr.py,compiler.py}`, a hand-written
`dev-a` baseline scaffold (`evals/policy_synthesis/dev/dev-a.baseline.json`), a `records.py`
loader addition, and two test files (18 new tests: 15 passing, 3 mujoco-gated skipped — no
`mujoco` in this sandbox). Caught via `git fetch origin && git branch -a`, which surfaced `routine/experiments` far
ahead of `master` carrying steps 1–7 under a different, canonical module layout
(`mujoco_compiler.py`/`scaffold.py`/`symbols.py`/`entity_table.py`, closed-vocabulary reward-term
naming, a `TrainingScaffold.from_json_file` convention this draft's own `records.py` independently
reinvented) and `gh api .../pulls` confirming PR #6 open with that work. Discarded the entire
duplicate via `git stash -u` + `git stash drop` before any `git add` — zero repo-state cost. This
is the same recurring pattern 2026-08-05 through 2026-12-11 already documented at length; not
re-detailed further here per `routines/registry.md`'s own 2026-11-10 flag about this cell's size,
and not worth a new push notification since the underlying cause (trigger still bound to `v1`,
**129 days** since `v2` shipped 2026-08-05 — `get_trigger` on `trig_012k5hZBEfTpeyTjTaJ2aGcb`
confirms `updated_at` unchanged since 2026-10-27 and the stored prompt still names
`daily-loop-research.v1.md` verbatim, checked live this firing — confirmable only by a human via
`update_trigger`) is already escalated and unchanged in kind.

## 1. Where this picks up

Two prior increments decomposed `structural_diff.py`'s four weighted components
(`term_names` ×0.40, `symbol_set` ×0.25, `termination_causes` ×0.20, `normalized_weight_distance`
×0.15) for **G2** — [2026-12-02](2026-12-02-g2-naming-vocabulary-control.md) (a deliberately-cheating
control) and [2026-12-04](2026-12-04-symbol-anchored-term-naming.md) (the real loop, against
`.runs/loop_research/2026-12-02T14-17-59Z_step7_b77f5f/run.json`). Neither, nor any other
committed increment (`grep -rln "term_names" specs/012-schema-conditioned-policy-synthesis/increments/`
run today, read in full), has ever decomposed **G3** (dev-a vs dev-b) into its four components —
every committed G3 result, including the only full-loop run on record
(`2026-12-02T14-17-59Z_step7_b77f5f/gates.json`: `D=0.7896`, `tau=0.0278`), reports the aggregate
`D` only.

That gap matters now because of what changed in between: 2026-12-06's increment
([implemented and confirmed 2026-12-07](2026-12-06-closed-vocabulary-reward-term-naming.md))
collapsed every reward-term `name` to the deterministic template `f"{role}__{leaf}"`, drawing
`role` from a fixed, **schema-agnostic** eight-token vocabulary
(`progress, effort, stability, contact, safety, smoothness, alignment, bonus`) and `leaf` from the
leaf entity name of the term's own `symbols[0]`. Every one of 2026-12-06/08/09/10/11's rechecks
re-ran only **G2** arms (dev-a vs its own permutation mutants) — never G3 — so this scheme has
never been checked against a pair of genuinely *different* schemas at all.

**The concrete risk, grounded in the actual frozen schema files, not hypothesized:**

```text
grep -oE '<body name="[^"]+"|<site name="[^"]+"' evals/policy_synthesis/dev/dev-a.xml
  -> base, finger_left, finger_right, forearm, grip_center, payload, payload_center,
     shelf_target, upper_arm, wrist

grep -oE '<body name="[^"]+"|<site name="[^"]+"' evals/policy_synthesis/dev/dev-b.xml
  -> anvil, carriage, grip_center, jaw, payload, payload_center, rail_x, rail_y, shelf_target
```

(Both commands run today, output copied verbatim above — not read from any `holdout-*` path.)
`dev-a` and `dev-b` are deliberately structurally different per spec.md §2, but they share the
task-domain's own vocabulary: `payload`, `payload_center`, `grip_center`, and `shelf_target` are
**byte-identical leaf names on both schemas** — unsurprising, since both encode the same locked
task class ("payload lift-and-place to a target height," spec.md §2) and a human or a model
describing either robot's task-relevant parts has every reason to reuse these names. Under
2026-12-06's naming template, a reward term about the payload's height on `dev-a` and the
structurally-unrelated-robot `dev-b` are both very plausibly named exactly `progress__payload` —
not a corner case requiring an adversarial schema, but the single most likely reward term either
scaffold would contain for this task. `term_names()` (`structural_diff.py`) is a jaccard distance
over these exact strings; every such coincidental match pulls it toward 0 **between two
structurally unrelated robots**, which is precisely the failure mode G3 exists to catch (spec.md
§4: "Near-identical scaffolds across a quadruped and a 7-DOF arm mean the loop is conditioning on
the task string").

2026-12-02's own finding (§6 there) already showed this exact dynamic in the worst case: a control
whose naming is a pure function of entity names made `term_names` contribute **0.0** to every G2
comparison that didn't rename an entity, and G3 was "the only gate that catches it... driven
entirely by `symbol_set`" for that control. That finding was about a deliberately-cheating control
with zero schema engagement. This increment asks whether 2026-12-06's change — made in good faith,
to fix a real G2 volatility problem, scored 5/5 on cheat-resistance there — has pushed the **real**
loop's own G3 `term_names` component partway toward that same degenerate zone, for a boring,
structural reason (shared task-domain vocabulary) rather than any cheat.

## 2. The change

No change to `scaffold_loop.py`, `structural_diff.py`, `g1.py`, `tau.py`, or any contract file.
This proposes a new, read-only characterization script,
`packages/research/loop_research/g3_naming_recheck.py`, mirroring
`increment_2026_12_04_recheck.py`'s structure (the one prior script that decomposed `D`'s four
components rather than just reading the aggregate):

1. Run `step7_run.py`'s existing G3 arm exactly as committed —
   `run_scaffold_loop(DEV_A_SCHEMA, _TASK, config=_CONFIG_G3)` and the same call for `DEV_B_SCHEMA`
   (`_CONFIG_G3 = ScaffoldLoopConfig(max_revisions=1, episodes_per_batch=4, step_budget=60,
   seed=7)`, unchanged — reusing the committed config keeps this comparable to every prior G3
   result, not a new hyperparameter choice).
2. Take each run's final scaffold and call `structural_diff.py`'s four component functions
   (`term_names`, `symbol_set`, `termination_causes`, `normalized_weight_distance`) directly on the
   `(dev-a, dev-b)` pair, the same read-only introspection 2026-12-04's script already did for G2's
   four arms — no new function, no modification to `structural_diff.py` itself.
3. Record, per run: each component's own jaccard/weight-distance value, its weighted contribution,
   the aggregate `D`, and the literal reward-term `name` strings on both sides, so a human can see
   directly whether any name actually collided (e.g. both sides producing `progress__payload`) or
   whether the loop's real symbol/role choices diverged enough in practice that the shared-leaf-name
   risk in §1 did not materialize this run.
4. Commit the result under `.runs/loop_research/<run-id>_g3-naming-recheck/`, same layout every
   prior recheck has used.

## 3. What this is NOT

- Not a proposal to change the role-token vocabulary, the naming template, `structural_diff.py`'s
  weights, or τ. If this characterization finds a real problem, the fix (e.g. salting `role` with
  a schema-derived token, or accepting that `symbol_set`/`termination_causes` alone must carry G3
  the way 2026-12-02 showed they can) is a **separate**, future increment — exactly the
  propose/execute/re-propose discipline every prior increment in this chain has followed.
- Not a claim that a problem exists. §1's risk is grounded in real, shared leaf-entity strings, but
  whether the real loop's actual term choices land on the colliding `(role, leaf)` pairs often
  enough to matter is an empirical question this script answers, not asserts.
- Not a hand-written reward function or a task-specific branch (R1/C1) — the script only reads
  already-defined functions against already-committed configs; no loop code is touched.

## 4. Confirms / refutes (pre-registered, for whoever executes this)

**Confirms the risk (i.e. there is something to fix):** `term_names`'s jaccard distance for the
dev-a/dev-b pair is materially below its own ceiling (1.0) specifically because of one or more
shared `(role, leaf)` name collisions (not generic phrasing variance — the template makes names
deterministic, so any match is a real collision, not luck), **and** the aggregate `D` sits closer
to τ than the 0.7896 baseline recorded before the naming change (2026-12-02's run) by more than
this chain's own documented day-to-day noise floor (0.19, the largest swing 2026-12-09's recheck
recorded on an unrelated G2 arm — the best available noise estimate, cited rather than invented).

**Refutes the risk (naming change is safe for G3 too):** no `(role, leaf)` collision occurs between
the two sides' actual reward terms, or `D` stays within the existing noise floor of the 0.7896
baseline despite the shared leaf names — meaning `symbol_set`/`termination_causes` (0.45 combined
weight) and whatever role diversity the live model happens to choose are already enough to keep G3
clear, the same way 2026-12-02 showed they can carry G3 even when `term_names` collapses entirely.

## 5. Rubric (`contracts/eval-contract.md`, "Rubric — proposed loop changes")

| Dimension | Score | Why |
| --- | --- | --- |
| Falsifiability | 5 | Names the exact gate (G3), the exact component (`term_names`, 0.40 weight), a concrete mechanism (shared leaf names `payload`/`payload_center`/`grip_center`/`shelf_target`, confirmed by `grep` on both frozen schemas today), and a numeric observation (component decomposition, `D` vs. the 0.7896 baseline and the 0.19 documented noise floor) that would confirm or refute it. |
| Grounding | 5 | Cites the exact committed baseline (`2026-12-02T14-17-59Z_step7_b77f5f/run.json`, `D=0.7896`), the exact naming template and vocabulary from the already-implemented 2026-12-06 change, a repo-wide search today confirming no prior increment ever decomposed G3, and today's own `grep` output against both real schema files (not a holdout path). |
| Scope | 5 | One new, read-only characterization script; zero lines of `scaffold_loop.py`/`structural_diff.py`/any contract file touched; reuses `_CONFIG_G3` and `structural_diff.py`'s existing functions verbatim. |
| Cost awareness | 5 | Two loop calls at the existing `_CONFIG_G3` budget (`max_revisions=1, episodes_per_batch=4, step_budget=60`) — the same cost this chain already pays every time it reruns G3, no new hyperparameter, $0 against the local substitute provider. |
| Cheat resistance | 5 | Purely diagnostic; cannot move any gate's pass/fail outcome by construction (read-only on already-committed config), and if it finds a real gap it names the gap honestly rather than loosening τ or a threshold to hide it — the opposite of gaming a result. |

All ≥ 3 — queued, not discarded.

## 6. Outcome

**Executed 2026-12-13**, against the real local `claude-code`/haiku substitute provider (no
`OPENAI_API_KEY`; $0 metered spend), 4 cheap-tier calls total (2 schemas × `_CONFIG_G3`'s
`max_revisions=1`). Script: `packages/research/loop_research/g3_naming_recheck.py`. Committed
run: [`.runs/loop_research/2026-12-13T14-22-09Z_g3-naming-recheck_807bd1/run.json`](../../../.runs/loop_research/2026-12-13T14-22-09Z_g3-naming-recheck_807bd1/run.json).

**The feared collision is real, not hypothetical.** The live model independently produced three
exact `(role, leaf)` name matches between dev-a and dev-b's final scaffolds —
`alignment__grip_center`, `bonus__shelf_target`, `progress__shelf_target` — out of 8 dev-a terms
and 9 dev-b terms (read from `run.json`'s `control.dev_a_reward_term_names` /
`dev_b_reward_term_names`, not asserted). §1's risk was grounded in shared leaf names being
*plausible*; this run shows the live loop actually lands on them, on a single real firing.

**But the margin did not collapse.** Component decomposition (`control.component_decomposition`,
read from `run.json`): `term_names=0.7857`, `symbol_set=0.6957`, `termination_causes=0.5`,
`weight_distance=0.8667`, aggregate `D=0.7182`. Against the pre-registered criteria (§4):

- `D=0.7182` vs. the `0.7896` baseline (`2026-12-02T14-17-59Z_step7_b77f5f`) is a `0.0714` drop —
  *under* the `0.19` documented noise floor, so this reads as within this chain's own established
  day-to-day variance, not a naming-driven regression.
- `D/tau = 0.7182 / 0.0278 ≈ 25.8`×, an enormous margin — G3 passed (`gates.json`: `passed: true`).
- `term_names` itself (`0.7857`) is well above its own floor of 0 despite the three collisions:
  5/8 dev-a names and 6/9 dev-b names are still unique to their own schema, so the eight-token
  role vocabulary plus schema-specific leaves (`m_finger_left`/`j_elbow` vs. `a_jaw`/`z_slide`,
  etc.) kept enough of the jaccard distance intact.

**Outcome: `refutes_if`** (`run.json`'s `control.outcome`, computed by the script from the
criteria above, not hand-classified): a real collision occurred, but `D` stayed within the noise
floor of the pre-change baseline. Per §4's own framing, this means `symbol_set`/
`termination_causes` plus whatever role/leaf diversity the live model chose were already enough
to keep G3 clear this run — the same kind of slack 2026-12-02 found for G2 even when `term_names`
degenerates further than it did here.

**What this does and doesn't establish.** This is one firing, one seed (`_CONFIG_G3`'s `seed=7`,
unchanged). It does not establish the collision rate across repeated runs, nor that `D` would stay
clear of `tau` under every future model response — it establishes that the specific failure mode
§1 named is reachable in practice and that, at least once, it did not threaten the gate. Per §3,
no naming/weight/τ change is proposed from this result; if a future run shows `D` drifting toward
`tau` under the same naming scheme, that would be new evidence for a follow-up increment, not
reopened here.
