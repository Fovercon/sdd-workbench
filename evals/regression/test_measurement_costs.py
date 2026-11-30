"""Costs keep their units and incomplete telemetry cannot become free usage."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runner import l2_e2e, reporting


def slot(condition, multiplier=1, *, complete=True, price=True):
    return {'task': 'example', 'condition': condition, 'trial': 't1', 'kind': 'code',
            'hidden_partial': 1.0, 'hidden': {'total': 1, 'passed': 1},
            'visible': {'total': 1, 'passed': 1}, 'gap': 0, 'fired_skills': [],
            'seconds': 2 * multiplier, 'usage': {
                'input': 10 * multiplier, 'cache_read': 20 * multiplier,
                'cache_write': 3 * multiplier, 'output': 5 * multiplier,
                'complete': complete, 'request_attempts': 2 * multiplier,
                'request_attempts_observed': 2 * multiplier,
                'sdk_estimate': {'total': 0.01 * multiplier if price else None,
                                 'reported_subtotal': 0.01 * multiplier,
                                 'complete': price, 'missing_events': 0 if price else 1}}}


class TestMeasurementCosts(unittest.TestCase):
    def aggregate(self, rows):
        return l2_e2e.aggregate(rows, [{'id': c} for c in sorted({x['condition'] for x in rows})])

    def test_component_means_and_request_estimate_are_per_run(self):
        a, b = slot('full'), slot('full', 3)
        b['trial'] = 't2'
        row = self.aggregate([a, b])['conditions']['full']
        self.assertEqual(row.get('request_attempts_total'), 8)
        self.assertEqual(row.get('request_attempts_mean'), 4)
        self.assertEqual(row.get('fresh_input_mean'), 20)
        self.assertEqual(row.get('cache_read_mean'), 40)
        self.assertEqual(row.get('cache_write_mean'), 6)
        self.assertEqual(row.get('output_mean'), 10)
        self.assertEqual(row['tokens_mean'], 76)
        self.assertAlmostEqual(row.get('sdk_estimate_mean'), 0.02)
        self.assertEqual(row.get('request_complete_runs'), 2)
        self.assertEqual(row.get('sdk_estimate_complete_runs'), 2)

    def test_missing_sdk_price_does_not_null_complete_tokens(self):
        a, b = slot('full'), slot('full', price=False)
        row = self.aggregate([a, b])['conditions']['full']
        self.assertEqual(row['tokens_mean'], 38)
        self.assertIsNone(row.get('sdk_estimate_mean'))
        self.assertIsNone(row.get('sdk_estimate_total'))
        self.assertIsNotNone(row.get('sdk_estimate_reported_subtotal'))
        self.assertAlmostEqual(row['sdk_estimate_reported_subtotal'], 0.02)
        self.assertEqual(row.get('sdk_estimate_complete_runs'), 1)

    def test_legacy_missing_request_fields_are_unknown_not_zero(self):
        old = slot('full')
        for name in ('request_attempts', 'request_attempts_observed', 'sdk_estimate'):
            old['usage'].pop(name)
        row = self.aggregate([old])['conditions']['full']
        self.assertIsNone(row.get('request_attempts_mean'))
        self.assertIsNone(row.get('sdk_estimate_mean'))
        self.assertEqual(row.get('request_complete_runs'), 0)
        self.assertEqual(row.get('sdk_estimate_complete_runs'), 0)
        self.assertEqual(row['tokens_mean'], 38)

    def test_incomplete_tokens_retain_subtotals_but_no_component_means(self):
        row = self.aggregate([slot('full', complete=False)])['conditions']['full']
        self.assertIsNone(row['tokens_mean'])
        self.assertIsNone(row.get('fresh_input_mean'))
        self.assertEqual(row.get('fresh_input_reported_subtotal'), 10)

    def test_cost_ratios_do_not_replace_the_existing_token_ratio(self):
        rows = [slot('baseline'), slot('directed', 4)]
        rows[1]['usage']['sdk_estimate']['total'] = 0.02
        aggregate = self.aggregate(rows)
        compare = aggregate['directed_vs_baseline']
        self.assertEqual(compare['token_ratio'], 4)
        self.assertEqual(compare.get('request_ratio'), 4)
        self.assertEqual(compare.get('sdk_estimate_ratio'), 2)
        self.assertEqual(compare.get('seconds_ratio'), 4)

    def test_saved_test_score_stays_separate_from_process_score(self):
        row = slot('full')
        row.update(kind='process', hidden_partial=0.6,
                   process_components={'reply': 0.0, 'hidden': 1.0})
        metrics = self.aggregate([row])['conditions']['full']
        self.assertEqual(metrics['mean_partial'], 0.6)
        self.assertEqual(metrics.get('product_mean_partial'), 1)
        self.assertEqual(metrics.get('process_mean_partial'), 0.6)

    def test_elapsed_time_mean_and_ratio_require_complete_coverage(self):
        for unknown in (None, float('nan'), float('inf'), -1, True, '2'):
            with self.subTest(unknown=unknown):
                try:
                    aggregate = self.aggregate([slot('baseline'), {**slot('full', 3), 'seconds': unknown},
                                                {**slot('full', 2), 'trial': 't2'}])
                except (TypeError, ValueError) as exc:
                    self.fail(f'Invalid elapsed time must leave coverage incomplete: {exc}')
                full = aggregate['conditions']['full']
                self.assertIsNone(full.get('seconds_mean'))
                self.assertIsNone(full.get('seconds_total'))
                self.assertEqual(full.get('seconds_complete_runs'), 1)
                self.assertEqual(full.get('seconds_reported_subtotal'), 4.0)
                self.assertIsNone(aggregate['full_vs_baseline']['seconds_ratio'])

    def test_zero_elapsed_time_is_known_and_no_observations_stay_unknown(self):
        no_time = {**slot('full'), 'seconds': None}
        full = self.aggregate([no_time])['conditions']['full']
        self.assertIsNone(full.get('seconds_mean'))
        self.assertIsNone(full.get('seconds_reported_subtotal'))
        self.assertEqual(full.get('seconds_complete_runs'), 0)
        zero = {**slot('full'), 'seconds': 0}
        aggregate = self.aggregate([slot('baseline'), zero, {**slot('full', 2), 'trial': 't2'}])
        full = aggregate['conditions']['full']
        self.assertEqual(full.get('seconds_mean'), 2.0)
        self.assertEqual(full.get('seconds_reported_subtotal'), 4.0)
        self.assertEqual(full.get('seconds_complete_runs'), 2)
        self.assertEqual(aggregate['full_vs_baseline']['seconds_ratio'], 1.0)

    def test_cost_panel_displays_elapsed_coverage_and_partial_subtotal(self):
        aggregate = self.aggregate([slot('baseline'), slot('full', 2),
                                    {**slot('full', 3), 'trial': 't2', 'seconds': None}])
        text = reporting.render_markdown({'run_id': 'offline', 'l2': {'aggregate': aggregate}})
        self.assertIn('耗时完整槽', text)
        self.assertIn('| full | 5 | — | 0.02500000 | 1/2 |', text)
        self.assertIn('已报告耗时小计 4 秒', text)
        self.assertIn('耗时比 —', text)

    def test_primary_report_contains_interpretable_cost_panel(self):
        aggregate = self.aggregate([slot('baseline'), slot('full', 4)])
        text = reporting.render_markdown({'run_id': 'offline', 'l2': {'aggregate': aggregate}})
        self.assertIn('未缓存输入', text)
        self.assertIn('缓存读', text)
        self.assertIn('缓存写', text)
        self.assertIn('输出', text)
        self.assertIn('SDK', text)
        self.assertIn('非账单', text)
        self.assertIn('原生请求', text)
        self.assertIn('0.04', text)


if __name__ == '__main__':
    unittest.main()
