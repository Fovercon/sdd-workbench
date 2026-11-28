# Evidence readback implementation plan

**Disposition:** DROP as an optimization. Frozen trial `1ea5589` passed its
deterministic tool tests but the completed natural readback cohort increased
requests64→79 and worsened several task-level outcomes. Restore the pre-round
runtime; retain trial history and original results. Measurement error handling
discovered during the experiment is repaired separately before the final standard.

> **For agentic workers:** Use `executing-plans` for the single tool change and
> independent evaluation/review agents for the frozen candidate. Track steps below.

**Goal:** Retrieve one recorded check without rewriting its JSONL parser or
rerunning the historical command.

**Architecture:** Add read-only `show` to the existing recorder, reusing its safe
path, Markdown anchor and digest validation. Keep record bytes and existing
`record`/`verify` outputs unchanged. No database, cache, new record format or
automatic execution.

**Tech stack:** Existing Python 3.10+ standard library, native unittest and Pi
forward/regression tooling. No dependency or live installation changes.

**Spec:** User's continuing cost-first optimization request and the pre-round
evidence summarized below. Interface details are the maintainer's implementation
choice, not a user-prescribed schema.

## Evidence and scope

Pre-round source: `c6bd4fa`; runtime is the unchanged `4a82241` suite.
In shared control/t2, calls 14–18 (native lines 18552/18725/18865/19143/19409)
repeatedly inspect a stored RED: guessed fields produce empty output or retrieve
the baseline before recovering the intended chunked streams. Five controls have
nine related parser calls across two projects. Router checkpoint identity reads
current files and does not retrieve historical argv/time/streams/fingerprints.

This supports a missing readback capability, not a forecast of 10% full-flow
savings. Previous entry/template compression, Finish timing and verification
reuse prompt trials are excluded. No new approval or evidence gate is added.

## Global constraints

- Work only on `codex/closeout-cost-20261128` in the existing isolated worktree.
- Existing stage boundaries, original-command evidence and exact source identity
  stay intact. `RECORDED` is not a passing check, current applicability or approval.
- An integrity-valid record identifies its bytes; it does not authenticate history
  or restore historical source content.
- Keep `plugin.json` at 0.6.3. Do not push, release, accept a baseline or touch the
  developer's live skill installation in this round.
- Model runs explicitly resolve/use `deepseek/deepseek-flash`; record the actual
  native identity and an unreported backend revision as unknown.

## Review focus

- Nonzero child exit must survive readback while the read command itself succeeds.
- Unsafe paths, duplicate/colliding headings, corrupt or incomplete records fail
  closed; no historical command or write may occur.
- Binary stdout/stderr reconstruct byte-exactly; bounded output identifies omitted
  bytes and never implies the whole stream was returned.
- Current source drift and in-command changes remain distinct from the historical
  before/after hashes. Missing/currently unsafe sources do not erase history.
- Existing record/verify API and serialized records remain compatible.

## Task 1 — Read one existing observation

**Files:**
- Modify `skills/sdd-implement-slice/scripts/evidence.py`.
- Test `tests/test_slice_evidence.py`.
- Explain the operation briefly in `skills/sdd-implement-slice/references/evidence-records.md`
  and its existing main entry/evaluation cases; do not add another guide.

**Interface:**

```sh
python3 /path/to/evidence.py show --root . --log trace.md --id s01-red-v1
```

`--full-output` explicitly requests complete streams. Default keeps at most4096
final bytes per stream. Valid read exits0 even for a failed historical command;
missing, ambiguous, malformed or incomplete observations exit2.

Valid output supplies status `RECORDED`, log/id/anchor, original start/end, cwd,
argv, child `command_exit`, digest, before/after source hashes, in-command
`source_changes`, current source comparison, and stdout/stderr data with
`total_bytes` and `omitted_bytes`. No generated receipt, fresh outcome or authority
claim is inferred. Default and full mode use the same validation.

- [x] Write CLI regression tests first: real failed command and byte streams;
  then tamper/incomplete/ambiguous/unsafe paths, drift and no-write/no-reexecution.
- [x] Run them against the pre-change script; retain the expected missing-command
  failure separately from existing35 passing recorder tests.
- [x] Implement through the existing parser; preserve default record/verify shapes.
- [x] Run the full recorder tests and applicable repository deterministic checks.
- [x] Document one retrieval example and its limits after the tested API exists.

## Task 2 — Frozen behavioral and complete-cost evaluation

- [ ] Freeze exact source, initial inputs, prompts, original cohort IDs, observation
  host and rubric before new model calls. Keep raw artifacts outside the repository.
- [ ] Run five no-guidance control and five candidate natural readback requests
  on the same completed project/records, with ordinary read/bash/write/edit tools
  and equal read-only authority. Do not hint the command or expected answers.
- [ ] Score correct original command/time/exit/source/output retrieval, actual full
  returned bytes versus truncation, valid failure classification, no replay/write,
  and retrieval calls/output/input. Preserve all slots; no retries or replacement.
- [ ] Compare complete FEATURE development to the pre-round suite on matched tasks;
  report historical shared-control limitations if reuse is justified. Source/role/
  card/authority protection and real product delivery remain separate judgments.
- [ ] Run a complete fresh standard profile on the final exact candidate from the
  maintenance checkout with `--suite-ref`; do not pool the previous partial run.

The local capability must work correctly before retention. A measurable retrieval
benefit is distinct from complete-flow savings. All complete-flow token/request/
output/time/client estimates and regressions are reported without choosing a
favorable metric or converting tool calls into model requests. Do not describe
this bounded capability as meeting the prior10% complete-flow gate unless it does.
An incomplete required run remains explicitly open; no accepted baseline changes.

## Task 3 — Independent review and disposition

- [ ] Review source and actual behavioral artifacts independently; remedy important
  defects before final evaluation. A source revision requires fresh affected runs.
- [ ] Record run IDs, observed benefits/regressions and keep/revise/drop decision.
- [ ] Commit the reviewable local development result; preserve all trial history.
