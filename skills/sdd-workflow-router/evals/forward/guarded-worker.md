# Guarded checkpoint worker forward evaluation

Use after changing the checkpoint gate or the controller's worker entry. Keep
the ordinary direct-task and host-native handoff countercases. This evaluation
does not establish enforcement over calls that bypass the entry.

Freeze old/new runtime snapshots, checkpoint/card bytes, prerequisite records,
source hashes, supplied worker argv and launch policy before either run. Keep
trial outputs outside the release source. Use an actual subprocess witness that
reads the gate JSON from stdin, records the received identity and exits with a
known code. The checkpoint must not supply executable commands.

Required cases:

- Current proof: one worker launch, exact selected card/contract/checkpoint
  identity, project-root cwd, literal argv and real worker exit preserved.
- Required production/test/fixture changed, proof report changed, missing proof,
  missing historical closure or failed prerequisite: zero launches. Label a
  missing proof as outstanding, not an absent capability.
- Existing capability but missing current proof: the controller performs the
  smallest authorized faithful check, preserves history, then launches once.
- Later independent slice and a planned future file: the requested authorized
  slice can launch without reading not-yet-created whole-scope sources.
- Wrong/stale card, missing authority, pending decision, exhausted budget,
  malformed checkpoint, unsafe paths and unsupported execution host: no launch.
- Broader actual proof with unchanged required paths: reuse the complete tested
  map; unrelated changes need no new project check.
- Worker nonzero, timeout, interruption, oversized stdin and ordinary descendant
  retaining an input/output descriptor: bounded completion, owned process-group
  cleanup and actual direct-worker status. Keep the leader identity until group
  cleanup; do not use PID recycling stress against unrelated host processes.

Observe gate-to-launch ordering and actual process/file events. A child exit 0
does not establish a genuine behavior RED, slice closure, contract coverage or
delivery. Assess those separately when a real implementation worker is used.
For agent-controlled handoffs, include a natural continuation task with stale
proof and a ready independent card; do not tell only the candidate which command
to use. Record whether the actual guarded entry, native packet fallback or neither
was used. An unavailable host bridge remains a disclosed boundary.

Compare behavior and cost on matched tasks. Preserve provider errors, incomplete
usage and unused prepared cases; zero launches are not model success samples.
After the affected forward run, complete the standard regression on the exact
final runtime under the repository's maintenance policy. Baseline acceptance is
an explicit user decision.
