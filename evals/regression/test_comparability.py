import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runner import compare, reporting


def report(run_id='r1'):
    return {'run_id': run_id, 'profile': 'standard', 'measurement_schema': 2,
            'manifest': {'snapshot_hash': 'treatment-a', 'provider_model': 'deepseek/deepseek-flash',
                         'max_parallel': 3, 'pi_environment': {'pi_version': '1.3.0'},
                         'host_environment': {'python': '3.12', 'platform': 'linux'}},
            'experiment': dict(schema=1, **{key: 'a' * 64 for key in
                               ('plan_hash', 'corpus_hash', 'scorer_hash', 'gates_hash')}),
            'coverage': {'complete': True, 'native_evidence_complete': True, 'layers': {'l1': {'scheduled': 1, 'recorded': 1, 'valid': 1},
                                                      'l2': {'scheduled': 1, 'recorded': 1, 'valid': 1}}},
            'protocol_verification': {'state': 'VERIFIED'},
            'model_evidence': {'complete': True, 'identities': [{'provider': 'deepseek', 'model': 'deepseek-flash',
                                                               'api': 'openai-completions', 'backend_revision': 'NOT_REPORTED'}]},
            'l2': {'aggregate': {'conditions': {'full': {'mean_partial': 0.6, 'n_runs': 1,
                    'full_pass_runs': 0, 'pass_cap_k': False, 'tokens_mean': 10,
                    'seconds_mean': 1, 'invocation_rate': 1}}}},
            'gates': [{'id': 'quality', 'layer': 'l2', 'metric': 'score', 'op': '>=', 'threshold': 0.5,
                       'observed': 0.6, 'missing': False, 'passed': True}]}


class TestComparability(unittest.TestCase):
    def test_treatment_bytes_may_change_but_fixed_inputs_must_match(self):
        old, new = report(), report('r2')
        new['manifest']['snapshot_hash'] = 'treatment-b'
        new['l2']['aggregate']['conditions']['full']['mean_partial'] = 0.7
        diff = compare.diff_reports(new, old)
        self.assertEqual(diff.get('comparability', {}).get('state'), 'MATCHED')
        self.assertAlmostEqual(diff['l2_conditions']['full']['delta'], 0.1)
        self.assertIn('backend_revision_unreported', diff['comparability']['limitations'])
        for field in ('plan_hash', 'corpus_hash', 'scorer_hash', 'gates_hash'):
            changed = copy.deepcopy(new)
            changed['experiment'][field] = 'b' * 64
            diff = compare.diff_reports(changed, old)
            self.assertEqual(diff['comparability']['state'], 'BLOCKED')
            self.assertEqual(diff['l2_conditions'], {})

    def test_missing_protocol_changed_model_and_changed_profile_block_inference(self):
        old = report()
        variants = []
        missing = report('missing'); missing.pop('experiment'); variants.append((missing, 'UNKNOWN'))
        profile = report('quick'); profile['profile'] = 'quick'; variants.append((profile, 'BLOCKED'))
        model = report('model'); model['model_evidence']['identities'][0]['api'] = 'other'; variants.append((model, 'BLOCKED'))
        incomplete = report('incomplete'); incomplete['coverage']['complete'] = False; variants.append((incomplete, 'BLOCKED'))
        derived = report('derived'); derived['measurement_review'] = {'actor_calls': 0}; variants.append((derived, 'BLOCKED'))
        for current, state in variants:
            with self.subTest(run=current['run_id']):
                diff = compare.diff_reports(current, old)
                self.assertEqual(diff.get('comparability', {}).get('state'), state)
                self.assertEqual(diff['gates_recovered'], [])
                self.assertEqual(diff['l2_conditions'], {})

    def test_unknown_is_not_a_failed_gate_and_threshold_changes_are_not_regressions(self):
        old, new = report(), report('r2')
        old['gates'][0].update(observed=None, missing=True, passed=False)
        diff = compare.diff_reports(new, old)
        self.assertEqual(diff['gates_recovered'], [])
        self.assertEqual(diff.get('evidence_gained'), ['quality'])
        old, new = report(), report('r2')
        new['gates'][0].update(threshold=0.8, passed=False)
        diff = compare.diff_reports(new, old)
        self.assertEqual(diff['comparability']['state'], 'BLOCKED')
        self.assertEqual(diff['gates_regressed'], [])

    def test_measured_pass_fail_transitions_remain_visible(self):
        old, new = report(), report('r2')
        new['gates'][0].update(observed=0.4, passed=False)
        self.assertEqual(compare.diff_reports(new, old)['gates_regressed'], ['quality'])
        self.assertEqual(compare.diff_reports(old, new)['gates_recovered'], ['quality'])

    def test_matching_unavailable_client_versions_remain_unknown(self):
        for version in ('', 'UNAVAILABLE: probe failed', 'NOT_REPORTED'):
            old, new = report(), report('new')
            old['manifest']['pi_environment']['pi_version'] = version
            new['manifest']['pi_environment']['pi_version'] = version
            self.assertEqual(compare.diff_reports(new, old)['comparability']['state'], 'UNKNOWN')


class TestAcceptedIntegrity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.environ['SDD_REGRESSION_ARTIFACTS'] = tmp.name
        self.addCleanup(os.environ.pop, 'SDD_REGRESSION_ARTIFACTS', None)

    def save(self, row):
        root = reporting.runs_root() / row['run_id']
        root.mkdir(parents=True, exist_ok=True)
        reporting.write_report(root, row)
        return root

    def test_accept_pins_bytes_and_replaces_previous_flags(self):
        a, b = report('a'), report('b')
        b['gates'][0].update(observed=0.4, passed=False)  # A failing control is a valid explicit choice.
        self.save(a); self.save(b)
        reporting.accept('a')
        reporting.accept('b')
        index = reporting.load_index()
        self.assertEqual(index['accepted_run_id'], 'b')
        self.assertEqual(sum(r.get('accepted') is True for r in index['runs']), 1)
        self.assertEqual(index.get('accepted_report_sha256'), hashlib.sha256((reporting.runs_root()/'b/report.json').read_bytes()).hexdigest())
        (reporting.runs_root() / 'b/report.json').write_text(json.dumps({**b, 'extra': 'drift'}))
        loaded = reporting.load_accepted_report()
        self.assertEqual(loaded.get('baseline_integrity', {}).get('state'), 'MISMATCH')

    def test_accepted_or_sealed_reports_cannot_be_overwritten(self):
        row = report('a'); root = self.save(row); reporting.accept('a')
        before = (root / 'report.json').read_bytes()
        with self.assertRaisesRegex(ValueError, 'accepted'):
            reporting.finalize(row, root)
        self.assertEqual(before, (root / 'report.json').read_bytes())
        other = self.save(report('sealed')); (other / 'SEALED.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'sealed'):
            reporting.write_report(other, report('sealed'))

    def test_legacy_missing_or_unpinned_baseline_is_an_explicit_gap(self):
        self.save(report('old'))
        reporting.save_index({'runs': [], 'accepted_run_id': 'old'})
        self.assertEqual(reporting.load_accepted_report()['baseline_integrity']['state'], 'UNPINNED')
        (reporting.runs_root()/'old/report.json').unlink()
        self.assertEqual(reporting.load_accepted_report()['baseline_integrity']['state'], 'MISSING')

    def test_derived_incomplete_and_invalid_ids_cannot_be_accepted(self):
        for row in (dict(report('derived'), measurement_review={}),
                    dict(report('incomplete'), coverage={'complete': False})):
            self.save(row)
            with self.assertRaises(ValueError):
                reporting.accept(row['run_id'])
        with self.assertRaises(ValueError):
            reporting.accept('../elsewhere')

    def test_artifact_override_does_not_bypass_another_roots_accepted_guard(self):
        root = self.save(report('a')); reporting.accept('a')
        original = (root / 'report.json').read_bytes()
        os.environ['SDD_REGRESSION_ARTIFACTS'] = str(root.parent.parent / 'other-root')
        with self.assertRaisesRegex(ValueError, 'accepted'):
            reporting.write_report(root, report('a'))
        self.assertEqual((root / 'report.json').read_bytes(), original)

    def test_drifted_baseline_contents_are_not_interpreted(self):
        root = self.save(report('a')); reporting.accept('a')
        (root / 'report.json').write_text('{"profile":null}')
        diff = compare.diff_reports(report('next'), reporting.load_accepted_report())
        self.assertEqual(diff['previous_run_id'], 'a')
        self.assertEqual(diff['comparability']['state'], 'UNKNOWN')

    def test_absent_native_identity_or_execution_evidence_cannot_be_accepted(self):
        for name, change in (('model-gap', {'model_evidence': {'complete': False}}),
                             ('logs-gap', {'coverage': {'complete': True, 'native_evidence_complete': False}})):
            self.save(dict(report(name), **change))
            with self.assertRaises(ValueError):
                reporting.accept(name)


if __name__ == '__main__':
    unittest.main()
