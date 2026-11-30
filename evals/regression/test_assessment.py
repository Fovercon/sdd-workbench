"""Descriptive fixed-corpus diagnostics; no product or model execution."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runner import assessment, reporting
from test_reporting import _report


def dataset(values):
    slots, rows = [], []
    for task, conditions in values.items():
        for cond, scores in conditions.items():
            for number, score in enumerate(scores, 1):
                slots.append({'id': f'l2:{task}:{cond}:t{number}', 'kind': 'l2', 'task': {'id': task, 'kind': 'code'},
                              'condition': {'id': cond, 'skills': []}, 'trial': number})
                rows.append({'task': task, 'condition': cond, 'trial': f't{number}',
                             'hidden_partial': score, 'valid_trial': True,
                             'hidden': {'total': 2, 'passed': int(score * 2)}})
    return slots, rows


def analyze(slots, rows):
    return assessment.build(slots, [], rows, {'complete': True})['l2']


class TestAssessment(unittest.TestCase):
    def test_ceiling_regression_tie_and_improvement_are_all_counted(self):
        slots, rows = dataset({'a': {'baseline': [1], 'full': [.5]},
                               'b': {'baseline': [.5], 'full': [1]},
                               'c': {'baseline': [1], 'full': [1]}})
        out = analyze(slots, rows)
        contrast = out['contrasts']['full_vs_baseline']
        self.assertEqual(contrast['task_macro_delta'], 0)
        self.assertEqual(contrast['improved_tasks'], ['b'])
        self.assertEqual(contrast['regressed_tasks'], ['a'])
        self.assertEqual(contrast['tied_tasks'], ['c'])
        self.assertEqual(contrast['baseline_ceiling_tasks'], ['a', 'c'])
        self.assertEqual(contrast['normalized_gain_eligible_tasks'], ['b'])
        self.assertEqual(out['conditions']['baseline']['code_saturated_tasks'], ['a', 'c'])

    def test_missing_hard_task_does_not_manufacture_a_gain(self):
        slots, rows = dataset({'easy': {'baseline': [1], 'full': [1]},
                               'hard': {'baseline': [0], 'full': [0]}})
        rows = [r for r in rows if not (r['task'] == 'hard' and r['condition'] == 'full')]
        contrast = analyze(slots, rows)['contrasts']['full_vs_baseline']
        self.assertEqual(contrast['state'], 'INCOMPLETE')
        self.assertIsNone(contrast['task_macro_delta'])
        self.assertEqual(contrast['task_deltas'], {'easy': 0, 'hard': None})

    def test_task_mean_comparison_is_not_pooled_or_seed_paired(self):
        slots, rows = dataset({'a': {'baseline': [0, 0, 0], 'full': [0]},
                               'b': {'baseline': [1], 'full': [1, 1, 1]}})
        out = analyze(slots, rows)
        self.assertEqual(out['contrasts']['full_vs_baseline']['task_macro_delta'], 0)
        self.assertEqual(out['conditions']['baseline']['task_macro_mean'], .5)
        shuffled = copy.deepcopy(rows)
        for row in shuffled:
            row['trial'] = {'t1': 't3', 't3': 't1'}.get(row['trial'], row['trial'])
        # Repeated labels are scheduling identities, so permute the plan identically.
        for slot in slots:
            slot['trial'] = {1: 3, 3: 1}.get(slot['trial'], slot['trial'])
            slot['id'] = f"l2:{slot['task']['id']}:{slot['condition']['id']}:t{slot['trial']}"
        self.assertEqual(analyze(slots, shuffled)['contrasts']['full_vs_baseline']['task_macro_delta'], 0)

    def test_incomplete_or_invalid_repeat_cannot_count_as_all_scheduled_maximum(self):
        slots, rows = dataset({'a': {'baseline': [1, 1, 1], 'full': [1, 1, 1]}})
        rows.pop()
        out = analyze(slots, rows)
        self.assertEqual(out['conditions']['full']['any_max_tasks'], 1)
        self.assertEqual(out['conditions']['full']['all_max_tasks'], 0)
        self.assertEqual(out['conditions']['full']['complete_tasks'], 0)
        rows[0]['valid_trial'] = False
        self.assertIsNone(analyze(slots, rows)['contrasts']['full_vs_baseline']['task_macro_delta'])

    def test_single_repeat_has_no_variability_estimate_or_generalization_claim(self):
        slots, rows = dataset({'a': {'baseline': [.5], 'full': [1]}})
        cell = analyze(slots, rows)['cells']['a|full']
        self.assertEqual(cell['scores'], [1])
        self.assertEqual(cell['range'], [1, 1])
        self.assertIsNone(cell['sample_stdev'])
        self.assertEqual(assessment.build(slots, [], rows, {'complete': True})['scope'], 'descriptive_fixed_corpus')

    def test_archive_coverage_gap_blocks_an_apparently_complete_contrast(self):
        slots, rows = dataset({'a': {'baseline': [.5], 'full': [1]}})
        contrast = assessment.build(slots, [], rows, {'complete': False})['l2']['contrasts']['full_vs_baseline']
        self.assertEqual(contrast['state'], 'INCOMPLETE')
        self.assertIsNone(contrast['task_macro_delta'])

    def test_l1_enum_eligibility_and_allowed_coreads_are_explicit(self):
        slots = [{'id': 'l1:case-a', 'kind': 'l1', 'case': {'id': 'case-a', 'expect': {'trigger': ['required']}, 'may_also': ['neighbor']}},
                 {'id': 'l1:case-b', 'kind': 'l1', 'case': {'id': 'case-b', 'expect': {'trigger': ['required']}}}]
        rows = [{'case': 'case-a', 'fired': ['neighbor'], 'misses': ['required'], 'enum_ok': None},
                {'case': 'case-b', 'fired': ['required'], 'misses': [], 'enum_ok': True}]
        out = assessment.build(slots, rows, [], {'complete': True})['l1']
        self.assertEqual((out['enum_eligible'], out['enum_assessed'], out['enum_primary_unread']), (2, 1, 1))
        self.assertEqual(out['required_miss_allowed_coread'], {'required <- neighbor': 1})
        self.assertEqual(out['required_miss_forbidden_read'], {})

    def test_front_page_and_hints_do_not_certify_causality_or_unknown_evidence(self):
        r = _report()
        text = reporting.render_markdown(r)
        self.assertIn('结论与证据范围', text)
        self.assertIn('UNKNOWN', text)
        self.assertIn('UNVERIFIED_RUN_RECORD', text)
        r['l2']['aggregate']['conditions']['directed'] = dict(r['l2']['aggregate']['conditions']['full'], mean_partial=.9)
        hints = '\n'.join(reporting.optimization_hints(r))
        self.assertNotIn('真正使用时有增益', hints)
        self.assertNotIn('贡献显著', hints)

    def test_aggregate_precision_is_not_lost_at_displayed_cell_means(self):
        slots, rows = dataset({'a': {'directed': [1, 1, 1]},
                               'b': {'directed': [1, 1, .5]}, 'c': {'directed': [1, .6, .6]}})
        for slot in slots:
            slot['task']['kind'] = 'process'
        self.assertEqual(analyze(slots, rows)['conditions']['directed']['process_task_macro_mean'], .8556)

    def test_contrast_interpretation_checks_saved_prompts_and_memberships(self):
        slots, rows = dataset({'a': {'baseline': [1], 'full': [1], 'directed': [1]}})
        for slot in slots:
            slot['task'].update(entry_prompt='organic', directed_prompt='explicit instructions')
            slot['condition'].update(prompt='organic' if slot['condition']['id'] == 'baseline' else 'directed',
                                     skills=[] if slot['condition']['id'] == 'baseline' else ['router'])
        out = analyze(slots, rows)['contrasts']
        self.assertNotIn('同 organic', out['full_vs_baseline']['description'])
        slots[2]['condition']['skills'] = ['different-skill']
        out = analyze(slots, rows)['contrasts']
        self.assertNotIn('同技能集合', out['directed_vs_full']['description'])

    def test_front_page_explains_verdict_codes_in_chinese(self):
        r = dict(_report(), profile='offline-measurement-review', measurement_review={})
        self.assertIn('仅为离线测量修正', reporting.render_markdown(r))


if __name__ == '__main__':
    unittest.main()
