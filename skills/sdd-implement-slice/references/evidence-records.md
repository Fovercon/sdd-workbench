# Record a check and cite its result

Use the recorder for authorized, non-interactive foreground checks when the
project permits appending them to a Markdown process log. Python 3.10+ is
required. Resolve `scripts/evidence.py` relative to this Skill.

The existing project format, frozen references and current write authority
determine the allowed record location. Reuse an established project capture
that already preserves equivalent evidence. A self-contained receipt retains
its required inline fields even when raw output is stored in an authorized log.
If Python is unavailable or the log format cannot carry these records, use the
existing project workflow with invocation-specific output and tested identities.

## Contents

- [Save the actual check](#save-the-actual-check)
- [Use the generated reference](#use-the-generated-reference)
- [Verify the references actually saved](#verify-the-references-actually-saved)
- [Render a review fragment](#render-a-review-fragment)
- [Check selected record file identities](#check-selected-record-file-identities)
- [Publish and check report facts](#publish-and-check-report-facts)

## Save the actual check

Initialize an authorized log with its title if it does not exist. Select a
new check ID for each real invocation, including setup repairs and later
regressions. Include the actual source, tests and relevant fixtures in
`--source`. An absent source file is recorded as missing.

This capture serves proof-bearing foreground commands, not every search or
file read. Save the observation at the currently authorized project record
location so another session can reopen it from the receipt. After a test
revision, the next run has a new ID and preserves the previous output and
fingerprints. File hashes identify the tested bytes; they
do not preserve recoverable copies of historical source.

The first try of a selected check, including a preview immediately after
writing tests, is captured as it executes. Creating tests and then invoking
`record` in one shell call preserves this boundary without an extra test run.

The recorder executes that command once. For a required chronological trace,
choose that same trace as `--log`; its saved observation carries the command
and result. The slice closure cites the observation.

The following example uses a script path that you replace with the resolved
Skill location and a command selected from the current card.

```sh
python3 /path/to/sdd-implement-slice/scripts/evidence.py record \
  --root . --log trace.md --id s01-red-v1 \
  --source jobs.py --source test_jobs.py --from design/tasks.md \
  --timeout 120 -- python3 -B -m unittest -v test_jobs.RetryContract
```

The recorder appends an ASCII heading and JSONL records to the existing log.
It saves the actual argv, UTC start/end, stdout/stderr, child exit and source
identities. Output stays quoted as data. Stream chunks can be reassembled in
order with `data.encode("utf-8", "surrogateescape")` to recover their bytes.

A successfully saved observation returns `status=RECORDED` and exits 0.
Read `command_exit` for the command's actual outcome. A nonzero child exit
can be valid RED, a setup error or another failure. The returned
`stdout_tail` and `stderr_tail` show up to 4,096 final bytes per
stream. Inspect the saved output for a complete diagnostic and classify
the failure against the contract. `source_changes` identifies files that
changed during the command and require investigation.

Timeout, interruption or recording failure returns an error. An incomplete
entry supplies no successful-check evidence. Retain it and use a new ID for
an authorized later observation. Duplicate IDs are refused. The recorder
coordinates its own writes through a file lock; a replaced log is a conflict.
Command side effects remain subject to the project's existing permissions.

## Use the generated reference

Copy the returned Markdown `link` into the document named by `--from`.
The script computes the URL relative to that document and names an exact,
unique heading. A closure in the log itself can use fragment-only links
with those exact headings. Verify each document after saving its links.

The slice closure records outcome, actual changes, deviations, remaining
limits and Markdown links to these observations. The authorized task status
contains a Markdown link to that closure and any dependency it satisfies.
One real invocation can support several check roles through the same link.
Keep historical cards and their stable locations available after advancing to S02.

## Verify the references actually saved

```sh
python3 /path/to/sdd-implement-slice/scripts/evidence.py verify \
  --root . --document design/tasks.md --summary
```

Run verification on the task table and receipt documents after writing
their references. The command reads the links in that actual document.
It checks local file targets and heading anchors; generated check
anchors also require a complete, consistent record and matching digest.
Single-line links may use code-formatted labels, titles or reference
definitions. Detected unsupported link syntax, including a destination
continued after its opening parenthesis, reports `UNSUPPORTED` and prevents
`VERIFIED`. Use the generated single-line form for evidence citations.
This is a scoped link checker, not a complete Markdown renderer. Code
examples, bare textual pointers and external web links are outside this check.

`--summary` keeps the same status and exit code. `links_checked` counts original
reference results, including diagnostic rows. `history_counts` splits that same
total by history **before** anything is omitted; its counts sum to the total.
Repeated citations count separately. These are reference occurrences, not unique
commands, tests or executions.

`omissions` reports this invocation's actual projections: `LINK_OK.whole_rows`
counts omitted ordinary-link rows. `RECORDED.whole_rows` is zero: every record
reference keeps its target, history and actual command exit, including nonzero
exits. `field_only_references` counts retained record references with source
fields omitted; `fields` names those fields, or is empty when that count is zero.
These are reference occurrences too, not unique executions.

Only `source_changes` and `sources` fields are omitted, when there are no recorded
execution-time changes and all current sources `MATCH`. The record row remains;
all other rows retain full diagnostics. `VERIFIED` does not mean tests passed or
old results are currently applicable. Omit `--summary` for the unchanged full
per-reference output. Neither mode writes files.

For recorded checks, `history=RECORDED` describes a complete historical
observation. The per-file `sources` values `MATCH`, `CHANGED`,
`MISSING` and `UNAVAILABLE` compare the current files with its starting
identity. Keep source changes during execution separate from later drift.
These values support the stage's applicability decision alongside contracts,
environment and any required fresh or independent checks.

Resolve missing or ambiguous targets and incomplete records before relying
on their evidence. Verification reads files and reports findings. Mechanical
reference corrections use the same document-edit authority as the original
update.

## Render a review fragment

```sh
python3 /path/to/sdd-implement-slice/scripts/evidence.py verify \
  --root . --document design/tasks.md --report-from design/review.md
```

`--report-from` prints UTF-8 Markdown to stdout and uses the project-relative
review location as the origin for clickable links. The review may be planned.
The helper creates no files. The input is the existing document named by
`--document`. For records linked from a separate receipt, select that receipt
as the input. Verification follows the links saved in the input document
without recursively searching linked documents.

Each row links the original observation and prints its actual historical child
exit, each declared file's current state against the recorded starting identity,
and any recorded start/end differences. The rows cover the declared paths of
each linked observation. Identical rows for the same linked
observation appear once. Reference and read diagnostics stay visible. Ordinary
links alone produce no check rows. Without `--current`, the exit code describes
the reference check. This output mode is separate from `--summary`.

When authorized, insert the four-column table into the existing
`Verification Evidence` section. The original record carries stdout, stderr
and tested identities.
Retain project-required inline evidence and frozen bytes. The comparisons
apply to the listed paths as read during verification. The reviewer judges
current contract coverage, environment, and any fresh or independent checks
needed for the decision.

## Check selected record file identities

```sh
python3 /path/to/sdd-implement-slice/scripts/evidence.py verify \
  --root . --document design/tasks.md --report-from design/review.md \
  --current auto
```

`--current auto` selects every linked record that meets the checks below. Use
it by itself. To check specific records, repeat `--current` with saved link
targets relative to `--document`. Aliases of the same log and anchor select
one record. Each target must resolve to a generated record already linked in
that document. Selection checks the complete results before formatting.

- `CONFIRMED` (exit 0) means every selected child exited 0, every declared file
  matched its recorded start when read, and no selected record showed a
  start/end identity difference.
- `BLOCKED` (exit 1) reports why a complete selected record cannot support
  that file-identity statement. In auto mode it means no linked records met
  the checks. The selection is empty, and the historical rows stay visible.
- `INVALID` (exit 2) means a reference or selection could not be verified.
  A failed reference check takes precedence over selection results.

JSON modes include `current_selection` with the combined status, selected
targets and their reasons. Markdown keeps the historical rows and adds the
selection result. Promote only the command's own stdout with exit 0 as the
file-identity statement. Keep diagnostics for a blocked or invalid selection.
Historical records can still support a narrower tested behavior after declared
files change. Current contract coverage, environment, and independent proof
remain review decisions.

## Publish and check report facts

For a Markdown report with existing write authority, publish the recorder's
fact table from the saved references in `--document`. Use project-relative
paths and an existing parent directory for the report. The input and report
can be the same file. Keep original evidence citations outside the managed
section in that case. The helper compares filesystem identities and excludes
its previous table when looking up references.

```sh
python3 /path/to/sdd-implement-slice/scripts/evidence.py publish \
  --root . --document design/receipt.md --report-from design/review.md

python3 /path/to/sdd-implement-slice/scripts/evidence.py publish \
  --root . --document design/receipt.md --report-from design/review.md --check
```

The first publish appends the section or fills an existing pair of standalone
`<!-- sdd-evidence-facts:start -->` and `<!-- sdd-evidence-facts:end -->` markers.
Later publishes replace only the table between those markers. The helper
preserves the existing file mode and every byte outside the managed section.
Keep assessment of contract coverage, environment and independence in the
surrounding report. Use `verify` when the project format is frozen or the
task authorizes only reading.

Both commands recompute the saved references and automatic current selection.
`--current auto` is optional. Read the process exit code and JSON result
together.

- Exit 0 reports `PUBLISHED`, or `MATCH` with `--check`. Current selection is
  `CONFIRMED`, and a check requires the saved table to match byte for byte.
- Exit 1 reports `BLOCKED` for current proof gaps or `STALE` when a check
  finds missing or changed facts with otherwise confirmed selection.
- Exit 2 reports `INVALID` for reference, path or report layout errors.

On a completed `--check`, `facts_match` is true when the saved managed table
matches the recomputed table byte for byte and false when it differs or is
missing. This comparison applies to every selection, including `BLOCKED` and
`INVALID`. Errors that prevent a safe comparison omit the field, as do write
operations. Assess selection and coverage separately.

`updated` identifies an actual replacement. An explicit publish can refresh
the negative facts for a blocked or invalid reference check. It refuses
unreadable input, unsafe report paths, record logs, declared sources of linked
records, and damaged markers or markers inside code or raw HTML. An archive
with a generated record heading recognized by `verify` is protected even
when the input cites another log. Source protection includes aliased paths.
If record damage or unsupported link syntax prevents establishing linked
sources, both commands return `INVALID` and leave the report intact.
The helper stages the replacement in the report directory and checks for
changes to the destination before renaming. File identities reflect individual
reads. Each check opens files for reading only.
