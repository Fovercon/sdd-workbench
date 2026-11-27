# LIGHT planning artifacts

## Contents

- [Plan](#plan)
- [Tasks](#tasks)
- [Current card](#current-card)
- [Placement and handoff](#placement-and-handoff)

Use after selecting LIGHT with the granularity model. The owning Skill's Spec,
authority, risk and consistency gates still apply. Follow a project-required format
when one exists. A local design remains a contract, not a directory listing; material
state, failure, recovery or other complexity still needs its actual design depth.

## Plan

Write a short source/authority header, a boundary-and-choice record and its proof/
review record. Define each fact once and link Spec obligations instead of repeating
the requirements under every heading. Use prose for a clear boundary; a diagram
answers a concrete relationship question rather than filling a view inventory.

```markdown
# <Change> Technical Plan
Status: READY_FOR_DESIGN_REVIEW | NEEDS_DECISION | APPROVED | DELEGATED_TECHNICAL
Mode: LIGHT — <verified risk/uncertainty/dependency rationale>
Spec: <path, exact version/hash, APPROVED or valid RUN derivation basis>
Rules and scope: <applicable constraints, Spec IDs and exclusions>

## Boundary and choice
<Existing behavior reused; changed responsibility, inputs/outputs, interface,
state/invariants and material error/compatibility/recovery behavior; Spec links.>
<Chosen approach, viable alternative, owned implementation/test/maintenance cost,
reason and revisit condition. Identify assumptions, risks and unresolved decisions.>

## Proof and review
<Obligation -> planned faithful check/oracle, baseline/environment, timing/limits.>
<Actual consistency review, decision owner/authority and next action. If approval
is pending, give the exact Plan/version and concrete review question with choices.>
```

Record `DELEGATED_TECHNICAL` only after the required consistency review and within
explicitly delegated choice classes in authorized RUN. A reserved design gate stays
pending. Distinguish it from human approval. Put a required final Plan hash in a
separate receipt/card after writing the Plan, not inside the file hashing itself.
Missing product meaning returns to Spec; unresolved consequential design is not an
executable assumption. Reference already-established material rather than omitting it.

## Tasks

Start with the Plan source: artifact, exact version/hash and its actual approval
or valid RUN `DELEGATED_TECHNICAL` basis (pending when not passed). Record Tasks as
`DRAFT` or, only after the owning Skill's gates pass, `READY_FOR_IMPLEMENTATION`.

Keep a dependency-aware behavior list and only the selected current card. Each row
or bullet carries its ID/outcome, Spec/Plan links, dependencies, touched interfaces/
invariants and verified areas, complete acceptance/proof checks, risk and stop
condition. A signature change, its implementation and negative/compatibility tests
for that behavior stay together. A later slice needs its own observable outcome and
dependency, not a separate layer or a known-green testing task.

Record Spec-to-slice/evidence coverage, including any not-applicable rationale.
Deferred obligations need actual approval, an owner and rationale; an uncovered
requirement stays a gap, not an invented deferral.

Detailed commands/symbols belong in the current card when execution is the next
authorized action or a card was explicitly requested. Otherwise record the blocker
and next planning/review action. Preparing a card never grants implementation rights.

## Current card

Use the actual stable ID/revision as a heading; title and state are body fields.
Record planned checks as plans. An unexecuted slice has no observed GREEN, completion
count or CLOSED evidence. Existing execution evidence is cited with its actual
baseline and limits; it is not predicted from the intended result.

```markdown
### card-s01-v1
Title / state: <actual slice and current state; not an anticipated completion>
Contract: <Spec/Plan exact versions/hashes, proof links and authority sources>
Authorization / exclusions: <planning only or covered implementation; limits>
Objective / stop: <one observable behavior and exact completion evidence>
Preconditions: <dependencies, interfaces and load-bearing assumptions resolved>
Surface: <verified paths/symbols/responsibilities, or authorized creation points>
RED / baseline: <test/observation, exact command, expected reason and evidence mode>
GREEN: <implementation/interface/state constraints; focused command>
Refactor / regression: <allowed cleanup; required commands and real/manual evidence>
Risk / rollback: <actual risks, boundaries and response>
Report: <actual changes, captured results/identities, deviations, limits and next step>
```

No unresolved `TBD` or unbounded “handle errors” is executable. Preserve each
consumed revision. Closing changes body state, not the stable heading. A changed
execution contract gets a new revision with the previous one still retrievable.

## Placement and handoff

Use the actual repository map or user destination. Fresh defaults are
`design/plan.md` and `design/tasks.md`; the Plan owns design, Tasks owns slices/
dependencies and normally the small project's current card. An established separate
card keeps its agreed location. Keep planning/execution receipts in the existing
process record when allowed. Verify the map against written artifacts; correct stale
agent-added pointers only within existing authority, preserving approved/custom rules.

Cite real headings/files with Markdown URLs relative to the citing document.
For example, a receipt in `design/evidence/s02.md` can use:

```markdown
[card-s02-v2](../tasks.md#card-s02-v2)
```

An inline-code ID alone is not navigation. Exact hashes do not grant authority.
Frozen Spec/Plan/card/receipt bytes stay frozen; progress goes in an allowed mutable
record linking the snapshot. Appending to a whole-file-hashed report invalidates its
old identity; use another receipt when that gate requires it. A historical CURRENT
snapshot does not authorize present execution. On resume/drift, recheck primary
contracts, authority and files before reusing a record.

Run the owning Skill's consistency review, then return actual status, mode/rationale,
ready/blocked slices, pending decisions, coverage gaps and next action. Planned tests
are not tests run. The summary points to the durable Plan/Tasks and their review
state rather than replacing them. LIGHT adds no permission, bypass or new artifact.
