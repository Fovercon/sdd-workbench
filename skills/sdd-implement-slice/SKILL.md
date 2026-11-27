---
name: sdd-implement-slice
description: Implement exactly one approved SDD behavior slice from its current execution card, using a verified workspace, an appropriate RED/GREEN or characterization loop, required regression evidence, and explicit upstream routing when contracts fail. Use after Plan approval when one bounded slice is authorized for code and test changes. Do not use to create the Plan, execute an entire backlog, approve contract changes, or decide whole-feature convergence.
---

# SDD Implement Slice

Complete exactly one authorized behavior slice from its current execution card,
with faithful evidence and a reproducible receipt. Spec and Plan remain contracts;
one slice does not establish whole-feature convergence or Finish readiness.

This entry contains the normal execution gates. Consult the relevant sections of
[execution-model.md](references/execution-model.md) when evidence mode, scope,
failure classification or recovery needs more detail. Unresolved meaning or an
unmet gate is a reason to investigate or route, not permission to skip it.

## Authority and working set

Follow applicable `AGENTS.md`/`Agent.md` and scoped rules. Require executable
Spec/Plan baselines, satisfied dependencies, a complete current card and authority
for this slice's implementation. A planning-only card does not grant it. The card
narrows upstream contracts; current code, a ledger or a passing test cannot redefine
them. Do not invent behavior, approve decisions, weaken valid tests or hide failure.

In authorized Router RUN, mission authority may cover successive slice invocations.
Its distinctly recorded `AUTHORIZED_DERIVATION` Spec and `DELEGATED_TECHNICAL` Plan
are valid only under their owning gates, not human approval. Complete one slice and
return to the controller; direct invocation ends after that slice. Preserve reserved
human gates, consequential decisions and uncovered actions.

Load the current card's obligations, acceptance, relevant Plan/ADRs/interfaces and
shared invariants, applicable verification design, task/dependency state, and named code/tests/fixtures. Reuse content
still visible and applicable from the same verified baseline. Expand to primary
contracts when scope or meaning is uncertain. After context loss, reread load-bearing
clauses: matching hashes or a prior summary do not restore meaning or authorization.

## Execute the slice

### 1. Verify the card and workspace

Establish the slice ID, one observable outcome, requirement/proof links, exact stop
condition, excluded later work and authorization. Identify actual contract/card
versions and repository/worktree/branch/head or source anchor, relevant dirty/staged/
untracked changes, and ledger/handoff state. Separate user, prior-slice, current and
unknown changes; preserve them. Reconcile an overlapping or foreign/stale ledger
against actual files. Never reset, stash, overwrite or discard work to make it clean.
Use the project's isolation strategy; no universal worktree/branch requirement.

Check paths, symbols, interfaces, fixtures and commands rather than trusting the
card. A new file needs an authorized creation point, not prior existence. The card
must have bounded work, a faithful test seam, sufficient risk/rollback/proof design
and no unresolved placeholders. A baseline check is useful when it distinguishes a
new regression from an existing failure. A mechanical move may be corrected and
recorded as `MECHANICAL_DEVIATION`; behavior, design, scope or risk changes route
upstream. Do not implement an adjacent feature or later slice as supporting cleanup.

### 2. Establish faithful pre-change evidence

Choose the mode appropriate to the contract; repository TDD rules remain binding.

| Mode | Required evidence before production changes |
|---|---|
| `RED_GREEN` — new behavior/bug | Run a focused check that fails for the missing or defective behavior. Inspect the exercised boundary and underlying output, not just a runner's FAIL label. |
| `CHARACTERIZE_PRESERVE` — refactor | Establish green characterization/golden/differential or contract evidence for approved current behavior; label tolerated defects, then preserve protected semantics. Do not fabricate a failing feature test. |
| `BEFORE_AFTER` — approved mechanical/other oracle | The card states the baseline, exact expected delta, faithful validation and rollback boundary. Visual inspection alone does not replace an available deterministic check. |

For RED, name the production change that would satisfy the obligation. An immediate
pass needs investigation: existing behavior, a weak test or stale baseline/card.
Setup/import/fixture failures, unrelated assertions and mocks bypassing owned behavior
are not behavioral RED. A subprocess assertion wrapping a missing executable is setup
too: establish a runnable invocation seam without the requested behavior, then observe
the behavior fail before implementing it. Preserve wrong attempts and disclose when
valid RED was not established; never reconstruct it by destroying user work.

Capture foreground RED/baseline, GREEN and required regressions from their first
actual execution, including a preview inside a test-writing command. Test creation
and its captured run can share one tool call. Use the project's existing capture
when it preserves complete stdout/stderr, actual argv/cwd/child exit and tested
production/test/relevant fixture identities. Otherwise, when Python 3.10+ and an
appendable Markdown process log are permitted, use `scripts/evidence.py record`
following [evidence records](references/evidence-records.md). Supply actual source
paths before execution and a fresh ID per real invocation, including failed attempts.

Successful recording means saved observation; `command_exit` is the check outcome.
Map receipt roles to actual records. One invocation may satisfy several roles;
an identical later command is another observation, never a replacement for the
original failure. Routine reads/searches need no check record. Preserve project
write limits, frozen records, pinned capture alternatives and required inline/self-contained fields,
including full hashes of unchanged files when required. Use the established evidence
workflow if recorder capture is unavailable or incompatible. `verify` checks saved
links read-only; history completeness and present source applicability are distinct.

### 3. Implement, verify and inspect the bounded change

Make the smallest complete production/test/fixture/configuration/documentation change
for this slice. Preserve authorized interfaces, data meanings, state, compatibility,
error/recovery/security/observability obligations and existing user work. Several
small RED/GREEN cycles are fine; an opaque test covering the whole slice is not a
substitute for faithful evidence. Refactor while focused evidence stays green. Do
not add unrelated formatting, dependencies, speculative abstraction or future work.

Run the card and repository's required checks in proportion to risk: focused evidence,
affected contracts, integration/system/UI/eval, and required real dependencies,
platforms, migration/security/performance or full offline gates. A subset is not full.
Inspect assertions, output, warnings, skips/xfails, partial collection, hangs and side
effects; counts, coverage and exit zero do not prove untested behavior. Record unrun
checks and limits. Historical results do not prove current changes. Do not substitute
weaker mocks, exclude valid tests or rerun until green without explaining instability.

Classify each failure: `SLICE_REGRESSION` (repair current delta),
`PREEXISTING_FAILURE` (establish it on the verified starting baseline, reproducing
when safe/practical; preserve it, since it still blocks a required green gate),
`TEST_OR_FIXTURE_DEFECT` (demonstrate mismatch with contract before correcting),
`ENVIRONMENT_FAILURE` (named unavailable prerequisite, not an implementation failure),
`CONTRACT_DISCOVERY` (stop and route), or `OUT_OF_SCOPE_FINDING` (record consequence
and owner; block if load-bearing). Preserve every original result and later repair.
External/networked/credentialed, destructive, commit/merge/push/publish/deploy or
cleanup actions still need their own covered authority.

### 4. Review, record and return

Review from the card/contract outward: every linked obligation has actual evidence;
the diff is bounded, ownership preserved, required negative/recovery/isolation and
compatibility paths hold, deviations have mechanical or approved authority, and no
secret, project data, uncontrolled dependency or accidental generated state entered
the change. Classify all findings. Use independent review when policy/risk requires
it; label self-review honestly, never as independent convergence.

`SLICE_COMPLETE` requires the one-slice outcome and stop condition, all mandatory
focused/regression evidence passing on the current baseline, reproducible records,
bounded authorized changes and no unresolved load-bearing contract/workspace finding.
Focused GREEN, volume, a commit or one passing suite is insufficient.

Return one receipt using the existing format or
[execution-report-template.md](references/execution-report-template.md). It identifies
outcome/slice/mode/authority and exclusions; Spec/Plan/card and starting workspace;
actual surface/deviations; original RED/baseline and GREEN/refactor/regression records,
exact results, environment and limits; classified findings/unrun checks/risks; and
the stop-condition result plus next action. Preserve reachable original failures and
superseded receipts. Cite the consumed card revision with a real Markdown link to
its retained heading or stable file, resolved from the receipt's location; an inline
code label is not navigation. Hashes identify bytes, not permission or test success.

Update only the authorized task/plan-scoped ledger with current Plan/slice/source
identity, not Plan meaning or approvals. Do not create a commit without authority.
For a long/interrupted slice retain bounded continuation facts and reconcile them
with primary contracts/files on resume. Return after reporting the slice. Recommend
but do not start later slices in direct use; RUN's controller selects the next gate
and continues the authorized mission.

## Outcomes

Return exactly one; preserve missing/failed evidence rather than relabeling it.

| Outcome | Meaning |
|---|---|
| `SLICE_COMPLETE` | Only this slice meets all applicable contract and evidence gates. |
| `NEEDS_SPEC` | Product behavior, scope, acceptance, permission/data meaning, compatibility or recovery is absent/conflicting. |
| `NEEDS_PLAN` | Architecture/ownership/state/interface, migration/rollback, verification or technical design is inadequate. |
| `HUMAN_DECISION_REQUIRED` | Uncovered authority, consequential/sensitive choice, irreversible/external action or risk acceptance needs its owner. |
| `WORKSPACE_RECONCILIATION_REQUIRED` | Overlapping/unowned changes prevent safe execution or closure. |
| `ENVIRONMENT_BLOCKED` | A named required service/tool/OS/credential/resource prevents faithful evidence. |
| `SLICE_INCOMPLETE` | The contract is adequate, but implementation or a mandatory evidence gate remains unfinished/failing. |

Approved contract changes with unknown downstream impact use `sdd-change-impact`
before revisions. A slice outcome grants no whole-feature, merge or release authority.

## References

- Detailed modes, scope classes, RED truth, failure classification and recovery:
  [execution-model.md](references/execution-model.md)
- Durable compact/full receipt: [execution-report-template.md](references/execution-report-template.md)
- Capture and read-only link checks: [evidence-records.md](references/evidence-records.md)
- Maintainer behavior cases: [evals/cases.md](evals/cases.md)
