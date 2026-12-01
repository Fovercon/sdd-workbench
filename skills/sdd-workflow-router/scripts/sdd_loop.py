#!/usr/bin/env python3
"""Check checkpoint gates and invoke one authorized slice worker."""
import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import sys
import time


MAX_WORKER_TIMEOUT = 2_000_000


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def project_path(root, name):
    try:
        project = root.resolve()
        path = (project / name).resolve()
    except RuntimeError as error:
        raise ValueError(f"Unresolvable project path: {name}") from error
    # Python 3.13 removed the symlink-loop check from non-strict Path.resolve().
    if sys.version_info >= (3, 13):
        try:
            path.stat()
        except OSError as error:
            # Windows reports ERROR_CANT_RESOLVE_FILENAME for a symlink loop.
            if error.errno == errno.ELOOP or getattr(error, "winerror", None) == 1921:
                raise ValueError(f"Unresolvable project path: {name}") from error
    if Path(name).is_absolute() or not path.is_relative_to(project):
        raise ValueError(f"Path outside project: {name}")
    return path


def file_hash(root, name):
    return hashlib.sha256(project_path(root, name).read_bytes()).hexdigest()


def artifact_current(root, ref):
    if not isinstance(ref, dict) or not ref.get("path") or not ref.get("sha256"):
        return False
    try:
        return file_hash(root, ref["path"]) == ref["sha256"]
    except (OSError, ValueError):
        return False


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate(state):
    require(type(state["schema"]) is int and state["schema"] == 1, "Unsupported schema")
    for key in ("observed", "change_pending"):
        require(type(state[key]) is bool, f"{key} must be boolean")
    for key in ("conflicts", "pending_decisions", "source_files", "slices"):
        require(isinstance(state[key], list), f"{key} must be a list")
    mission = state["mission"]
    require(bool(mission["intent"] and mission["authorization"]), "Mission needs intent and authorization source")
    for key in ("continuous", "technical_delegation", "maintain_method"):
        require(type(mission[key]) is bool, f"mission.{key} must be boolean")
    delivery = mission["delivery"]
    require(delivery["target"] in {"LOCAL", "PR", "MERGE", "RELEASE", "DEPLOY", "HANDOFF", "ARCHIVE", "CLEANUP"}, "Unknown delivery target")
    require(bool(delivery["destination"]), "Delivery destination required")
    require(type(delivery["authorized"]) is bool, "Delivery authority must be boolean")
    mandatory = state["mandatory"]
    require(isinstance(mandatory, list) and bool(mandatory), "Nonempty acceptance scope required")
    require(all(isinstance(x, str) and x for x in mandatory) and len(set(mandatory)) == len(mandatory), "Invalid acceptance IDs")
    for key in ("steps", "max_steps", "no_progress", "max_no_progress"):
        value = state["budget"][key]
        require(type(value) is int and value >= (1 if key.startswith("max_") else 0), f"Invalid budget {key}")
    require(all(isinstance(x, str) and x for x in state["source_files"]), "Invalid source manifest")
    require(len(set(state["source_files"])) == len(state["source_files"]), "Duplicate source paths")
    for key in ("spec", "plan"):
        ref = state["contracts"][key]
        if ref is not None:
            require(ref["basis"] in ({"USER_APPROVED", "AUTHORIZED_DERIVATION"} if key == "spec" else {"USER_APPROVED", "DELEGATED_TECHNICAL"}), f"Invalid {key} authority")
            require(type(ref["quality_passed"]) is bool and isinstance(ref["sources"], list) and bool(ref["sources"]), f"Missing {key} quality/authority evidence")
    ids = [s["id"] for s in state["slices"]]
    require(all(isinstance(x, str) and x for x in ids) and len(set(ids)) == len(ids), "Invalid slice IDs")
    graph = {}
    for item in state["slices"]:
        require(type(item["done"]) is bool, "Slice done must be boolean")
        deps, acceptance = item["depends_on"], item["acceptance"]
        require(isinstance(deps, list) and all(d in ids for d in deps), "Unknown slice dependency")
        require(isinstance(acceptance, list) and bool(acceptance) and set(acceptance) <= set(mandatory), "Invalid slice acceptance mapping")
        graph[item["id"]] = deps
    visited, active = set(), set()

    def visit(node):
        require(node not in active, "Slice dependency cycle")
        if node in visited:
            return
        active.add(node)
        for dep in graph[node]:
            visit(dep)
        active.remove(node)
        visited.add(node)

    for node in graph:
        visit(node)
    for key in ("verification", "review", "finish"):
        require(state[key] is None or isinstance(state[key], dict), f"Invalid {key} receipt")
    require(isinstance(state["learning"]["changed_assets"], list), "Invalid method manifest")


def identities(state, root):
    contracts = {k: file_hash(root, v["path"]) if v else None for k, v in state["contracts"].items()}
    contract = digest(contracts)
    source = {p: file_hash(root, p) for p in state["source_files"]}
    baseline = source_identity(contract, source)
    delivery = state["mission"]["delivery"]
    return {
        "contract": contract,
        "baseline": baseline,
        "delivery": digest({"baseline": baseline, "target": delivery["target"], "destination": delivery["destination"]}),
        "method": digest({p: file_hash(root, p) for p in state["learning"]["changed_assets"]}),
    }


def source_identity(contract, sources):
    return digest({"contract": contract, "source": sources})


def result(action, reason, **extra):
    return {"action": action, "reason": reason, **extra}


def before_slices(state, root):
    mission = state["mission"]
    if not mission["continuous"]:
        return result("STOP_AUTHORITY", "Continuous execution is not authorized")
    if not state["observed"]:
        return result("RECOVER", "Reconcile checkpoint with actual workspace")
    if state["conflicts"]:
        return result("STOP_CONFLICT", "Resolve overlapping work or conflicting authority")
    if state["pending_decisions"]:
        return result("STOP_DECISION", "A material human decision remains", decisions=state["pending_decisions"])
    if state["change_pending"]:
        return result("CHANGE_IMPACT", "Classify and propagate the change before proceeding")
    for name, action in (("spec", "REQUIREMENTS"), ("plan", "PLAN")):
        ref = state["contracts"][name]
        if ref is None:
            return result(action, f"Missing {name} contract")
        if not artifact_current(root, ref):
            return result("CHANGE_IMPACT", f"Missing or changed {name} contract")
        if not ref["quality_passed"]:
            return result(action, f"{name} quality gate incomplete")
        if name == "plan" and ref["basis"] == "DELEGATED_TECHNICAL" and not mission["technical_delegation"]:
            return result("STOP_DECISION", "Plan choices exceed technical delegation")


def acceptance_complete(state):
    return set().union(*(set(item["acceptance"]) for item in state["slices"])) == set(state["mandatory"])


def closed(item, root, contract):
    receipt = item.get("receipt") or {}
    return item["done"] and receipt.get("contract") == contract and artifact_current(root, receipt.get("report"))


def _route(state, root):
    validate(state)
    stop = before_slices(state, root)
    if stop:
        return stop
    mission = state["mission"]
    ids = identities(state, root)
    slices = state["slices"]
    if not acceptance_complete(state):
        return result("PLAN", "Slices do not cover the entire mandatory scope")
    done = {item["id"] for item in slices if closed(item, root, ids["contract"])}
    # A historical done claim cannot outrun its current prerequisites.
    for item in slices:
        if item["id"] in done and not set(item["depends_on"]) <= done:
            return result("PLAN", "Completed slice has an incomplete prerequisite")
    if len(done) < len(slices):
        ready = next((s for s in slices if s["id"] not in done and set(s["depends_on"]) <= done), None)
        return result("IMPLEMENT", "Complete one dependency-ready slice", slice=ready["id"])
    if not state["source_files"]:
        return result("INSPECT_SCOPE", "Identify relevant source, configuration, tests and assets")
    def current(record, identity):
        return isinstance(record, dict) and record.get("baseline") == identity and artifact_current(root, record.get("report"))
    verification = state["verification"]
    if not current(verification, ids["baseline"]) or type(verification.get("exit_code")) is not int or verification["exit_code"] != 0 or not verification.get("command") or not set(state["mandatory"]) <= set(verification.get("covered", [])):
        return result("VERIFY", "Current whole-scope verification is missing, failing or incomplete")
    review = state["review"]
    if not current(review, ids["baseline"]) or not set(state["mandatory"]) <= set(review.get("covered", [])) or not isinstance(review.get("findings"), list):
        return result("CONVERGE", "Review every acceptance item on the current baseline")
    for finding in review["findings"]:
        require(finding["severity"] in {"BLOCKER", "HIGH", "MEDIUM", "LOW"}, "Unknown finding severity")
        require(finding["status"] in {"OPEN", "CLOSED", "DEFERRED", "ACCEPTED"}, "Unknown finding disposition")
        if finding["status"] != "CLOSED":
            decision = finding.get("decision")
            if finding["status"] in {"ACCEPTED", "DEFERRED"} and current(decision, ids["baseline"]) and decision.get("authority_source") and decision.get("policy_allows") is True:
                continue
            action = finding["route"]
            require(action in {"IMPLEMENT", "PLAN", "REQUIREMENTS", "STOP_DECISION"}, "Unknown repair route")
            return result(action if finding["status"] == "OPEN" else "STOP_DECISION", "Dispose review finding before closure", finding=finding["id"])
    if review.get("outcome") != "CONVERGED":
        return result("CONVERGE", "Convergence decision not established")
    finish = state["finish"]
    if not current(finish, ids["delivery"]) or finish.get("ready") is not True:
        return result("FINISH", "Assess readiness for the exact delivery target")
    if not mission["delivery"]["authorized"]:
        return result("STOP_AUTHORITY", "Delivery prepared; target action still requires authorization")
    receipt = finish.get("receipt")
    if not current(receipt, ids["delivery"]) or receipt.get("verified") is not True:
        return result("DELIVER", "Execute authorized delivery and verify actual result")
    learning = state["learning"]
    if not artifact_current(root, learning.get("record")):
        return result("RETROSPECTIVE", "Record learning or explain why no method change is needed")
    if learning["changed_assets"]:
        if not mission["maintain_method"]:
            return result("STOP_AUTHORITY", "Method changes exceed this mission's maintenance authority")
        regression = learning.get("regression")
        if not current(regression, ids["method"]) or regression.get("passed") is not True:
            return result("METHOD_REGRESSION", "Validate changed method assets before retaining them")
    return result("COMPLETE", "All recorded gates and verified delivery are current", **ids)


def budget_exhausted(state):
    budget = state["budget"]
    return budget["steps"] >= budget["max_steps"] or budget["no_progress"] >= budget["max_no_progress"]


def route(state, root):
    output = _route(state, root)
    if output["action"] != "COMPLETE" and budget_exhausted(state):
        return {"action": "STOP_BUDGET", "reason": "Execution or no-progress budget exhausted", "pending": output}
    return output


def valid_reference(root, ref):
    require(isinstance(ref, dict), "Malformed artifact reference")
    require(isinstance(ref.get("path"), str) and bool(ref["path"]), "Missing artifact path")
    require(isinstance(ref.get("sha256"), str) and re.fullmatch("[0-9a-f]{64}", ref["sha256"]),
            "Invalid artifact fingerprint")
    project_path(root, ref["path"])


def dispatch_closed(item, root, contract):
    receipt = item.get("receipt")
    if receipt is not None:
        require(isinstance(receipt, dict), "Malformed slice receipt")
        if receipt.get("report") is not None:
            valid_reference(root, receipt["report"])
    return closed(item, root, contract)


def missing_closure(item, slices, root, contract):
    pending = list(reversed(item["depends_on"]))
    seen = set()
    while pending:
        dependency = pending.pop()
        if dependency not in seen:
            prior = slices[dependency]
            if not dispatch_closed(prior, root, contract):
                return dependency
            seen.add(dependency)
            pending.extend(reversed(prior["depends_on"]))
    return None


def prerequisite_proof(root, edge, acceptance, contract):
    require(isinstance(edge, dict), "Malformed prerequisite")
    consumed = edge.get("required_acceptance", acceptance)
    require(isinstance(consumed, list) and bool(consumed)
            and all(isinstance(item, str) and item for item in consumed)
            and len(set(consumed)) == len(consumed) and set(consumed) <= set(acceptance),
            "Invalid consumed prerequisite acceptance")
    required = edge.get("required_sources", [])
    require(isinstance(required, list) and all(isinstance(p, str) and p for p in required)
            and len(set(required)) == len(required), "Invalid prerequisite source scope")
    paths = {name: project_path(root, name) for name in required}
    try:
        sources = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in paths.items()}
    except OSError:
        return {"required_sources": required}, "PROOF_REQUIRED"
    if not sources:
        return {"required_sources": required}, "PROOF_REQUIRED"
    identity = {"baseline": source_identity(contract, sources), "sources": sources}
    proof = edge.get("verification")
    if proof is None:
        return identity, "PROOF_REQUIRED"
    require(isinstance(proof, dict), "Malformed prerequisite verification")
    require(type(proof.get("exit_code")) is int, "Invalid prerequisite check exit code")
    covered = proof.get("covered", [])
    require(isinstance(covered, list) and all(isinstance(item, str) for item in covered),
            "Invalid prerequisite acceptance coverage")
    tested = proof.get("sources", {})
    require(isinstance(tested, dict), "Invalid tested source mapping")
    for name, sha in tested.items():
        valid_reference(root, {"path": name, "sha256": sha})
    report = proof.get("report")
    if report is not None:
        valid_reference(root, report)
    command = proof.get("command")
    has_command = ((isinstance(command, str) and command.strip()) or
                   (isinstance(command, list) and command and
                    all(isinstance(arg, str) for arg in command) and command[0].strip()))
    if not has_command or not set(consumed) <= set(covered) or not sources.keys() <= tested.keys() or report is None:
        return identity, "PROOF_REQUIRED"
    if (any(tested[name] != sha for name, sha in sources.items())
            or proof.get("baseline") != source_identity(contract, tested)
            or not artifact_current(root, report)):
        return identity, "PROOF_STALE"
    return identity, None if proof["exit_code"] == 0 else "CHECK_FAILED"


def dispatch(state, root, slice_id, card_path):
    validate(state)
    require(bool(slice_id and card_path), "Dispatch requires --slice and --card")
    project_path(root, card_path)
    slices = {item["id"]: item for item in state["slices"]}
    require(slice_id in slices, f"Unknown requested slice: {slice_id}")
    require(state["contracts"].keys() == {"spec", "plan"}, "Unknown checkpoint contract")
    for ref in state["contracts"].values():
        if ref is not None:
            valid_reference(root, ref)
    item = slices[slice_id]
    reply = {"status": "BLOCKED", "slice": slice_id, "card": {"path": card_path}}
    if budget_exhausted(state):
        return {**reply, "reason": "STOP_BUDGET"}
    stop = before_slices(state, root)
    if stop:
        return {**reply, "reason": stop["action"], "route": stop}
    if not acceptance_complete(state):
        return {**reply, "reason": "PLAN"}
    card = item.get("card")
    if card is None:
        return {**reply, "reason": "CARD_REQUIRED"}
    valid_reference(root, card)
    if card["path"] != card_path or not artifact_current(root, card):
        return {**reply, "reason": "CARD_CHANGED"}
    if "authorized" in card:
        require(type(card["authorized"]) is bool, "Invalid card authority")
    if card.get("authorized") is not True:
        return {**reply, "reason": "STOP_AUTHORITY"}
    # The approved identities above already matched the contract files. Do not
    # read the whole-scope source manifest, which may list future creations.
    contract = digest({name: ref["sha256"] for name, ref in state["contracts"].items()})
    scopes = {}
    reply.update(contract=contract, card={"path": card_path, "sha256": card["sha256"]},
                 prerequisites=scopes)
    if dispatch_closed(item, root, contract):
        return {**reply, "reason": "ALREADY_CLOSED"}
    edges = item.get("prerequisites", {})
    require(isinstance(edges, dict) and edges.keys() <= set(item["depends_on"]),
            "Prerequisite proof refers to an undeclared dependency")
    missing = missing_closure(item, slices, root, contract)
    first_failure = None
    for dependency in item["depends_on"]:
        identity, reason = prerequisite_proof(root, edges.get(dependency, {}),
                                              slices[dependency]["acceptance"], contract)
        scopes[dependency] = identity
        if reason and first_failure is None:
            first_failure = reason, dependency
    if missing is not None:
        return {**reply, "reason": "PROOF_REQUIRED", "dependency": missing}
    if first_failure is not None:
        reason, dependency = first_failure
        return {**reply, "reason": reason, "dependency": dependency}
    return {**reply, "status": "READY"}


def observe_worker_exit(pid):
    return os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)


def worker_timed_out(worker, payload, timeout):
    deadline = time.monotonic() + timeout
    pending = memoryview(payload)
    fd = worker.stdin.fileno()
    os.set_blocking(fd, False)
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_WRITE)
        # Descendants can hold stdin open after the worker has exited.
        while observe_worker_exit(worker.pid) is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            if not selector.select(min(remaining, 0.05)):
                continue
            try:
                written = os.write(fd, pending)
            except BlockingIOError:
                continue
            except BrokenPipeError:
                written = len(pending)
            pending = pending[written:]
            if not pending:
                selector.unregister(fd)
                worker.stdin.close()
    return False


def invoke(packet, root, argv, timeout):
    reply = {"dispatch": packet, "worker_started": False, "worker_exit": None}
    if packet["status"] != "READY":
        return reply, 1 if packet["status"] == "BLOCKED" else 2
    required = ("killpg", "set_blocking", "waitid", "P_PID", "WEXITED", "WNOHANG", "WNOWAIT")
    if os.name != "posix" or any(getattr(os, name, None) is None for name in required):
        reply["error"] = "Worker invocation requires POSIX process groups and non-reaping child lookup"
        return reply, 2
    if signal.getsignal(signal.SIGCHLD) != signal.SIG_DFL:
        reply["error"] = "Worker invocation requires the default SIGCHLD disposition"
        return reply, 2

    interruption = None
    waiting = False

    def interrupt(signum, _frame):
        nonlocal interruption
        if interruption is None:
            interruption = signum
            if waiting:
                raise KeyboardInterrupt

    # Defer an interruption during spawn until the helper owns the new group.
    handlers = {signum: signal.signal(signum, interrupt)
                for signum in (signal.SIGINT, signal.SIGTERM)}
    try:
        try:
            observe_worker_exit(os.getpid())
        except ChildProcessError:
            pass  # The helper has no claim on its own PID as a child.
        payload = json.dumps(packet, separators=(",", ":")).encode("utf-8")
        with subprocess.Popen(argv, cwd=root, stdin=subprocess.PIPE, stdout=sys.stderr,
                              stderr=sys.stderr, start_new_session=True) as worker:
            reply["worker_started"] = True
            try:
                try:
                    waiting = True
                    if interruption is None and worker_timed_out(worker, payload, timeout):
                        reply["timed_out"] = True
                finally:
                    waiting = False
            finally:
                # Retain the leader PID through the group signal, even after exit.
                observe_worker_exit(worker.pid)
                try:
                    os.killpg(worker.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                reply["worker_exit"] = worker.wait()
        return reply, int(reply.get("timed_out", False) or reply["worker_exit"] != 0)
    except (OSError, ValueError) as error:
        reply["error"] = str(error)
        return reply, 2
    finally:
        for signum, previous in handlers.items():
            signal.signal(signum, previous)
        if interruption is not None:
            signal.signal(interruption, signal.SIG_DFL)
            signal.raise_signal(interruption)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("status", "identity", "dispatch", "invoke"))
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--slice")
    parser.add_argument("--card")
    parser.add_argument("--timeout", metavar="SECONDS")
    parser.add_argument("--worker", action="store_true", help="final option, followed by PROGRAM ARG...")
    helper_args = sys.argv[1:]
    worker_args = None
    for index, arg in enumerate(helper_args):
        if arg == "--":
            break
        if arg == "--worker":
            # Preserve literal "--" and all other worker arguments unchanged.
            helper_args, worker_args = helper_args[:index + 1], helper_args[index + 1:]
            break
    args = parser.parse_args(helper_args)
    invoking = args.operation == "invoke"
    checking_card = invoking or args.operation == "dispatch"
    if not checking_card and (args.slice is not None or args.card is not None):
        parser.error("--slice and --card apply only to dispatch and invoke")
    if not invoking and (args.timeout is not None or args.worker):
        parser.error("--timeout and --worker apply only to invoke")
    timeout = None
    try:
        if invoking:
            require(args.timeout is not None, "Invoke requires --timeout")
            timeout = float(args.timeout)
            require(0 < timeout <= MAX_WORKER_TIMEOUT,
                    f"Timeout must be finite, positive, and at most {MAX_WORKER_TIMEOUT:,} seconds")
            require(worker_args and worker_args[0], "Invoke requires --worker PROGRAM ARG...")
        if checking_card:
            raw = args.checkpoint.read_bytes()
            output = dispatch(json.loads(raw), args.root, args.slice, args.card)
            output["checkpoint_sha256"] = hashlib.sha256(raw).hexdigest()
            code = int(output["status"] != "READY")
        else:
            state = json.loads(args.checkpoint.read_text())
            validate(state)
            output = identities(state, args.root) if args.operation == "identity" else route(state, args.root)
            code = 0
    except (KeyError, TypeError, ValueError, OSError, RecursionError) as error:
        output = {"status": "INVALID", "slice": args.slice, "card": {"path": args.card},
                  "reason": str(error)} if checking_card else {
                      "action": "STOP_INVALID_STATE", "reason": str(error),
                  }
        code = 2
    if invoking:
        output, code = invoke(output, args.root, worker_args, timeout)
        print(json.dumps(output, separators=(",", ":")))
    else:
        print(json.dumps(output, ensure_ascii=False, indent=None if code == 2 else 2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
