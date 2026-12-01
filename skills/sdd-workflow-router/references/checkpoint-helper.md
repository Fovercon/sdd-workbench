# Checkpoint helper

- [Commands and checkpoint fields](#commands-and-checkpoint-fields)
- [Check one card before dispatch](#check-one-card-before-dispatch)
- [Invoke one authorized worker](#invoke-one-authorized-worker)
- [Current prerequisite proof](#current-prerequisite-proof)

## Commands and checkpoint fields

Use these commands and fields when maintaining an actual checkpoint. For a new
one, the full installation includes [loop-state.example.json](../evals/loop-state.example.json).
In a runtime without examples, use the field table below. Store the checkpoint
in the project's established task or evidence location. Give the checkpoint's
absolute path when calling from another directory. File references inside the
checkpoint resolve relative to `--root`. The helper uses the Python 3 standard library.

```bash
python3 /path/to/sdd-workflow-router/scripts/sdd_loop.py identity /path/to/project/loop.json --root /path/to/project
python3 /path/to/sdd-workflow-router/scripts/sdd_loop.py status /path/to/project/loop.json --root /path/to/project
```

`identity` computes hashes from actual files. After executing and assessing work, the Agent records these identities in receipts. Never update a receipt's baseline without rerunning the relevant work. `status` returns exactly one route or stop; the Agent executes, updates the checkpoint with truthful evidence, then calls it again. `COMPLETE` is a checkpoint consistency result, not independent verification that the descriptions, authorization or semantic claims are true.

Required checkpoint fields:

| Field | Content |
|---|---|
| `schema` | `1` |
| `mission` | Intent; authorization source; `continuous`; `technical_delegation`; `delivery` target/destination/authorized; `maintain_method`. |
| `mandatory` | Nonempty unique engineering acceptance IDs required for convergence. Keep delivery-dependent acceptance in the named Finish target and verify it in the actual delivery receipt; never drop an obligation to pass a gate. The Spec retains the complete chain. |
| `observed`, `conflicts`, `pending_decisions`, `change_pending` | Actual recovery/ownership/decision/impact state. |
| `budget` | `steps`, `max_steps`, `no_progress`, `max_no_progress`; integers, positive limits. |
| `contracts` | `spec` and `plan`, null until created. Each has `path`, `sha256`, `basis`, `sources`, `quality_passed`. Spec basis is `USER_APPROVED` or `AUTHORIZED_DERIVATION`; Plan basis is `USER_APPROVED` or `DELEGATED_TECHNICAL`. |
| `slices` | ID, dependency IDs, linked `acceptance`, `done`, and receipt after closure. Receipt has contract identity and hashed report. |
| `source_files` | Nonempty exact relevant source/configuration/test/dependency/asset manifest before verification. Include generated deliverables when their content matters. Review the manifest against actual diff and project policy. |
| `verification` | Null or baseline, command(s), integer `exit_code`, covered acceptance IDs and hashed report. This aggregates all required checks, not merely a selected passing subset. |
| `review` | Null or baseline, `outcome`, covered IDs, findings and hashed report. Findings have `id`, `severity`, `status`, `route`; unresolved ones route to `IMPLEMENT`, `PLAN` or `REQUIREMENTS`. Use `CLOSED`, or `ACCEPTED`/`DEFERRED` with a current decision receipt: baseline, hashed report, actual `authority_source`, and `policy_allows=true`. Without that evidence the helper stops for a decision. The controller must verify the source and policy, not invent risk acceptance. |
| `finish` | Null or delivery identity, `ready`, hashed report and optional receipt. Receipt has delivery identity, `verified` and hashed result report. LOCAL still needs an actual deliverable receipt. |
| `learning` | Hashed short `record`, `changed_assets` list and regression if assets changed. Regression has method identity, `passed` and hashed report; include old/new results and behavior evaluation limits. |

An artifact reference is `{"path":"evidence/report.md","sha256":"actual sha256"}`. Source identity includes current Spec/Plan hashes and every source-file path/hash. Delivery identity additionally includes the target and destination. Method identity includes all changed method assets. Missing/changed report files invalidate that gate. Historical slice reports remain valid process records as source evolves, but their contract identity must still match; final whole-scope checks are current.

The helper deliberately fails closed on malformed checkpoints, cycles, unknown dependencies and unsafe paths. It cannot discover an omitted file, omitted requirement, fabricated report, secretly weakened test or false authorization. The controller and reviewer must audit those claims. Do not add a mandatory JSON ledger to a trivial task when an existing task record suffices; apply the same invariants directly.

## Check one card before dispatch

Use `dispatch` for read-only inspection of an authorized card in a
checkpoint-backed RUN. Pass its exact slice ID and project-relative path.

```bash
python3 /path/to/sdd-workflow-router/scripts/sdd_loop.py dispatch /path/to/project/loop.json --root /path/to/project --slice S02 --card design/tasks.md
```

The output contains the requested slice and card. Exit 0 means `READY`. Exit 1
means `BLOCKED` and gives the reason. Exit 2 means `INVALID`. A `READY` result
includes the checkpoint file hash, current card hash, contract identity, and the
hashes and baseline identity for each declared prerequisite. Recheck after a
change to any of those inputs before using the result. `status` still selects
the first dependency-ready slice for general routing. `dispatch` checks the
named card, including a later independent slice, and does not dispatch workers,
execute project commands, or write files.

An example entry in `slices` for a card with one declared prerequisite. Replace
the angle-bracket values with the actual hashes and identity.

```json
{
  "id": "S02",
  "depends_on": ["S01"],
  "acceptance": ["AC-2"],
  "done": false,
  "card": {"path": "design/tasks.md", "sha256": "<card file hash>", "authorized": true},
  "prerequisites": {
    "S01": {
      "required_sources": ["registry.py", "tests/test_registry.py"],
      "required_acceptance": ["AC-1"],
      "verification": {
        "baseline": "<scoped baseline identity>",
        "command": "python3 -B -m unittest discover -s tests -p test_registry.py",
        "exit_code": 0,
        "covered": ["AC-1"],
        "report": {"path": "evidence/registry-check.md", "sha256": "<report file hash>"},
        "sources": {
          "registry.py": "<tested registry.py hash>",
          "tests/test_registry.py": "<tested test_registry.py hash>"
        }
      }
    }
  }
}
```

## Invoke one authorized worker

Use `invoke` in a checkpoint-backed RUN with a callable worker and POSIX
process-group support, non-reaping `waitid` lookup, and the default
`SIGCHLD` disposition. Supply the worker program and arguments from the
current controller's authorization. Place `--worker` last among the helper
options. Every following argument belongs to the worker. Give `--timeout`
a finite positive number of seconds up to 2,000,000. An out-of-range value
returns `INVALID` and exit 2 before launch.

```bash
python3 /path/to/sdd-workflow-router/scripts/sdd_loop.py invoke /path/to/project/loop.json --root /path/to/project --slice S02 --card design/tasks.md --timeout 120 --worker /path/to/authorized-worker
```

On `READY`, the helper launches the worker once with the project root as its
working directory and a new POSIX session and process group. The worker
receives the full dispatch packet as UTF-8 JSON on stdin, including the SHA-256
of the exact checkpoint bytes examined for that launch. Read stdin through
EOF. Both worker output streams go to the helper's stderr. The helper writes
one compact JSON result to stdout.

The worker should wait for its required work before exiting. The helper
checks whether the direct worker has exited while delivering the packet,
even if a descendant still holds stdin open. On completion, timeout, SIGINT,
or SIGTERM, the helper signals the owned group before reaping the direct
worker. Signal interruption exits with the original signal after cleanup.
The ownership boundary is the new process group. Detached groups and
sessions are managed by their respective owners.

| Result field | Meaning |
|---|---|
| `dispatch` | Packet for this invocation's gate decision. |
| `worker_started` | Whether the helper started the worker process. |
| `worker_exit` | The worker's actual process exit code, or `null` when it did not start. A signal exit on POSIX is negative. |
| `timed_out` | Present and `true` when the worker exceeded its deadline. The helper kills the owned group and reaps the direct worker. |
| `error` | Diagnostic when the helper could not run the worker after a `READY` decision. |

Exit 0 means the gate was ready and the worker exited 0 within the invocation.
Exit 1 means the gate blocked, the worker exited nonzero, or the worker timed
out. Exit 2 means invalid input or launch failure, including a ready gate
in an environment without the required process-group and child-lookup
support. Argument syntax errors use the CLI usage diagnostic on stderr.

The gate covers launches through this entry point. When the worker is only
available through a native interface or `invoke` is unavailable on the host,
use the read-only `dispatch` packet for the handoff and account for the
separate launch in the controller. Assess the actual result and record slice
closure only when its obligations are met. Checkpoint updates remain the
controller's responsibility.

## Current prerequisite proof

The controller confirms the card is current and records actual implementation
authorization in `card.authorized`. Existing mission authorization covering this
card suffices; this field records that authority. For each direct dependency, include the
production, test and fixture paths relevant to the capability consumed by this
card in `required_sources`. Keep each dependency's scope separate. An independent
slice can omit `prerequisites` or use an empty object. The card's planned new
files do not belong in a prerequisite's source scope.

Use `required_acceptance` for the nonempty subset of that predecessor's acceptance
actually consumed by this card. Omission conservatively requires its full acceptance
scope. This selects the current proof obligation; the hard dependency still needs
its original complete closure. Do not invent coverage IDs to satisfy the gate.

Declared dependencies still require their own closed slices under the current
contract, including transitive prerequisites. For a dependent card, record the
actual check and its authorization as usual. Each verification object uses
the `verification` fields above. Its actual tested `sources` must include the
required scope; a broader passing check can be reused without discarding its
extra tested identities. Its `baseline` binds the contract identity and that
complete tested source map. Only the card's required paths are compared with
current files; the controller must ensure this scope includes all load-bearing
production, test and fixture dependencies. The
result includes the current baseline and source map when these can be computed,
including when an applicable verification is missing.
Reuse current applicable evidence. When it is absent, use the smallest
authorized verification that covers the required acceptance. Keep historical
receipts intact and record closure only when its own obligations are met.

A missing report means proof is outstanding. A failed command establishes its
recorded outcome and still requires diagnosis. The helper checks the declared
evidence against the files and exit data. The controller verifies that the
checks actually ran, meaningfully exercised the approved behavior, and were
authorized. A `READY` result covers this dispatch decision and grants no new
permission.
