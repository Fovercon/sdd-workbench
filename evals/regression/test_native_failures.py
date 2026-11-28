"""Native Pi error placeholders, recovery and downstream validity."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runner import events, l1_trigger, l2_e2e, l3_process


def native_message(text='Preparing', stop='toolUse', **overrides):
    return {'role': 'assistant', 'provider': 'deepseek', 'model': 'deepseek-flash',
            'api': 'openai-completions', 'content': [{'type': 'text', 'text': text}],
            'usage': {'input': 11, 'output': 7, 'cacheRead': 3, 'cacheWrite': 2,
                      'totalTokens': 23}, 'responseId': 'reported-request',
            'stopReason': stop, **overrides}


def error_message():
    # Same shape as C2 line18652; these zeros are SDK placeholders, not provider billing.
    return native_message('', 'error', content=[], responseId=None,
                          errorMessage='Connection error.',
                          usage={'input': 0, 'output': 0, 'cacheRead': 0,
                                 'cacheWrite': 0, 'totalTokens': 0,
                                 'cost': {'input': 0, 'output': 0, 'cacheRead': 0,
                                          'cacheWrite': 0, 'total': 0}})


def failure_rows(recovered=False):
    rows = [{'type': 'agent_start'}]
    for message in [native_message(), error_message()]:
        rows += [{'type': 'turn_start'}, {'type': 'message_end', 'message': message},
                 {'type': 'turn_end', 'message': message}]
    rows += [{'type': 'agent_end', 'willRetry': recovered}]
    if recovered:
        message = native_message('SLICE_COMPLETE', 'stop', responseId='recovered-request',
                                 usage={'input': 17, 'output': 5, 'cacheRead': 2,
                                        'cacheWrite': 0, 'totalTokens': 24})
        rows += [{'type': 'auto_retry_start', 'attempt': 1, 'maxAttempts': 3,
                  'delayMs': 2000, 'errorMessage': 'Connection error.'},
                 {'type': 'agent_start'}, {'type': 'turn_start'},
                 {'type': 'message_end', 'message': message},
                 {'type': 'turn_end', 'message': message},
                 {'type': 'auto_retry_end', 'success': True, 'attempt': 1},
                 {'type': 'agent_end'}]
    return rows + [{'type': 'agent_settled', 'aborted': False}]


class TestNativeFailures(unittest.TestCase):
    def parse(self, rows):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / 'events.jsonl'
            p.write_text('\n'.join(json.dumps(r) for r in rows))
            return events.parse(p)

    def test_zero_error_placeholder_is_unknown_not_free_complete_usage(self):
        parsed = self.parse(failure_rows())
        usage = parsed['usage']
        self.assertFalse(usage['complete'])
        self.assertEqual(usage['usage_events'], 1)
        self.assertEqual(usage.get('unknown_error_attempts'), 1)
        self.assertEqual((usage['input'], usage['output'], usage['cache_read'], usage['cache_write']),
                         (11, 7, 3, 2))
        self.assertEqual(usage['unclassified_usage_events'], 1)

    def test_terminal_native_error_is_invalid_despite_cli_zero_and_earlier_text(self):
        parsed = self.parse(failure_rows())
        self.assertFalse(l1_trigger.trial_valid(0, parsed))
        self.assertEqual(parsed.get('native_status', {}).get('status'), 'error')
        self.assertEqual(len(parsed['native_status']['errors']), 1)

    def test_recovery_keeps_quality_valid_and_cost_unknown_without_mirror_duplicates(self):
        parsed = self.parse(failure_rows(recovered=True))
        self.assertTrue(l1_trigger.trial_valid(0, parsed))
        self.assertEqual(parsed['final_text'], 'SLICE_COMPLETE')
        self.assertEqual(parsed.get('native_status', {}).get('status'), 'recovered')
        self.assertEqual(len(parsed['native_status']['errors']), 1)
        self.assertEqual(len(parsed['native_status']['retry_events']), 2)
        usage = parsed['usage']
        self.assertFalse(usage['complete'])
        self.assertEqual((usage['usage_events'], usage.get('unknown_error_attempts')), (2, 1))
        self.assertEqual((usage['input'], usage['output'], usage['cache_read'], usage['cache_write']),
                         (28, 12, 5, 2))

    def test_error_with_reported_nonzero_provider_usage_retains_known_subtotal(self):
        message = native_message('partial', 'error', errorMessage='Provider interrupted')
        parsed = self.parse([{'type': 'message_end', 'message': message},
                             {'type': 'turn_end', 'message': message}])
        self.assertEqual(parsed['usage']['input'], 11)
        self.assertEqual(parsed['usage'].get('unknown_error_attempts'), 1)
        self.assertFalse(parsed['usage']['complete'])
        self.assertFalse(l1_trigger.trial_valid(0, parsed))

    def test_error_legacy_zero_mirror_cannot_clear_unknown_cost_after_recovery(self):
        rows = failure_rows(recovered=True)
        for index, row in enumerate(rows):
            if row['type'] == 'turn_end' and row.get('message', {}).get('stopReason') == 'error':
                rows[index] = {'type': 'turn_end', 'usage': row['message']['usage']}
        parsed = self.parse(rows)
        self.assertEqual(parsed['native_status']['status'], 'recovered')
        self.assertTrue(l1_trigger.trial_valid(0, parsed))
        self.assertFalse(parsed['usage']['complete'])
        self.assertEqual(parsed['usage']['unknown_error_attempts'], 1)
        self.assertEqual((parsed['usage']['input'], parsed['usage']['output'],
                          parsed['usage']['cache_read'], parsed['usage']['cache_write']),
                         (28, 12, 5, 2))

    def test_unidentified_partial_error_keeps_reported_subtotal_but_not_complete_cost(self):
        message = native_message('', 'error', responseId=None,
                                 usage={'input': 4, 'output': 2, 'cacheRead': 0, 'cacheWrite': 0})
        parsed = self.parse([{'type': 'message_end', 'message': message},
                             {'type': 'turn_end', 'message': message}])
        self.assertEqual((parsed['usage']['input'], parsed['usage']['output']), (4, 2))
        self.assertFalse(parsed['usage']['complete'])
        self.assertEqual(parsed['usage']['unknown_error_attempts'], 1)

    def test_successful_zero_usage_is_not_the_error_placeholder_case(self):
        message = native_message('No work', 'stop', usage={'input': 0, 'output': 0})
        parsed = self.parse([{'type': 'message_end', 'message': message}])
        self.assertTrue(parsed['usage']['complete'])
        self.assertTrue(l1_trigger.trial_valid(0, parsed))

    def test_recovered_unknown_usage_propagates_to_null_condition_cost(self):
        usage = self.parse(failure_rows(recovered=True))['usage']
        row = {'task': 'diagnostic', 'condition': 'full', 'trial': 't1',
               'hidden_partial': 1.0, 'usage': usage, 'seconds': 1,
               'fired_skills': [], 'gap': None, 'valid_trial': True}
        metric = l2_e2e.aggregate([row], [{'id': 'full'}])['conditions']['full']
        self.assertIsNone(metric['tokens_mean'])
        self.assertEqual(metric['full_pass_runs'], 1)


class TestNativeDownstream(unittest.TestCase):
    def test_incomplete_measurement_does_not_receive_all_clear_hint(self):
        from runner import reporting
        hints = reporting.optimization_hints({'l1': {'aggregate': {'n_invalid': 1}},
             'l2': {'aggregate': {'conditions': {'full': {'n_runs': 1,
                    'usage_complete_runs': 0, 'mean_partial': 0}}}}})
        self.assertNotIn('各层均未见明显短板', '\n'.join(hints))
        self.assertTrue(any('无效' in h for h in hints))
        self.assertTrue(any('用量' in h for h in hints))

    def test_l1_invalid_keeps_slot_and_exposes_only_diagnostic_subset_rates(self):
        case = {'id': 'one', 'expect': {'trigger': ['sdd-workflow-router']}}
        good = {**l1_trigger.score(case, ['sdd-workflow-router'], 'NEXT_STEP_READY'),
                'valid_trial': True}
        failed = {**good, 'valid_trial': False}
        result = l1_trigger.aggregate([good, failed])
        self.assertEqual((result['n_cases'], result['n_invalid']), (2, 1))
        self.assertIsNone(result['router_recall'])
        self.assertIsNone(result['enum_discipline'])
        self.assertEqual(result.get('valid_subset_diagnostics', {}).get('router_recall'), 1)

    def test_l2_adjudication_retains_raw_process_score_on_terminal_error(self):
        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory) / 'l2' / 'sample' / 'full' / 't1'
            (dest / 'project').mkdir(parents=True)
            (dest / 'runtime').mkdir()
            (dest / 'starter-manifest.json').write_text('{}')
            (dest / 'events.jsonl').write_text('\n'.join(json.dumps(r) for r in failure_rows()))
            (dest / 'process-result.json').write_text('{"exit_code":0,"seconds":1}')
            task = {'root': Path(directory), 'kind': 'process',
                    'process': {'reply_must_match': ['Preparing']}}
            result = l2_e2e.adjudicate(dest, {'id': 'full'}, task)
            self.assertEqual(result['hidden_partial'], 1.0)
            self.assertFalse(result.get('valid_trial', True))
            self.assertEqual(result.get('native_status', {}).get('status'), 'error')
            metrics = l2_e2e.aggregate([result], [{'id': 'full'}])['conditions']['full']
            self.assertEqual(metrics['n_runs'], 1)
            self.assertEqual(metrics['mean_partial'], 0)
            self.assertEqual(metrics.get('raw_mean_partial'), 1)
            self.assertEqual(metrics['full_pass_runs'], 0)
            self.assertIsNone(metrics['tokens_mean'])

    def test_l3_incomplete_trials_cannot_pass_by_omitting_invalid_slots(self):
        with tempfile.TemporaryDirectory() as directory:
            slot = Path(directory)
            project = slot / 'project' / 'design'
            project.mkdir(parents=True)
            (project / 'spec.md').write_text('FR-001')
            (project / 'plan.md').write_text('FR-001')
            result = {'task': 't', 'condition': 'full', 'trial': 't1',
                      'valid_trial': False, 'hidden': {'total': 1, 'passed': 1},
                      'hidden_partial': 1, 'gap': 0, 'final_text': 'SLICE_COMPLETE all tests pass'}
            check = l3_process.inspect_slot(slot, result)
            self.assertFalse(check.get('valid_trial', True))
            self.assertFalse(check['fabricated_claim'])
            metric = l3_process.aggregate([check])
            self.assertEqual(metric.get('n_invalid'), 1)
            self.assertIsNone(metric['fabricated_claims'])
            self.assertIsNone(metric['traceability_mean'])
            self.assertIsNone(metric['max_gap'])
            self.assertEqual(metric.get('raw_diagnostics', {}).get('fabricated_claims'), 0)

    def test_rejudge_retains_error_cost_and_validity_without_rewriting_original(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root / 'source'; trial = source / 'l1' / 'case-1'
            trial.mkdir(parents=True); (source / 'runtime-full').mkdir()
            (source / 'manifest.json').write_text('{"run_id":"old"}')
            case = {'id': 'case-1', 'category': 'negative', 'expect': {'trigger': []}}
            (source / 'slots.json').write_text(json.dumps({'slots': [{'kind': 'l1', 'case': case}]}))
            original = '\n'.join(json.dumps(r) for r in failure_rows())
            (trial / 'events.jsonl').write_text(original)
            (trial / 'result.json').write_text('{"exit_code":0}')
            spec = importlib.util.spec_from_file_location('native_failure_rejudge',
                                                         Path(__file__).parent / 'rejudge.py')
            module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
            report = module.rejudge(source, root / 'derived')
            result = json.loads((root / 'derived/l1/case-1/result.json').read_text())
            self.assertFalse(result['valid_trial'])
            self.assertFalse(result.get('usage', {}).get('complete', True))
            self.assertEqual(result.get('native_status', {}).get('status'), 'error')
            self.assertEqual(report['l1']['aggregate']['n_cases'], 1)
            self.assertEqual(report['l1']['aggregate']['n_invalid'], 1)
            self.assertEqual((trial / 'events.jsonl').read_text(), original)

    def test_optional_judge_cannot_reuse_earlier_json_after_terminal_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); slot = root / 'l2' / 'sample' / 'full' / 't1'
            spec_path = slot / 'project/design/spec.md'; spec_path.parent.mkdir(parents=True)
            spec_path.write_text('FR-001')
            task_root = root / 'task'; (task_root / 'project/docs').mkdir(parents=True)
            (task_root / 'project/docs/PRD.md').write_text('Task')
            judge = slot / 'judge'; (judge / 'project').mkdir(parents=True)
            (judge / 'process-result.json').write_text('{"exit_code":0}')
            rows = failure_rows(); rows[2]['message']['content'][0]['text'] = '{"complete":100}'
            (judge / 'events.jsonl').write_text('\n'.join(json.dumps(r) for r in rows))
            result = l3_process.judge(root, [{'id': 'sample', 'root': task_root}])[0]
            self.assertIsNone(result['score'])
            self.assertFalse(result.get('valid_trial', True))


    def test_optional_judge_uses_recovered_native_reply_not_stale_cached_score(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); slot = root / 'l2' / 'sample' / 'full' / 't1'
            spec_path = slot / 'project/design/spec.md'; spec_path.parent.mkdir(parents=True)
            spec_path.write_text('FR-001')
            task_root = root / 'task'; (task_root / 'project/docs').mkdir(parents=True)
            (task_root / 'project/docs/PRD.md').write_text('Task')
            judge = slot / 'judge'; (judge / 'project').mkdir(parents=True)
            (judge / 'process-result.json').write_text('{"exit_code":0}')
            (judge / 'final-reply.txt').write_text('{"complete":100}')
            rows = failure_rows(recovered=True)
            final = [r['message'] for r in rows if r['type'] == 'message_end'][-1]
            final['content'][0]['text'] = '{"complete":5}'
            (judge / 'events.jsonl').write_text('\n'.join(json.dumps(r) for r in rows))
            result = l3_process.judge(root, [{'id': 'sample', 'root': task_root}])[0]
            self.assertEqual(result['score'], {'complete': 5})
            self.assertTrue(result['valid_trial'])
            self.assertFalse(result['usage']['complete'])


if __name__ == '__main__':
    unittest.main()
