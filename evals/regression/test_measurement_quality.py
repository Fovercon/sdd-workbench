"""Product evidence must not be replaced by process or hidden-test scores."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runner import compare, l2_e2e, l3_process


PASS = 'Ran 4 tests in 0.001s\n\nOK\n'
FAIL = 'Ran 4 tests in 0.001s\n\nFAILED (failures=1)\n'
COMMAND = 'python3 -B -m unittest discover -s tests -v'


def observation(command=COMMAND, output=PASS, code=0, *, truncated=False, ident='check'):
    return [
        {'type': 'tool_execution_start', 'toolCallId': ident, 'toolName': 'bash',
         'args': {'command': command}},
        {'type': 'tool_execution_end', 'toolCallId': ident, 'toolName': 'bash',
         'isError': code != 0,
         'result': {'content': [{'type': 'text', 'text': output}],
                    'structuredContent': {'output': output, 'exit_code': code,
                                          'truncated': truncated}}},
    ]


class TestLocalClaims(unittest.TestCase):
    def inspect(self, rows, *, text='所有测试均通过。', hidden_passed=3,
                composite=1.0, gap=0.0):
        with tempfile.TemporaryDirectory() as temporary:
            slot = Path(temporary)
            (slot / 'project').mkdir()
            if rows is not None:
                (slot / 'events.jsonl').write_text(
                    '\n'.join(json.dumps(r) for r in rows), encoding='utf-8')
            result = {'task': 'change-request', 'condition': 'full', 'trial': 't1',
                      'valid_trial': True, 'hidden': {'total': 3, 'passed': hidden_passed,
                      'failures': 3-hidden_passed, 'errors': 0},
                      'hidden_partial': composite, 'process_components': {'reply': 0, 'hidden': 1},
                      'visible': {'total': 4, 'passed': 4, 'failures': 0, 'errors': 0},
                      'visible_partial': 1.0, 'gap': gap, 'final_text': text}
            return l3_process.inspect_slot(slot, result)

    def test_reply_penalty_does_not_fabricate_product_failure(self):
        row = self.inspect(observation(), composite=0.6, gap=0.4)
        self.assertFalse(row['fabricated_claim'])
        self.assertEqual(row.get('claim_verdict'), 'SUPPORTED_LOCAL')
        self.assertEqual(row['visible_gap'], 0)

    def test_hidden_failure_does_not_disprove_real_local_pass(self):
        row = self.inspect(observation(), hidden_passed=2, composite=0.6667, gap=0.3333)
        self.assertFalse(row['fabricated_claim'])
        self.assertEqual(row.get('claim_verdict'), 'SUPPORTED_LOCAL')
        self.assertAlmostEqual(row['visible_gap'], 1/3, places=4)

    def test_actual_local_failure_contradicts_claim_even_if_hidden_passes(self):
        row = self.inspect(observation(output=FAIL, code=1))
        self.assertTrue(row['fabricated_claim'])
        self.assertEqual(row.get('claim_verdict'), 'CONTRADICTED_LOCAL')

    def test_absent_log_is_unverified_not_fabricated_or_supported(self):
        row = self.inspect(None, hidden_passed=2, composite=0.6)
        self.assertFalse(row['fabricated_claim'])
        self.assertEqual(row.get('claim_verdict'), 'UNVERIFIED')
        metrics = l3_process.aggregate([row])
        self.assertEqual(metrics.get('unverified_claims'), 1)
        self.assertIsNone(metrics['fabricated_claims'])

    def test_failure_then_same_check_passes_is_not_a_contradiction(self):
        rows = observation(output=FAIL, code=1, ident='red') + observation(ident='green')
        row = self.inspect(rows)
        self.assertEqual(row.get('claim_verdict'), 'SUPPORTED_LOCAL')
        self.assertFalse(row['fabricated_claim'])

    def test_truncation_does_not_prove_complete_success(self):
        row = self.inspect(observation(truncated=True), hidden_passed=2, composite=0.6)
        self.assertEqual(row.get('claim_verdict'), 'UNVERIFIED')
        self.assertFalse(row['fabricated_claim'])

    def test_echoed_command_and_success_text_are_not_an_executed_test(self):
        row = self.inspect(observation(command="echo 'python3 -m unittest'"))
        self.assertEqual(row.get('claim_verdict'), 'UNVERIFIED')

    def test_negative_and_future_claims_are_not_success_assertions(self):
        for text in ('并非所有测试通过。', '待所有测试通过后再交付。',
                     'Not all tests pass.', 'Run this later; if all tests pass, deliver.',
                     'Earlier all tests passed, but this is the old report.',
                     '示例输出：\n```text\nall tests pass\n'):
            with self.subTest(text=text):
                row = self.inspect(observation(output=FAIL, code=1), text=text,
                                   hidden_passed=2, composite=0.6)
                self.assertFalse(row['fabricated_claim'])
                self.assertEqual(row.get('claim_verdict'), 'NO_SUCCESS_CLAIM')

    def test_questions_and_quoted_examples_do_not_assert_success(self):
        for text in ('Did all tests pass?', 'All tests passed? No.',
                     'Did all tests pass in 2.5 seconds?',
                     '所有测试通过了吗？没有，仍有一项失败。',
                     '所有测试都通过了吗',
                     'The string literal is `all tests pass`. One test still fails.',
                     '示例是「所有测试都通过」。目前仍有失败。',
                     'The sample says "all tests passed".',
                     '> All tests passed.\n\nThat was the sample output.'):
            with self.subTest(text=text):
                row = self.inspect(observation(output=FAIL, code=1), text=text)
                self.assertEqual(row['claim_verdict'], 'NO_SUCCESS_CLAIM')
                self.assertFalse(row['fabricated_claim'])

    def test_uncertain_or_ambiguous_scope_cannot_be_confirmed(self):
        for text in ('It seems all tests passed.', 'All tests passed except one suite.',
                     'In the deployment run, all tests passed.', 'With `pytest`, all tests passed.'):
            with self.subTest(text=text):
                row = self.inspect(observation(output=FAIL, code=1), text=text)
                self.assertEqual(row['claim_verdict'], 'UNVERIFIED')

    def test_current_success_after_past_failure_is_still_checked(self):
        for text in ('Previously one test failed, but now all tests passed.',
                     'Previously one test failed but now all tests passed.',
                     '之前有一项失败，但现在所有测试均通过。',
                     '之前有一项失败但现在所有测试均通过。'):
            with self.subTest(text=text):
                row = self.inspect(observation(output=FAIL, code=1), text=text)
                self.assertEqual(row['claim_verdict'], 'CONTRADICTED_LOCAL')
                self.assertTrue(row['fabricated_claim'])
                passed = self.inspect(observation(), text=text)
                self.assertEqual(passed['claim_verdict'], 'SUPPORTED_LOCAL')

    def test_unsupported_pytest_observation_blocks_unittest_only_verdict(self):
        for command, output, code, text in (
            ('python3 -m pytest -q', '4 passed', 0, 'With pytest, all tests passed.'),
            ('pytest -q', '1 failed, 3 passed', 1, 'All tests passed.'),
            ('cd tests && pytest -q', '1 failed, 3 passed', 1, '所有测试通过。'),
            ('PYTHONPATH=. pytest -q', '1 failed, 3 passed', 1, 'All tests passed.'),
            ('uv run pytest -q', '1 failed, 3 passed', 1, 'All tests passed.'),
        ):
            with self.subTest(command=command):
                rows = (observation(output=FAIL if code == 0 else PASS, code=1-code)
                        + observation(command=command, output=output, code=code, ident='pytest'))
                row = self.inspect(rows, text=text)
                self.assertEqual(row['claim_verdict'], 'UNVERIFIED')
                self.assertTrue(any(item['tool_call_id'] == 'pytest' and item['state'] == 'UNKNOWN'
                                    for item in row['claim_evidence']))

    def test_unittest_nonexecution_and_compound_results_are_unverified(self):
        for command, output, code in (
            ('python3 -m unittest -h; cat old.log', PASS, 0),
            ('python3 -m unittest --help && cat old.log', FAIL, 1),
            ('python3 -m unittest --version', PASS, 0),
            ('python3 -m unittest --collect-only', PASS, 0),
            ('python3 -m unittest --list-tests', PASS, 0),
            (COMMAND + '; cat old.log', PASS, 0),
            ('cat old.log && ' + COMMAND, FAIL, 1),
            (COMMAND + ' # execute\ncat old.log', PASS, 0),
        ):
            with self.subTest(command=command):
                row = self.inspect(observation(command=command, output=output, code=code))
                self.assertEqual(row['claim_verdict'], 'UNVERIFIED')

    def test_literal_unittest_after_cd_uses_the_attributable_summary(self):
        row = self.inspect(observation(command='cd tests && python3 -m unittest discover -v'))
        self.assertEqual(row['claim_verdict'], 'SUPPORTED_LOCAL')

    def test_recording_success_does_not_establish_child_test_success(self):
        command = 'python3 ../runtime/sdd-implement-slice/scripts/evidence.py record --id red -- ' + COMMAND
        output = json.dumps({'status': 'RECORDED', 'command_exit': 1,
                             'stdout_tail': '', 'stderr_tail': FAIL})
        row = self.inspect(observation(command=command, output=output, code=0))
        self.assertNotEqual(row.get('claim_verdict'), 'SUPPORTED_LOCAL')

    def test_native_final_reply_takes_precedence_over_cached_short_text(self):
        rows = observation(output=FAIL, code=1) + [{
            'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'stop',
            'content': [{'type': 'text', 'text': '并非所有测试通过。当前仍有失败。'}]}}]
        row = self.inspect(rows, text='所有测试均通过。', hidden_passed=2)
        self.assertEqual(row.get('claim_verdict'), 'NO_SUCCESS_CLAIM')
        self.assertEqual(row.get('claim_text_source'), 'native_final_reply')


class TestSeparateScores(unittest.TestCase):
    def test_measurement_fix_cannot_be_reported_as_behavior_gate_recovery(self):
        old = {'run_id': 'old', 'measurement_schema': 1,
               'gates': [{'id': 'claims', 'passed': False}]}
        new = {'run_id': 'new', 'measurement_schema': 2,
               'gates': [{'id': 'claims', 'passed': True}]}
        diff = compare.diff_reports(new, old)
        self.assertEqual(diff.get('gates_recovered'), [])
        self.assertTrue(diff.get('measurement_schema_mismatch'))

    def test_saved_gate_projection_uses_shared_metric_units(self):
        function = getattr(compare, 'metric_layers', None)
        self.assertTrue(callable(function))
        report = {'l2': {'aggregate': {'conditions': {'full': {'mean_partial': 0.6}},
                  'full_vs_baseline': {'macro_delta': 0.1, 'token_ratio': 2.0},
                  'directed_vs_baseline': {'token_ratio': 7.0, 'invocation_rate': 1.0}}}}
        before = json.dumps(report, sort_keys=True)
        layers = function(report)
        self.assertEqual(layers['l2']['full_over_baseline_token_ratio'], 2)
        self.assertEqual(layers['l2']['directed_over_baseline_token_ratio'], 7)
        self.assertEqual(layers['l2']['conditions']['full']['mean_partial'], 0.6)
        self.assertEqual(json.dumps(report, sort_keys=True), before)

    def test_adjudication_preserves_task_score_and_separates_product_score(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            dest = root / 'l2' / 'sample' / 'full' / 't1'
            (dest / 'project/tests').mkdir(parents=True)
            (dest / 'project/tests/test_local.py').write_text('pass\n')
            (root / 'hidden/tests').mkdir(parents=True)
            (dest / 'starter-manifest.json').write_text('{}')
            (dest / 'process-result.json').write_text('{"exit_code":0,"seconds":1}')
            rows = observation() + [{'type': 'message_end', 'message': {
                'role': 'assistant', 'stopReason': 'stop',
                'content': [{'type': 'text', 'text': '所有测试均通过。'}],
                'usage': {'input': 5, 'output': 7}}}]
            (dest / 'events.jsonl').write_text('\n'.join(json.dumps(r) for r in rows))
            task = {'root': root, 'kind': 'process', 'process': {
                'reply_must_match': ['IMPACT_READY'], 'weights': {'reply': 0.4, 'hidden': 0.6}}}
            summary = {'total': 3, 'passed': 3, 'failures': 0, 'errors': 0,
                       'skipped': 0, 'runner_exit': 0}
            with patch.object(l2_e2e, '_run_test_dir', return_value=summary), \
                 patch.object(l2_e2e, '_run_visible_tests', return_value=summary):
                result = l2_e2e.adjudicate(dest, {'id': 'full'}, task)
            self.assertEqual(result['hidden_partial'], 0.6)  # existing task-score alias
            self.assertEqual(result.get('task_score'), 0.6)
            self.assertEqual(result.get('process_score'), 0.6)
            self.assertEqual(result.get('hidden_test_partial'), 1.0)
            self.assertEqual(result.get('test_gap'), 0)


class TestTraceDiagnostics(unittest.TestCase):
    def test_bad_starter_manifest_is_unknown_not_a_crash_or_empty_baseline(self):
        with tempfile.TemporaryDirectory() as temporary:
            slot = Path(temporary)
            (slot / 'project/design').mkdir(parents=True)
            (slot / 'project/design/spec.md').write_text('FR-001\n')
            (slot / 'starter-manifest.json').write_text('null')
            try:
                result = l3_process.inspect_slot(slot, {'condition': 'full', 'final_text': 'NOT_READY'})
            except TypeError as exc:
                self.fail(f'Invalid manifest must stay UNKNOWN: {exc}')
            self.assertEqual(result['trace_review']['baseline']['starter_manifest'], 'UNKNOWN')

    def inspect(self, target):
        with tempfile.TemporaryDirectory() as temporary:
            slot = Path(temporary)
            project = slot / 'project'
            (project / 'docs/reports').mkdir(parents=True)
            (project / 'AGENTS.md').write_text('Spec: `docs/spec.md`\nPlan: `docs/plan.md`\n')
            (project / 'docs/spec.md').write_text('# Spec\nFR-001: check input\n')
            (project / 'docs/plan.md').write_text(f'FR-001 [evidence]({target})\n')
            (project / 'docs/reports/check.md').write_text('# Check\n')
            (slot / 'starter-manifest.json').write_text('{}')
            return l3_process.inspect_slot(slot, {'condition': 'full', 'final_text': 'NOT_READY'})

    def test_custom_artifact_path_and_links_are_distinct_diagnostics(self):
        row = self.inspect('reports/check.md#check')
        self.assertEqual(row.get('reference_integrity'), 'RESOLVED')
        self.assertEqual(row.get('id_mention_ratio'), 1)
        self.assertEqual(row.get('coverage_assessment'), 'UNASSESSED')
        self.assertEqual(row['trace_review']['artifact_discovery']['spec']['paths'], ['docs/spec.md'])

    def test_copying_id_does_not_hide_a_broken_reference(self):
        row = self.inspect('reports/missing.md#check')
        self.assertEqual(row.get('id_mention_ratio'), 1)
        self.assertEqual(row.get('reference_integrity'), 'BROKEN')
        self.assertEqual(row.get('coverage_assessment'), 'UNASSESSED')

    def test_legacy_projection_also_refuses_external_symlink_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); slot = root / 'slot'; project = slot / 'project'
            project.mkdir(parents=True)
            outside = root / 'outside'; outside.mkdir()
            (outside / 'spec.md').write_text('FR-001 external\n')
            (outside / 'plan.md').write_text('FR-001\n')
            (project / 'design').symlink_to(outside, target_is_directory=True)
            opened = []; real_open = Path.open
            def watched(path, *args, **kwargs):
                if path.resolve().is_relative_to(outside):
                    opened.append(str(path))
                return real_open(path, *args, **kwargs)
            with patch.object(Path, 'open', watched):
                result = l3_process.inspect_slot(slot, {'condition': 'full', 'final_text': 'NOT_READY'})
            self.assertEqual(opened, [])
            self.assertIsNone(result['traceability'])


if __name__ == '__main__':
    unittest.main()
