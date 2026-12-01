import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SKILL = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("sdd_loop", SKILL / "scripts/sdd_loop.py")
loop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(loop)

CAN_OWN_WORKER_GROUP = (os.name == "posix" and hasattr(os, "waitid")
                        and hasattr(os, "WNOWAIT"))


class LoopFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = json.loads((SKILL / "evals/loop-state.example.json").read_text())
        self.state["mission"]["authorization"] = "Test fixture user explicitly authorizes local implementation and technical choices"

    def artifact(self, name, text="recorded evidence"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return {"path": name, "sha256": loop.file_hash(self.root, name)}

    def planned(self):
        for name, basis in (("spec", "AUTHORIZED_DERIVATION"), ("plan", "DELEGATED_TECHNICAL")):
            self.state["contracts"][name] = {**self.artifact(name + ".md"), "basis": basis, "sources": ["explicit fixture request"], "quality_passed": True}
        self.state["source_files"] = ["src.py", "test.py"]
        self.artifact("src.py", "def value(): return 1\n")
        self.artifact("test.py", "assert value() == 1\n")
        self.state["slices"] = [
            {"id": "S1", "depends_on": [], "acceptance": ["AC-1"], "done": False},
            {"id": "S2", "depends_on": ["S1"], "acceptance": ["AC-2"], "done": False},
        ]

    def close_slice(self, index):
        item = self.state["slices"][index]
        item["done"] = True
        item["receipt"] = {"contract": loop.identities(self.state, self.root)["contract"], "report": self.artifact(f"evidence/s{index}.md")}

    def converged(self):
        self.planned()
        self.close_slice(0)
        self.close_slice(1)
        identity = loop.identities(self.state, self.root)
        self.state["verification"] = {"baseline": identity["baseline"], "command": "python3 -m unittest", "exit_code": 0, "covered": ["AC-1", "AC-2"], "report": self.artifact("evidence/verify.md")}
        self.state["review"] = {"baseline": identity["baseline"], "outcome": "CONVERGED", "covered": ["AC-1", "AC-2"], "findings": [], "report": self.artifact("evidence/review.md")}

    def finished(self):
        self.converged()
        identity = loop.identities(self.state, self.root)
        self.state["finish"] = {"baseline": identity["delivery"], "ready": True, "report": self.artifact("evidence/finish.md"), "receipt": {"baseline": identity["delivery"], "verified": True, "report": self.artifact("evidence/delivery.md")}}
        self.state["learning"]["record"] = self.artifact("evidence/learning.md")

    def action(self):
        return loop.route(self.state, self.root)["action"]


class LoopGates(LoopFixture):
    def test_start_routes_requirements_without_inventing_approval(self):
        self.assertEqual(self.action(), "REQUIREMENTS")

    def test_first_and_next_slice_continue_without_new_prompt(self):
        self.planned()
        self.assertEqual(loop.route(self.state, self.root)["slice"], "S1")
        self.close_slice(0)
        result = loop.route(self.state, self.root)
        self.assertEqual((result["action"], result["slice"]), ("IMPLEMENT", "S2"))

    def test_all_slices_do_not_imply_verified_or_converged(self):
        self.planned()
        self.close_slice(0)
        self.close_slice(1)
        self.assertEqual(self.action(), "VERIFY")

    def test_full_local_delivery_closes(self):
        self.finished()
        self.assertEqual(self.action(), "COMPLETE")

    def test_stage_and_delivery_gates_are_distinct(self):
        self.finished()
        self.state["finish"]["receipt"] = None
        self.assertEqual(self.action(), "DELIVER")
        self.state["mission"]["delivery"]["authorized"] = False
        self.assertEqual(self.action(), "STOP_AUTHORITY")

    def test_source_and_test_changes_invalidate_whole_scope_evidence(self):
        for name in ("src.py", "test.py"):
            with self.subTest(name=name):
                self.finished()
                (self.root / name).write_text("changed behavior or oracle")
                self.assertEqual(self.action(), "VERIFY")

    def test_contract_changes_route_impact_not_false_completion(self):
        self.finished()
        (self.root / "spec.md").write_text("different acceptance")
        self.assertEqual(self.action(), "CHANGE_IMPACT")

    def test_receipt_tampering_invalidates_gate(self):
        self.finished()
        (self.root / "evidence/review.md").write_text("modified review")
        self.assertEqual(self.action(), "CONVERGE")

    def test_green_tests_with_missing_acceptance_do_not_close(self):
        self.finished()
        self.state["verification"]["covered"] = ["AC-1"]
        self.assertEqual(self.action(), "VERIFY")

    def test_review_must_cover_every_obligation(self):
        self.finished()
        self.state["review"]["covered"] = ["AC-1"]
        self.assertEqual(self.action(), "CONVERGE")

    def test_findings_route_repairs_even_when_report_claims_converged(self):
        self.finished()
        self.state["review"]["findings"] = [{"id": "F1", "severity": "HIGH", "status": "OPEN", "route": "IMPLEMENT"}]
        self.assertEqual(self.action(), "IMPLEMENT")
        self.state["review"]["findings"][0]["status"] = "ACCEPTED"
        self.assertEqual(self.action(), "STOP_DECISION")

    def test_destination_change_invalidates_finish(self):
        self.finished()
        self.state["mission"]["delivery"]["destination"] = "different destination"
        self.assertEqual(self.action(), "FINISH")

    def test_existing_current_risk_decision_does_not_prompt_again(self):
        self.finished()
        finding = {"id": "F1", "severity": "LOW", "status": "ACCEPTED", "route": "STOP_DECISION", "decision": {"baseline": loop.identities(self.state, self.root)["baseline"], "authority_source": "Explicit fixture human risk decision", "policy_allows": True, "report": self.artifact("evidence/risk.md")}}
        self.state["review"]["findings"] = [finding]
        self.assertEqual(self.action(), "COMPLETE")
        (self.root / "evidence/risk.md").write_text("different decision")
        self.assertEqual(self.action(), "STOP_DECISION")

    def test_business_choice_stops_before_coding(self):
        self.planned()
        self.state["pending_decisions"] = ["What does partial success retain?"]
        self.assertEqual(self.action(), "STOP_DECISION")

    def test_resume_requires_actual_workspace_observation(self):
        self.finished()
        self.state["observed"] = False
        self.assertEqual(self.action(), "RECOVER")

    def test_overlapping_work_blocks_without_reset(self):
        self.finished()
        self.state["conflicts"] = ["unowned changes in src.py"]
        self.assertEqual(self.action(), "STOP_CONFLICT")

    def test_delegation_is_not_self_granted(self):
        self.planned()
        self.state["mission"]["technical_delegation"] = False
        self.assertEqual(self.action(), "STOP_DECISION")

    def test_no_progress_and_step_budgets_bound_work(self):
        for key, value in (("no_progress", 3), ("steps", 40)):
            with self.subTest(key=key):
                self.state["budget"][key] = value
                self.assertEqual(self.action(), "STOP_BUDGET")
                self.state["budget"][key] = 0

    def test_method_changes_require_authority_and_fresh_regression(self):
        self.finished()
        self.state["learning"]["changed_assets"] = ["method.md"]
        self.artifact("method.md", "candidate")
        self.assertEqual(self.action(), "STOP_AUTHORITY")
        self.state["mission"]["maintain_method"] = True
        self.assertEqual(self.action(), "METHOD_REGRESSION")
        self.state["learning"]["regression"] = {"baseline": loop.identities(self.state, self.root)["method"], "passed": True, "report": self.artifact("evidence/regression.md")}
        self.assertEqual(self.action(), "COMPLETE")
        (self.root / "method.md").write_text("new candidate")
        self.assertEqual(self.action(), "METHOD_REGRESSION")

    def test_missing_receipt_cannot_skip_slice(self):
        self.planned()
        self.state["slices"][0]["done"] = True
        self.assertEqual(loop.route(self.state, self.root), {
            "action": "IMPLEMENT", "reason": "Complete one dependency-ready slice", "slice": "S1",
        })

    def test_orphan_acceptance_and_cycles_are_rejected(self):
        self.planned()
        self.state["slices"][1]["acceptance"] = ["AC-1"]
        self.assertEqual(self.action(), "PLAN")
        self.state["slices"][0]["depends_on"] = ["S2"]
        with self.assertRaisesRegex(ValueError, "cycle"):
            self.action()

    def test_unsafe_paths_fail_closed(self):
        self.finished()
        self.state["source_files"] = ["../outside.py"]
        with self.assertRaisesRegex(ValueError, "outside"):
            self.action()

    def test_deleted_source_cannot_reuse_successful_evidence(self):
        self.finished()
        (self.root / "src.py").unlink()
        with self.assertRaises(OSError):
            self.action()

    def test_boolean_schema_is_not_a_valid_version(self):
        self.state["schema"] = True
        with self.assertRaises(ValueError):
            self.action()

    def test_malformed_state_and_string_booleans_fail_closed(self):
        self.state["observed"] = "true"
        with self.assertRaises(ValueError):
            self.action()

    def test_cli_reads_example_and_rejects_missing_fields(self):
        checkpoint = self.root / "loop.json"
        checkpoint.write_text(json.dumps(self.state))
        command = [sys.executable, str(SKILL / "scripts/sdd_loop.py"), "status", str(checkpoint), "--root", str(self.root)]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["action"], "REQUIREMENTS")
        checkpoint.write_text("{}")
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["action"], "STOP_INVALID_STATE")


class DispatchFixture(LoopFixture):
    def setUp(self):
        super().setUp()
        self.planned()
        self.close_slice(0)
        self.item = self.state["slices"][1]
        self.item["card"] = {**self.artifact("tasks.md", "# card-s2-v1"), "authorized": True}
        self.precondition = {"required_sources": ["src.py", "test.py"]}
        self.item["prerequisites"] = {"S1": self.precondition}

    def approve_proof(self, edge=None, acceptance="AC-1"):
        edge = self.precondition if edge is None else edge
        contract = loop.identities(self.state, self.root)["contract"]
        sources = {name: loop.file_hash(self.root, name) for name in edge["required_sources"]}
        proof = {
            "baseline": loop.digest({"contract": contract, "source": sources}),
            "command": "python3 -c \"open('must-not-run', 'w')\"",
            "exit_code": 0,
            "covered": [acceptance],
            "report": self.artifact(f"evidence/{acceptance}-check.md"),
            "sources": sources,
        }
        edge["verification"] = proof
        return proof


class DispatchGate(DispatchFixture):
    def dispatch(self, code, *, card="tasks.md", slice_id="S2"):
        checkpoint = self.root / "loop.json"
        checkpoint.write_text(json.dumps(self.state))
        command = [sys.executable, str(SKILL / "scripts/sdd_loop.py"), "dispatch",
                   str(checkpoint), "--root", str(self.root), "--slice", slice_id, "--card", card]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        reply = json.loads(result.stdout)
        self.assertEqual(reply["status"], {0: "READY", 1: "BLOCKED", 2: "INVALID"}[code])
        self.assertEqual(reply["slice"], slice_id)
        self.assertEqual(reply["card"]["path"], card)
        self.assertFalse((self.root / "must-not-run").exists())
        return reply

    def test_dispatch_requires_current_proof_and_offers_scope_for_authorized_check(self):
        reply = self.dispatch(1)
        self.assertEqual(reply["reason"], "PROOF_REQUIRED")
        proof = self.approve_proof()
        self.assertEqual(reply["prerequisites"]["S1"], {
            "baseline": proof["baseline"], "sources": proof["sources"],
        })
        reply = self.dispatch(0)
        self.assertEqual(reply["checkpoint_sha256"], loop.file_hash(self.root, "loop.json"))
        self.assertEqual(reply["card"]["sha256"], loop.file_hash(self.root, "tasks.md"))
        self.assertEqual(reply["contract"], loop.identities(self.state, self.root)["contract"])

    def test_hard_edge_cannot_be_satisfied_without_closure(self):
        self.approve_proof()
        del self.state["slices"][0]["receipt"]
        self.assertEqual(loop.route(self.state, self.root)["slice"], "S1")
        reply = self.dispatch(1)
        self.assertEqual(reply["reason"], "PROOF_REQUIRED")
        self.assertEqual(reply["dependency"], "S1")

    def test_hard_edge_cannot_skip_unclosed_transitive_prerequisite(self):
        self.approve_proof()
        self.state["mandatory"].append("AC-3")
        self.state["slices"].append({"id": "S3", "acceptance": ["AC-3"],
                                     "depends_on": [], "done": False})
        self.state["slices"][0]["depends_on"] = ["S3"]
        self.assertEqual(self.dispatch(1)["dependency"], "S3")

    def test_prior_record_stays_valid_history_but_changed_source_blocks_dispatch(self):
        proof = self.approve_proof()
        (self.root / "src.py").write_text("def value(): raise NotImplementedError\n")
        self.assertEqual(loop.route(self.state, self.root)["slice"], "S2")
        reply = self.dispatch(1)
        self.assertEqual(reply["reason"], "PROOF_STALE")
        self.assertNotEqual(reply["prerequisites"]["S1"]["sources"], proof["sources"])

    def test_scopes_are_per_dependency(self):
        self.approve_proof()
        self.state["mandatory"].append("AC-3")
        sibling = {"id": "S3", "acceptance": ["AC-3"], "depends_on": [], "done": False}
        self.state["slices"].append(sibling)
        self.close_slice(2)
        self.item["depends_on"].append("S3")
        self.artifact("fixture.json", "{}")
        edge = {"required_sources": ["fixture.json"]}
        self.item["prerequisites"]["S3"] = edge
        self.approve_proof(edge, "AC-3")
        reply = self.dispatch(0)
        self.assertEqual(set(reply["prerequisites"]["S1"]["sources"]), {"src.py", "test.py"})
        self.assertEqual(set(reply["prerequisites"]["S3"]["sources"]), {"fixture.json"})

    def test_independent_card_can_start_without_a_future_source_file(self):
        self.state["slices"][0]["done"] = False
        self.item["depends_on"] = []
        self.item["prerequisites"] = {}
        self.assertEqual(loop.route(self.state, self.root)["slice"], "S1")
        self.state["source_files"].append("future.py")
        self.assertEqual(self.dispatch(0)["prerequisites"], {})

    def test_nonzero_is_not_pass_and_boolean_is_invalid(self):
        proof = self.approve_proof()
        proof["exit_code"] = 1
        self.assertEqual(self.dispatch(1)["reason"], "CHECK_FAILED")
        proof["exit_code"] = False
        self.dispatch(2)

    def test_only_declared_consumed_acceptance_needs_current_proof(self):
        self.state["mandatory"].append("AC-unrelated")
        self.state["slices"][0]["acceptance"].append("AC-unrelated")
        self.precondition["required_acceptance"] = ["AC-1"]
        self.approve_proof()
        self.dispatch(0)
        self.precondition["required_acceptance"] = []
        self.dispatch(2)
        self.precondition["required_acceptance"] = ["AC-2"]
        self.dispatch(2)

    def test_broader_recorded_proof_can_support_its_declared_consumed_scope(self):
        proof = self.approve_proof()
        self.artifact("unrelated.py", "other behavior")
        proof["sources"]["unrelated.py"] = loop.file_hash(self.root, "unrelated.py")
        proof["baseline"] = loop.source_identity(
            loop.identities(self.state, self.root)["contract"], proof["sources"])
        self.dispatch(0)
        (self.root / "unrelated.py").write_text("unrelated later work")
        self.dispatch(0)
        (self.root / "test.py").write_text("changed required oracle")
        self.assertEqual(self.dispatch(1)["reason"], "PROOF_STALE")

    def test_missing_source_scope_or_acceptance_cannot_pass(self):
        proof = self.approve_proof()
        del proof["sources"]["test.py"]
        self.assertEqual(self.dispatch(1)["reason"], "PROOF_REQUIRED")
        proof = self.approve_proof()
        proof["covered"] = ["AC-2"]
        self.assertEqual(self.dispatch(1)["reason"], "PROOF_REQUIRED")
        del self.precondition["required_sources"]
        self.assertEqual(self.dispatch(1)["reason"], "PROOF_REQUIRED")

    def test_unsafe_paths_and_bad_dependency_graph_are_invalid(self):
        proof = self.approve_proof()
        self.dispatch(2, card="../outside")
        self.precondition["required_sources"].append("../outside")
        self.dispatch(2)
        self.precondition["required_sources"].pop()
        for reference in (proof["report"], self.state["contracts"]["spec"]):
            with self.subTest(reference=reference):
                path = reference["path"]
                reference["path"] = "../outside"
                self.dispatch(2)
                reference["path"] = path
        self.item["depends_on"] = ["unknown"]
        self.dispatch(2)
        self.item["depends_on"] = ["S1"]
        self.state["slices"][0]["depends_on"] = ["S2"]
        self.dispatch(2)

    def test_budget_and_missing_authorization_stop_dispatch(self):
        self.approve_proof()
        self.state["budget"]["no_progress"] = self.state["budget"]["max_no_progress"]
        self.assertEqual(self.dispatch(1)["reason"], "STOP_BUDGET")
        self.state["budget"]["no_progress"] = 0
        self.item["card"].pop("authorized")
        self.assertEqual(self.dispatch(1)["reason"], "STOP_AUTHORITY")
        self.item["card"]["authorized"] = True
        self.state["pending_decisions"] = ["owner decision pending"]
        self.assertEqual(self.dispatch(1)["reason"], "STOP_DECISION")

    def test_changed_card_or_contract_blocks_dispatch(self):
        self.approve_proof()
        (self.root / "tasks.md").write_text("# card-s2-v2")
        self.assertEqual(self.dispatch(1)["reason"], "CARD_CHANGED")
        self.item["card"].update(self.artifact("tasks.md"))
        (self.root / "spec.md").write_text("changed approved specification")
        self.assertEqual(self.dispatch(1)["reason"], "CHANGE_IMPACT")

    def test_malformed_receipt_and_report_return_json_invalid(self):
        proof = self.approve_proof()
        self.state["slices"][0]["receipt"] = "broken"
        self.dispatch(2)
        self.close_slice(0)
        proof["report"] = "broken"
        self.dispatch(2)

    def test_symlink_cycle_returns_json_invalid(self):
        try:
            (self.root / "a").symlink_to("b")
            (self.root / "b").symlink_to("a")
        except (OSError, NotImplementedError) as error:
            self.skipTest(str(error))
        self.dispatch(2, card="a")


class InvokeGate(DispatchFixture):
    def setUp(self):
        super().setUp()
        self.checkpoint = self.root / "loop.json"
        self.witness = self.root / "started.jsonl"
        self.artifact("child.py", r"""
import json
from pathlib import Path
import sys
from time import sleep

with Path("started.jsonl").open("a", encoding="utf-8") as witness:
    witness.write(json.dumps({
        "packet": json.load(sys.stdin.buffer),
        "argv": sys.argv[1:],
        "cwd": str(Path.cwd()),
    }) + "\n")
print("child stdout", flush=True)
print("child stderr", file=sys.stderr, flush=True)
if sys.argv[1] == "wait":
    sleep(30)
raise SystemExit(int(sys.argv[1]))
""")

    def command(self, operation="invoke", *, card="tasks.md"):
        return [sys.executable, str(SKILL / "scripts/sdd_loop.py"), operation,
                str(self.checkpoint), "--root", str(self.root),
                "--slice", "S2", "--card", card]

    def invoke(self, code, *, options=None, card="tasks.md"):
        # The file bytes deliberately differ from a canonical JSON serialization.
        raw = (json.dumps(self.state, indent=2) + "\n").encode("utf-8")
        self.checkpoint.write_bytes(raw)
        if options is None:
            options = ["--timeout", "5", "--worker", sys.executable, "child.py", "0"]
        result = subprocess.run(self.command(card=card) + options, capture_output=True,
                                text=True, timeout=8)
        self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        self.assertEqual(len(result.stdout.splitlines()), 1, result.stdout)
        self.assertEqual(self.checkpoint.read_bytes(), raw)
        self.assertFalse((self.root / "must-not-run").exists())
        return result, json.loads(result.stdout)

    def assert_no_worker(self, reply):
        self.assertIs(reply["worker_started"], False)
        self.assertIsNone(reply["worker_exit"])
        self.assertFalse(self.witness.exists())

    @unittest.skipUnless(CAN_OWN_WORKER_GROUP, "requires POSIX process-group ownership")
    def test_ready_invokes_once_with_exact_gate_packet_and_literal_argument_tail(self):
        self.enlarge_packet()
        self.approve_proof()
        argv = ["0", "--root", "different directory", "--timeout", "bad", "--",
                "; > shell-would-write", "路径", ""]
        result, reply = self.invoke(0, options=[
            "--timeout", "5", "--worker", sys.executable, "child.py", *argv,
        ])
        dispatch_result = subprocess.run(self.command("dispatch"), capture_output=True,
                                         text=True, timeout=8)
        self.assertEqual(dispatch_result.returncode, 0, dispatch_result.stderr)
        packet = json.loads(dispatch_result.stdout)
        self.assertEqual(packet["checkpoint_sha256"],
                         hashlib.sha256(self.checkpoint.read_bytes()).hexdigest())
        self.assertEqual(reply["dispatch"], packet)
        entries = self.witness.read_text().splitlines()
        self.assertEqual(len(entries), 1)
        self.assertEqual(json.loads(entries[0]),
                         {"packet": packet, "argv": argv, "cwd": str(self.root.resolve())})
        self.assertIs(reply["worker_started"], True)
        self.assertIs(type(reply["worker_exit"]), int)
        self.assertEqual(reply["worker_exit"], 0)
        self.assertEqual(result.stderr.splitlines(), ["child stdout", "child stderr"])
        self.assertFalse((self.root / "shell-would-write").exists())

    def test_missing_and_stale_prerequisite_proof_prevent_worker_start(self):
        _, reply = self.invoke(1)
        self.assertEqual(reply["dispatch"]["reason"], "PROOF_REQUIRED")
        self.assert_no_worker(reply)
        self.approve_proof()
        (self.root / "src.py").write_text("changed dependency")
        _, reply = self.invoke(1)
        self.assertEqual(reply["dispatch"]["reason"], "PROOF_STALE")
        self.assert_no_worker(reply)

    def test_card_authority_decision_and_budget_blocks_prevent_worker_start(self):
        self.approve_proof()
        _, reply = self.invoke(1, card="other.md")
        self.assertEqual(reply["dispatch"]["reason"], "CARD_CHANGED")
        self.assert_no_worker(reply)
        self.item["card"]["authorized"] = False
        _, reply = self.invoke(1)
        self.assertEqual(reply["dispatch"]["reason"], "STOP_AUTHORITY")
        self.assert_no_worker(reply)
        self.item["card"]["authorized"] = True
        self.state["pending_decisions"] = ["User decision pending"]
        _, reply = self.invoke(1)
        self.assertEqual(reply["dispatch"]["reason"], "STOP_DECISION")
        self.assert_no_worker(reply)
        self.state["pending_decisions"] = []
        self.state["budget"]["steps"] = self.state["budget"]["max_steps"]
        _, reply = self.invoke(1)
        self.assertEqual(reply["dispatch"]["reason"], "STOP_BUDGET")
        self.assert_no_worker(reply)

    def test_invalid_gate_input_prevents_worker_start(self):
        self.approve_proof()
        _, reply = self.invoke(2, card="../outside")
        self.assertEqual(reply["dispatch"]["status"], "INVALID")
        self.assert_no_worker(reply)

    def test_symlink_cycle_and_missing_target_outside_root_prevent_worker_start(self):
        self.approve_proof()
        try:
            (self.root / "cycle").symlink_to("cycle")
            (self.root / "outside").symlink_to(self.root.parent, target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            self.skipTest(str(error))
        for card in ("cycle", "missing/../cycle", "outside/missing-card.md"):
            with self.subTest(card=card):
                _, reply = self.invoke(2, card=card)
                self.assertEqual(reply["dispatch"]["status"], "INVALID")
                self.assert_no_worker(reply)

    def test_missing_or_invalid_invoke_options_prevent_worker_start(self):
        self.approve_proof()
        worker = ["--worker", sys.executable, "child.py", "0"]
        options = ([["--timeout", timeout, *worker]
                    for timeout in ("0", "-1", "nan", "inf", "1e999", "invalid")]
                   + [worker + ["--timeout", "5"], ["--timeout", "5"],
                      ["--timeout", "5", "--worker"], ["--timeout", "5", "--worker", ""]])
        for arguments in options:
            with self.subTest(arguments=arguments):
                _, reply = self.invoke(2, options=arguments)
                self.assertEqual(reply["dispatch"]["status"], "INVALID")
                self.assert_no_worker(reply)

    def test_timeout_above_maximum_is_invalid_before_launch(self):
        self.approve_proof()
        for timeout in ("2000001", str(sys.float_info.max)):
            with self.subTest(timeout=timeout):
                _, reply = self.invoke(2, options=[
                    "--timeout", timeout, "--worker", sys.executable, "child.py", "0",
                ])
                self.assertEqual(reply["dispatch"]["status"], "INVALID")
                self.assert_no_worker(reply)

    def test_read_only_commands_reject_invoke_options(self):
        self.checkpoint.write_text(json.dumps(self.state))
        for operation in ("status", "identity", "dispatch"):
            command = self.command(operation)
            if operation != "dispatch":
                command = command[:-4]
            for options in (["--timeout", "5"], ["--worker", sys.executable, "child.py", "0"]):
                with self.subTest(operation=operation, options=options):
                    result = subprocess.run(command + options, capture_output=True, text=True,
                                            timeout=8)
                    self.assertEqual(result.returncode, 2, result.stdout)
                    self.assertEqual(result.stdout, "")
                    self.assertFalse(self.witness.exists())

    @unittest.skipUnless(CAN_OWN_WORKER_GROUP, "requires POSIX process-group ownership")
    def test_later_independent_slice_can_start_with_future_source_and_maximum_timeout(self):
        self.state["slices"][0]["done"] = False
        self.item["depends_on"] = []
        del self.item["prerequisites"]
        self.state["source_files"].append("future.py")
        _, reply = self.invoke(0, options=[
            "--timeout", "2000000", "--worker", sys.executable, "child.py", "0",
        ])
        self.assertEqual(reply["dispatch"]["prerequisites"], {})
        self.assertIs(reply["worker_started"], True)
        self.assertTrue(self.witness.exists())
        self.assertFalse((self.root / "future.py").exists())

    @unittest.skipUnless(CAN_OWN_WORKER_GROUP, "requires POSIX process-group ownership")
    def test_worker_nonzero_keeps_ready_gate_and_actual_exit(self):
        self.approve_proof()
        _, reply = self.invoke(1, options=[
            "--timeout", "5", "--worker", sys.executable, "child.py", "17",
        ])
        self.assertEqual(reply["dispatch"]["status"], "READY")
        self.assertIs(reply["worker_started"], True)
        self.assertEqual(reply["worker_exit"], 17)
        self.assertTrue(self.witness.exists())

    @unittest.skipUnless(CAN_OWN_WORKER_GROUP, "requires POSIX process-group ownership")
    def test_worker_timeout_reaps_worker_and_fails_invoke(self):
        self.approve_proof()
        result, reply = self.invoke(1, options=[
            "--timeout", "0.8", "--worker", sys.executable, "child.py", "wait",
        ])
        self.assertEqual(reply["dispatch"]["status"], "READY")
        self.assertIs(reply["worker_started"], True)
        self.assertIs(reply["timed_out"], True)
        self.assertIs(type(reply["worker_exit"]), int)
        self.assertNotEqual(reply["worker_exit"], 0)
        self.assertIn("child stdout", result.stderr)
        self.assertTrue(self.witness.exists())

    @unittest.skipUnless(CAN_OWN_WORKER_GROUP, "requires POSIX process-group ownership")
    def test_start_failure_keeps_ready_gate_without_claiming_worker_ran(self):
        self.approve_proof()
        _, reply = self.invoke(2, options=[
            "--timeout", "5", "--worker", str(self.root / "missing-program"),
        ])
        self.assertEqual(reply["dispatch"]["status"], "READY")
        self.assertTrue(reply["error"])
        self.assert_no_worker(reply)

    def test_unsupported_platform_fails_before_worker_launch(self):
        self.approve_proof()
        packet = loop.dispatch(self.state, self.root, "S2", "tasks.md")
        with patch.object(os, "name", "nt"):
            reply, exit_code = loop.invoke(packet, self.root, [sys.executable, "child.py", "0"], 5.0)
        self.assertEqual(exit_code, 2)
        self.assertEqual(reply["dispatch"]["status"], "READY")
        self.assertIn("POSIX", reply["error"])
        self.assert_no_worker(reply)

    @unittest.skipUnless(os.name == "posix", "requires POSIX platform")
    def test_missing_non_reaping_lookup_fails_before_worker_launch(self):
        self.approve_proof()
        packet = loop.dispatch(self.state, self.root, "S2", "tasks.md")
        with patch.object(os, "waitid", None, create=True):
            reply, exit_code = loop.invoke(packet, self.root, [sys.executable, "child.py", "0"], 5.0)
        self.assertEqual(exit_code, 2, reply)
        self.assertEqual(reply["dispatch"]["status"], "READY")
        self.assertIn("non-reaping", reply["error"])
        self.assert_no_worker(reply)

    def enlarge_packet(self):
        predecessor = "prerequisite-" + "S" * (1024 * 1024)
        self.state["slices"][0]["id"] = predecessor
        self.item["depends_on"] = [predecessor]
        self.item["prerequisites"] = {predecessor: self.precondition}

    @unittest.skipUnless(CAN_OWN_WORKER_GROUP, "requires POSIX process-group ownership")
    def test_packet_larger_than_pipe_can_time_out_when_worker_does_not_read(self):
        self.enlarge_packet()
        self.approve_proof()
        self.artifact("idle.py", """
from pathlib import Path
from time import sleep
Path("started.jsonl").touch()
sleep(5)
""")
        _, reply = self.invoke(1, options=[
            "--timeout", "0.8", "--worker", sys.executable, "idle.py",
        ])
        self.assertGreater(len(json.dumps(reply["dispatch"])), 1024 * 1024)
        self.assertTrue(self.witness.exists())
        self.assertIs(reply["timed_out"], True)
        self.assertEqual(reply["worker_exit"], -signal.SIGKILL)

    def invoke_with_descendant(self, mode, expected_exit, timeout="1.5"):
        self.approve_proof()
        self.checkpoint.write_text(json.dumps(self.state))
        self.artifact("descendant.py", """
from pathlib import Path
import sys
from time import monotonic, sleep

print("descendant started", file=sys.stderr, flush=True)
Path("descendant-started").touch()
deadline = monotonic() + 10
while monotonic() < deadline:
    if Path("release-descendant").exists():
        Path("descendant-late-write").touch()
        break
    sleep(0.01)
""")
        self.artifact("parent.py", """
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep

subprocess.Popen([sys.executable, "descendant.py"])
deadline = monotonic() + 10
while not Path("descendant-started").exists():
    if monotonic() >= deadline:
        raise SystemExit(99)
    sleep(0.01)
if sys.argv[1] == "complete":
    raise SystemExit(0)
while not Path("release-descendant").exists() and monotonic() < deadline:
    sleep(0.01)
""")
        started = self.root / "descendant-started"
        release = self.root / "release-descendant"
        late_write = self.root / "descendant-late-write"
        args = self.command() + ["--timeout", timeout, "--worker",
                                 sys.executable, "parent.py", mode]
        with (self.root / "invoke.stdout").open("w+", encoding="utf-8") as output:
            process = subprocess.Popen(args, stdout=output, stderr=subprocess.PIPE, text=True)
            try:
                deadline = time.monotonic() + 4
                while not started.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(started.exists(), "nested worker never started")
                if mode == "interrupt":
                    process.send_signal(signal.SIGTERM)
                exit_code = process.wait(timeout=4)
                try:
                    _, stderr = process.communicate(timeout=1)
                except subprocess.TimeoutExpired:
                    release.touch()
                    process.communicate(timeout=3)
                    self.fail(f"stderr remained open after helper exit; late write={late_write.exists()}")
                release.touch()
                self.assertFalse(late_write.exists())
                self.assertIn("descendant started", stderr)
                output.seek(0)
                stdout = output.read()
                reply = json.loads(stdout) if stdout else {}
                self.assertEqual(exit_code, expected_exit,
                                 f"worker_exit={reply.get('worker_exit')}, timed_out={reply.get('timed_out')}")
                return reply
            finally:
                release.touch()
                if process.poll() is None:
                    process.kill()
                process.communicate(timeout=4)

    @unittest.skipUnless(CAN_OWN_WORKER_GROUP, "requires POSIX process-group ownership")
    def test_completed_worker_cleans_up_descendant_and_releases_inherited_capture(self):
        reply = self.invoke_with_descendant("complete", 0)
        self.assertEqual(reply["worker_exit"], 0)

    @unittest.skipUnless(CAN_OWN_WORKER_GROUP, "requires POSIX process-group ownership")
    def test_completed_worker_with_large_packet_does_not_wait_for_descendant_stdin(self):
        self.enlarge_packet()
        reply = self.invoke_with_descendant("complete", 0)
        self.assertGreater(len(json.dumps(reply["dispatch"])), 1024 * 1024)
        self.assertEqual(reply["worker_exit"], 0)
        self.assertFalse(reply.get("timed_out", False))

    @unittest.skipUnless(CAN_OWN_WORKER_GROUP, "requires POSIX process-group ownership")
    def test_group_cleanup_occurs_while_real_completed_worker_is_still_waitable(self):
        self.approve_proof()
        packet = loop.dispatch(self.state, self.root, "S2", "tasks.md")
        self.artifact("pid.py", """
from pathlib import Path
import os
Path("child.pid").write_text(str(os.getpid()))
""")
        observations = []
        killpg = os.killpg

        def observe_cleanup(group, signum):
            try:
                live_lookup = os.waitid(os.P_PID, group, os.WEXITED | os.WNOHANG | os.WNOWAIT)
            except ChildProcessError:
                observations.append(None)
            else:
                observations.append(live_lookup)
                killpg(group, signum)

        with patch.object(os, "killpg", side_effect=observe_cleanup):
            reply, exit_code = loop.invoke(packet, self.root, [sys.executable, "pid.py"], 5.0)
        self.assertEqual(exit_code, 0, reply)
        self.assertEqual(reply["worker_exit"], 0)
        actual_pid = int((self.root / "child.pid").read_text())
        self.assertEqual(len(observations), 1)
        self.assertIsNotNone(observations[0], "completed worker was reaped before group cleanup")
        self.assertEqual((observations[0].si_pid, observations[0].si_status), (actual_pid, 0))

    @unittest.skipUnless(CAN_OWN_WORKER_GROUP, "requires POSIX process-group ownership")
    def test_ignored_sigchld_does_not_launch_and_autoreap_worker(self):
        self.approve_proof()
        self.checkpoint.write_text(json.dumps(self.state))
        wrapper = ("import runpy, signal, sys\n"
                   "signal.signal(signal.SIGCHLD, signal.SIG_IGN)\n"
                   "sys.argv = sys.argv[1:]\n"
                   "runpy.run_path(sys.argv[0], run_name='__main__')")
        command = [sys.executable, "-c", wrapper, *self.command()[1:],
                   "--timeout", "5", "--worker", sys.executable, "child.py", "0"]
        result = subprocess.run(command, capture_output=True, text=True, timeout=8)
        self.assertEqual(result.returncode, 2, result.stderr or result.stdout)
        reply = json.loads(result.stdout)
        self.assertEqual(reply["dispatch"]["status"], "READY")
        self.assertIn("SIGCHLD", reply["error"])
        self.assert_no_worker(reply)

    @unittest.skipUnless(CAN_OWN_WORKER_GROUP, "requires POSIX process-group ownership")
    def test_timed_out_worker_cleans_up_descendant_and_releases_inherited_capture(self):
        reply = self.invoke_with_descendant("timeout", 1)
        self.assertIs(reply["timed_out"], True)
        self.assertEqual(reply["worker_exit"], -signal.SIGKILL)

    @unittest.skipUnless(CAN_OWN_WORKER_GROUP, "requires POSIX process-group ownership")
    def test_sigterm_cleans_up_descendant_and_releases_inherited_capture(self):
        self.invoke_with_descendant("interrupt", -signal.SIGTERM, timeout="6")


if __name__ == "__main__":
    unittest.main()
