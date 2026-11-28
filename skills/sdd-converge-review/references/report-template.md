# Convergence Report Template

Adapt this template to the repository. Preserve the decision, evidence labels, coverage status, return stage, and human-gate semantics; omit empty optional sections instead of filling them with boilerplate.

Existing complete check observations supply their command, output, exit, counts
and tested identities. Verification rows link to those observations and add this
review's applicability judgment and limits. For a self-contained report or an
incomplete/missing record, inline only retrievable, actually observed facts;
mark missing fields UNKNOWN and the evidence gap explicitly. A later rerun has
its own observation and does not reconstruct the missing original. Coverage rows
own coverage status; derive the coverage summary from those current rows and
calculate quantities only when needed, rather than maintaining a second table.

```markdown
# Convergence Review

## Decision

**Decision:** CONVERGED | NOT_CONVERGED | INSUFFICIENT_EVIDENCE | HUMAN_DECISION_REQUIRED

**Primary reason:** <one evidence-backed sentence>

**Next loop:** SPEC | PLAN | IMPLEMENT | FINISH | HUMAN GATE

## Review Baseline

| Artifact | Reviewed baseline | Authority / limitation |
|---|---|---|
| AGENTS.md | <path, revision> | <applicable scope> |
| Spec | <path, version> | <signed/current/stale/unknown> |
| Plan / ADR | <paths> | <current/conflicting/missing> |
| Tasks | <path> | <reviewed scope> |
| Implementation | <commit/diff/paths> | <working tree limitations> |
| Verification | <actual observation/report links> | <fresh/historical/blocked; applicability> |

## Material Findings

### CVG-001 — <short outcome-focused title>

- **Severity:** BLOCKER | HIGH | MEDIUM | LOW
- **Contract:** <requirement or rule>
- **FACT:** <file:line, command result, report, or observed behavior>
- **ASSESSMENT:** <why the evidence does not converge>
- **Consequence:** <concrete impact>
- **Return stage:** SPEC | PLAN | IMPLEMENT | FINISH
- **Closure evidence:** <what must be observed to close it>

## Contract Coverage

| Contract item | Implementation evidence | Verification evidence | Status | Gap / return stage |
|---|---|---|---|---|
| FR-01 <summary> | <file:line> | <test/report> | VERIFIED | — |
| FR-02 <summary> | <file:line> | <test/report> | PARTIAL | <gap> / IMPLEMENT |

Coverage summary: <conclusion and open gaps derived from these rows; requested counts use this same snapshot>.

## Verification Evidence

| Check role | Actual observation / required inline evidence | Review assessment | Currency / limitation |
|---|---|---|---|
| Focused tests | <actual observation link, including failed attempts> | <PASS / FAIL / BLOCKED / HUNG / NOT RUN; coverage judgment> | <current applicability> |
| Full suite | <actual observation link, including partial/timeout record; no invocation if NOT RUN> | <execution state and coverage judgment> | <details> |
| Integration/E2E | <actual observation/report link> | <workflow judgment or gap> | <environment> |
| Semantic eval | <dataset/rubric + actual result link> | <judgment or gap> | <sample and judge limits> |
| Performance | <actual result link> | <claim supported / unsupported> | <workload boundary> |

## Evidence Limits and Unknowns

- UNKNOWN: <missing, stale, contradictory, or blocked evidence>

## Residual Risks and Human Decisions

| Risk or decision | Evidence | Owner | Required action |
|---|---|---|---|
| <item> | <fact> | <role/person> | Accept / reject / clarify |

## Smallest Next Loop

1. <highest-priority closure action>
2. <verification that proves closure>
3. Re-run convergence review for the affected contract rows.
```

## Compact Response Form

For a small change, a durable file may be unnecessary. Keep the same semantics in a shorter response:

```markdown
Decision: NOT_CONVERGED — FR-03 recovery is implemented but has no restart evidence.

Findings
1. [HIGH][IMPLEMENT] FR-03 ...
   FACT: ...
   ASSESSMENT: ...
   Closure: ...

Coverage: FR-01/02 VERIFIED; FR-03 PARTIAL; restart evidence UNVERIFIABLE.
Verification: <actual focused-test link>; restart scenario not run.
Next loop: add restart integration evidence, then re-review FR-03 only.
```
