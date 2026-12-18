"""Request counts and client SDK estimates from Pi JSONL streams."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runner import events


def assistant(price, *, reason='stop', tokens=11):
    return {'role': 'assistant', 'api': 'openai-completions', 'provider': 'deepseek',
            'model': 'deepseek-flash', 'stopReason': reason,
            'content': [{'type': 'text', 'text': 'Reply'}],
            'usage': {'input': tokens, 'output': tokens, 'cacheRead': 0, 'cacheWrite': 0,
                      'totalTokens': 2 * tokens, 'cost': {'total': price}}}


def turn(message):
    return [{'type': 'turn_start'}, {'type': 'message_end', 'message': message},
            {'type': 'turn_end', 'message': message}]


class TestEventCosts(unittest.TestCase):
    def parse(self, rows):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'events.jsonl'
            path.write_text('\n'.join(json.dumps(row) for row in rows), encoding='utf-8')
            return events.parse(path)

    def assert_requests(self, usage, total, observed, source):
        self.assertEqual((usage.get('request_attempts'), usage.get('request_attempts_observed'),
                          usage.get('request_count_source')), (total, observed, source))

    def assert_estimate(self, usage, subtotal, total, complete, missing):
        self.assertEqual(usage.get('sdk_estimate'), {'reported_subtotal': subtotal,
                         'total': total, 'complete': complete, 'missing_events': missing})

    def test_canonical_native_usage_ignores_mirrors_and_counts_identical_requests(self):
        message = assistant(0.125)
        rows = turn(message) + turn(message)
        rows.append({'type': 'result', 'usage': {'input': 22, 'output': 22,
                                                 'cost': {'total': 0.25}}})
        usage = self.parse(rows)['usage']
        self.assertEqual((usage['usage_events'], usage['input'], usage['output']), (2, 22, 22))
        self.assert_requests(usage, 2, 2, 'native')
        self.assert_estimate(usage, 0.25, 0.25, True, 0)

    def test_unpriced_native_usage_is_complete_in_tokens_and_ignores_priced_mirrors(self):
        mirror = assistant(0.125)
        message = assistant(None)
        del message['usage']['cost']
        rows = [{'type': 'message_end', 'message': message},
                {'type': 'turn_end', 'message': mirror},
                {'type': 'result', 'usage': mirror['usage']}]
        usage = self.parse(rows)['usage']
        self.assertTrue(usage['complete'])
        self.assert_estimate(usage, 0, None, False, 1)
        self.assert_requests(usage, 1, 1, 'native')

    def test_normal_zero_price_is_known_and_other_invalid_values_are_missing(self):
        for price in (0, None, float('nan'), float('inf'), -0.125, True, '0.125'):
            with self.subTest(price=price):
                usage = self.parse(turn(assistant(price)))['usage']
                self.assertTrue(usage['complete'])
                self.assert_requests(usage, 1, 1, 'native')
                if type(price) is int and price == 0:
                    self.assert_estimate(usage, 0, 0, True, 0)
                else:
                    self.assert_estimate(usage, 0, None, False, 1)

    def test_error_and_recovery_keep_known_subtotal_and_count_each_attempt_once(self):
        rows = turn(assistant(0.125, reason='toolUse'))
        rows += turn(assistant(0, reason='error', tokens=0))
        rows += [{'type': 'auto_retry_start', 'attempt': 1}]
        rows += turn(assistant(0.25, reason='aborted'))
        rows += [{'type': 'auto_retry_start', 'attempt': 2}]
        rows += turn(assistant(0.125))
        rows += [{'type': 'auto_retry_end', 'success': True, 'attempt': 2}]
        parsed = self.parse(rows)
        usage = parsed['usage']
        self.assertEqual(parsed['native_status']['status'], 'recovered')
        self.assertEqual((usage['usage_events'], usage['unknown_error_attempts']), (3, 2))
        self.assertFalse(usage['complete'])
        self.assert_estimate(usage, 0.5, None, False, 2)
        self.assert_requests(usage, 4, 4, 'native')

    def test_top_level_failure_leaves_the_total_request_count_unknown(self):
        for kind in ('error', 'aborted'):
            with self.subTest(kind=kind):
                rows = [{'type': kind, 'message': 'Interrupted'}] + turn(assistant(0.125))
                parsed = self.parse(rows)
                self.assertEqual(parsed['native_status']['status'], 'recovered')
                self.assert_requests(parsed['usage'], None, 1, 'native')
                self.assert_estimate(parsed['usage'], 0.125, None, False, 1)

    def test_recorded_assistant_failure_and_recovery_have_exact_request_count(self):
        rows = turn(assistant(0, reason='error', tokens=0))
        rows += [{'type': 'auto_retry_start', 'attempt': 1}] + turn(assistant(0.125))
        parsed = self.parse(rows)
        self.assertEqual(parsed['native_status']['status'], 'recovered')
        self.assert_requests(parsed['usage'], 2, 2, 'native')
        self.assert_estimate(parsed['usage'], 0.125, None, False, 1)

    def test_distinct_unmetered_legacy_turn_leaves_request_and_cost_totals_unknown(self):
        message = assistant(0.25)
        del message['usage']
        rows = turn(assistant(0.125)) + [{'type': 'turn_start'},
                                         {'type': 'turn_end', 'message': message}]
        usage = self.parse(rows)['usage']
        self.assertEqual((usage['usage_events'], usage['input'], usage['output']), (1, 11, 11))
        self.assertTrue(usage['complete'])  # retained token compatibility
        self.assert_requests(usage, None, 1, 'mixed')
        self.assert_estimate(usage, 0.125, None, False, 1)

    def test_retry_with_no_recorded_error_leaves_request_and_cost_totals_unknown(self):
        rows = [{'type': 'auto_retry_start', 'attempt': 1}] + turn(assistant(0.125))
        usage = self.parse(rows)['usage']
        self.assert_requests(usage, None, 1, 'native')
        self.assert_estimate(usage, 0.125, None, False, 1)

    def test_native_missing_usage_can_take_turn_fallback_as_one_request(self):
        mirrored = assistant(0.125)
        message = {key: value for key, value in mirrored.items() if key != 'usage'}
        usage = self.parse([{'type': 'message_end', 'message': message},
                            {'type': 'turn_end', 'message': mirrored}])['usage']
        self.assertTrue(usage['complete'])
        self.assertEqual((usage['usage_events'], usage['input']), (1, 11))
        self.assert_requests(usage, 1, 1, 'native')
        self.assert_estimate(usage, 0.125, 0.125, True, 0)

    def test_native_unpriced_usage_with_turn_token_fallback_keeps_unknown_price(self):
        message = {**assistant(0.125), 'usage': {'totalTokens': 22}}
        usage = self.parse([{'type': 'message_end', 'message': message},
                            {'type': 'turn_end', 'message': assistant(0.125)}])['usage']
        self.assertTrue(usage['complete'])
        self.assertEqual(usage['input'], 11)
        self.assert_requests(usage, 1, 1, 'native')
        self.assert_estimate(usage, 0, None, False, 1)

    def test_legacy_turn_or_result_can_report_price_without_exact_request_count(self):
        for kind in ('turn_end', 'result'):
            with self.subTest(kind=kind):
                usage = self.parse([{'type': kind, 'usage': assistant(0.125)['usage']}])['usage']
                self.assertTrue(usage['complete'])
                self.assert_requests(usage, None, 0, 'legacy')
                self.assert_estimate(usage, 0.125, 0.125, True, 0)

    def test_mixed_usage_keeps_both_prices_and_only_observed_native_count(self):
        rows = turn(assistant(0.125))
        rows += [{'type': 'turn_end', 'usage': assistant(0.25, tokens=17)['usage']}]
        usage = self.parse(rows)['usage']
        self.assertEqual((usage['usage_events'], usage['input']), (2, 28))
        self.assert_requests(usage, None, 1, 'mixed')
        self.assert_estimate(usage, 0.375, 0.375, True, 0)

    def test_missing_native_usage_and_empty_log_do_not_report_zero_cost(self):
        message = assistant(0.125)
        del message['usage']
        usage = self.parse([{'type': 'message_end', 'message': message}])['usage']
        self.assertFalse(usage['complete'])
        self.assert_requests(usage, 1, 1, 'native')
        self.assert_estimate(usage, 0, None, False, 1)
        usage = self.parse([])['usage']
        self.assert_requests(usage, None, 0, 'none')
        self.assert_estimate(usage, 0, None, False, 0)

    def test_result_token_fallback_does_not_repeat_known_native_price(self):
        message = {**assistant(0.125), 'usage': {'cost': {'total': 0.125}}}
        usage = self.parse([{'type': 'message_end', 'message': message},
                            {'type': 'result', 'usage': assistant(0.125)['usage']}])['usage']
        self.assertEqual((usage['usage_events'], usage['input']), (1, 11))
        self.assert_estimate(usage, 0.125, None, False, 1)
        self.assert_requests(usage, None, 1, 'mixed')

    def test_unclassified_usage_cannot_make_a_known_subtotal_complete(self):
        rows = turn(assistant(0.125)) + [{'type': 'future_usage', 'usage': {'input': 11}}]
        usage = self.parse(rows)['usage']
        self.assertFalse(usage['complete'])
        self.assert_estimate(usage, 0.125, None, False, 1)


if __name__ == '__main__':
    unittest.main()
