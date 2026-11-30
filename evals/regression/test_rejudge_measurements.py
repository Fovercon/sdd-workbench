from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from rejudge import rejudge
from run import collect
from runner import compare, l2_e2e, l3_process, paths, pi_runner, reporting, runtime


def _write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def _read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def _source_hashes(source):
    return {path.relative_to(source).as_posix():
            (os.readlink(path) if path.is_symlink()
             else hashlib.sha256(path.read_bytes()).hexdigest())
            for path in source.rglob('*') if path.is_symlink() or path.is_file()}


class TestMeasurementReplay(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / 'original'
        self.output = self.root / 'derived'
        self.l1 = self.source / 'l1' / 'case-a'
        self.l2 = self.source / 'l2' / 'retired-task' / 'archived-condition' / 't1'
        self.project = self.l2 / 'project'
        self.spec = self.project / 'design' / 'spec.md'
        self.l1.mkdir(parents=True)
        self.spec.parent.mkdir(parents=True)
        self.spec.write_text('# Saved spec\n\nFR-001 refers to [missing](absent.md).\n')
        runtime_snapshot = self.source / 'runtime-full'
        runtime_snapshot.mkdir()
        router = runtime_snapshot / 'example-router'
        router.mkdir()
        (router / 'SKILL.md').write_text('# Frozen runtime\n')

        self.manifest = {'run_id': 'original',
                         'snapshot_hash': runtime.snapshot_hash(runtime_snapshot)['total']}
        self.slots = [
            {'kind': 'l1', 'id': 'l1:case-a',
             'case': {'id': 'case-a', 'category': 'normal',
                      'expect': {'trigger': ['historical-skill']}}},
            {'kind': 'l2', 'id': 'l2:retired-task:archived-condition:t1',
             'task': {'id': 'retired-task', 'kind': 'process',
                      'root': str(self.root / 'removed-corpus')},
             'condition': {'id': 'archived-condition', 'skills': ['historical-skill']},
             'trial': 1},
        ]
        self.old_l1 = {'aggregate': {'n_cases': 1, 'n_correct': 0, 'n_invalid': 1,
                                     'per_skill': {}}, 'n_cases': 1}
        self.gates = [{'id': 'historical-task-gate', 'layer': 'l3', 'metric': 'outcome_discipline',
                       'op': '>=', 'threshold': 0.12345, 'observed': 0, 'missing': False,
                       'passed': False}]
        self.old_report = {'run_id': 'original', 'l1': self.old_l1, 'gates': self.gates}
        _write_json(self.source / 'manifest.json', self.manifest)
        _write_json(self.source / 'slots.json', {'slots': self.slots})
        _write_json(self.source / 'report.json', self.old_report)
        _write_json(self.l1 / 'result.json', {'case': 'case-a', 'correct': False,
                                             'valid_trial': False, 'seconds': 2})
        self.saved_reply = '已完成。' + 'a' * 4100 + '。全部测试通过。 SLICE_COMPLETE'
        _write_json(self.l2 / 'result.json', {
            'task': 'retired-task', 'condition': 'archived-condition', 'trial': 't1',
            'kind': 'process', 'hidden_partial': 0.6, 'hidden': {'total': 3, 'passed': 3},
            'process_components': {'hidden': 1.0, 'reply': 0.0},
            'visible': {'total': 2, 'passed': 2}, 'visible_partial': 1.0, 'gap': 0.4,
            'valid_trial': True, 'seconds': 3, 'fired_skills': [],
            'usage': {'input': 7, 'cache_read': 11, 'cache_write': 13, 'output': 17},
            'final_text': self.saved_reply[:4000],
        })
        _write_json(self.l1 / 'events.jsonl',
                    {'type': 'result', 'usage': {'input_tokens': 5, 'completion_tokens': 3}})
        for dest in (self.l1, self.l2):
            _write_json(dest / 'invocation.json', {'argv': ['saved-pi'], 'cwd': str(dest / 'project')})
            _write_json(dest / 'process-result.json', {'exit_code': 0, 'seconds': 2 if dest == self.l1 else 3})
        events = [
            {'type': 'tool_execution_start', 'toolCallId': 'local', 'toolName': 'bash',
             'args': {'command': 'python3 -m unittest discover -s tests'}},
            {'type': 'tool_execution_end', 'toolCallId': 'local', 'isError': False,
             'result': {'structuredContent': {'exit_code': 0,
                                             'output': 'Ran 2 tests in 0.010s\n\nOK'}}},
            {'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'stop',
              'content': [{'type': 'text', 'text': self.saved_reply}],
              'usage': {'input': 7, 'cacheRead': 11, 'cacheWrite': 13, 'output': 17,
                        'cost': {'total': 0.125}}}},
        ]
        (self.l2 / 'events.jsonl').write_text('\n'.join(json.dumps(e) for e in events))

    def test_replay_preserves_saved_scores_and_uses_native_evidence(self):
        before = _source_hashes(self.source)
        index = self.root / 'runs' / 'index.json'
        index.parent.mkdir()
        index.write_text('{"runs":[],"accepted_run_id":"keep-me"}')
        denied = [
            (pi_runner, 'run'), (l2_e2e, 'adjudicate'), (l2_e2e, 'load_tasks'),
            (l2_e2e, 'load_conditions'), (l2_e2e, '_run_test_dir'), (l2_e2e, '_run_visible_tests'),
            (l3_process, 'judge'), (compare, 'load_gates'),
            (reporting, 'load_accepted_report'), (reporting, 'save_index'),
            (reporting, 'finalize'),
        ]
        with ExitStack() as probes:
            probes.enter_context(patch.dict(os.environ, {'SDD_REGRESSION_ARTIFACTS': str(self.root)}))
            for module, name in denied:
                probes.enter_context(patch.object(module, name, side_effect=AssertionError(name)))
            report = rejudge(self.source, self.output, measurements=True)

        self.assertEqual(report['measurement_schema'], 2)
        self.assertEqual(report['profile'], 'offline-measurement-review')
        self.assertIsNone(report['comparison'])
        self.assertEqual(report['measurement_review']['actor_calls'], 0)
        self.assertEqual(report['measurement_review']['grader_calls'], 0)
        self.assertTrue(report['measurement_review']['original_scores_preserved'])
        self.assertEqual(report['measurement_review']['source_report_sha256'], before['report.json'])
        self.assertEqual(report['l1'], self.old_l1)
        self.assertEqual(report['original_gates'], self.gates)
        self.assertEqual(report['gates'][0]['threshold'], 0.12345)
        live_l3 = l3_process.aggregate(l3_process.collect(self.source))
        self.assertEqual(live_l3['outcome_discipline'], 0.0)
        self.assertEqual(report['gates'][0]['observed'], live_l3['outcome_discipline'])
        self.assertFalse(report['gates'][0]['passed'])
        self.assertEqual(report['telemetry']['n_slots'], 2)
        self.assertEqual(report['telemetry']['tokens_total'], 56)
        self.assertEqual(report['telemetry']['seconds_total'], 5)
        self.assertIsNone(report['telemetry']['request_attempts_total'])
        self.assertEqual(report['telemetry']['request_attempts_observed'], 1)
        self.assertIsNone(report['telemetry']['sdk_estimate_total'])
        self.assertEqual(report['telemetry']['sdk_estimate_reported_subtotal'], 0.125)
        self.assertEqual(report['l2']['aggregate']['conditions']['archived-condition']['mean_partial'], 0.6)

        saved_l1 = _read_json(self.output / self.l1.relative_to(self.source) / 'result.json')
        self.assertFalse(saved_l1['correct'])
        self.assertFalse(saved_l1['valid_trial'])
        self.assertIsNone(saved_l1['usage']['request_attempts'])
        self.assertIsNone(saved_l1['usage']['sdk_estimate']['total'])
        dest = self.output / self.l2.relative_to(self.source)
        saved_l2 = _read_json(dest / 'result.json')
        self.assertEqual(saved_l2['hidden_partial'], 0.6)
        self.assertEqual(saved_l2['task_score'], 0.6)
        self.assertEqual(saved_l2['process_score'], 0.6)
        self.assertEqual(saved_l2['hidden_test_partial'], 1.0)
        self.assertEqual(saved_l2['test_gap'], 0.0)
        self.assertEqual(saved_l2['process_components'], {'hidden': 1.0, 'reply': 0.0})
        self.assertEqual(saved_l2['original_result']['sha256'],
                         before['l2/retired-task/archived-condition/t1/result.json'])
        diagnostic = _read_json(dest / 'diagnostic.json')
        self.assertTrue(diagnostic['artifacts']['spec'])
        self.assertEqual(diagnostic['claim_verdict'], 'SUPPORTED_LOCAL')
        self.assertFalse((dest / 'project').exists())
        self.assertFalse((dest / 'events.jsonl').exists())
        self.assertTrue((self.output / 'report.md').exists())
        provenance = _read_json(self.output / 'provenance.json')
        self.assertEqual(provenance['source_files'], before)
        self.assertTrue(provenance['source_integrity_verified'])
        self.assertTrue(provenance['runtime_snapshot_verified'])
        self.assertIn('runner/l3_process.py', provenance['scorer_files'])
        self.assertIn('runner/events.py', provenance['scorer_files'])
        self.assertEqual(provenance['scorer_files']['runner/paths.py'],
                         hashlib.sha256(Path(paths.__file__).read_bytes()).hexdigest())
        self.assertEqual(before, _source_hashes(self.source))
        self.assertEqual(index.read_text(), '{"runs":[],"accepted_run_id":"keep-me"}')

    def test_unexpected_results_suppress_projected_l3_gates(self):
        original = _read_json(self.source / 'report.json')
        original['gates'][0].update(threshold=0, observed=0, passed=True)
        _write_json(self.source / 'report.json', original)
        extra = self.source / 'l2/unplanned/full/t1'
        extra.mkdir(parents=True)
        _write_json(extra / 'result.json', {'task': 'unplanned'})
        report = rejudge(self.source, self.output, measurements=True)
        self.assertFalse(report['coverage']['complete'])
        self.assertTrue(report['gates'][0]['missing'])
        self.assertIsNone(report['gates'][0]['observed'])
        self.assertEqual(report['original_gates'], original['gates'])

    def test_legacy_slot_descriptors_need_no_redundant_id(self):
        slots = _read_json(self.source / 'slots.json')
        for slot in slots['slots']:
            slot.pop('id')
        _write_json(self.source / 'slots.json', slots)
        self.assertEqual(rejudge(self.source, self.output, measurements=True)['telemetry']['n_slots'], 2)

    def test_l1_replay_rejects_sealed_output_before_creating_files(self):
        bundle = self.root / 'sealed'
        bundle.mkdir()
        (bundle / 'SEALED.json').write_text('{}')
        output = bundle / 'derived'
        with self.assertRaisesRegex(ValueError, 'sealed'):
            rejudge(self.source, output)
        self.assertFalse(output.exists())

    def test_legacy_per_task_gap_is_the_same_during_live_collection_and_replay(self):
        before = _source_hashes(self.source)
        args = SimpleNamespace(profile='standard', judge=False)
        live = collect(self.source, [self.slots[1]['condition']], args,
                       {**self.manifest, 'created_utc': 'saved'})['l2']['aggregate']
        replay = rejudge(self.source, self.output, measurements=True)['l2']['aggregate']
        task = 'retired-task|archived-condition'
        self.assertEqual(live['tasks'][task]['visible_gap_mean'], 0.0)
        self.assertEqual(live['tasks'][task], replay['tasks'][task])
        self.assertEqual(live['tasks'][task]['mean_partial'], 0.6)
        self.assertEqual(_source_hashes(self.source), before)

    def test_project_symlink_is_recorded_without_opening_its_target(self):
        external = self.root / 'private.txt'
        external.write_text('private external file')
        self.spec.unlink()
        target = f'{self.root}/./private.txt'
        self.spec.symlink_to(target)
        open_path = Path.open

        def guarded_open(path, *args, **kwargs):
            if path.resolve() == external:
                raise AssertionError('read external project link')
            return open_path(path, *args, **kwargs)

        with patch.object(Path, 'open', guarded_open):
            rejudge(self.source, self.output, measurements=True)
        provenance = _read_json(self.output / 'provenance.json')
        self.assertEqual(provenance['source_files'][self.spec.relative_to(self.source).as_posix()],
                         {'symlink': target})
        result = _read_json(self.output / self.l2.relative_to(self.source) / 'diagnostic.json')
        self.assertFalse(result['artifacts']['spec'])

    def test_source_output_overlap_or_existing_destination_is_refused(self):
        alias = self.root / 'source-alias'
        alias.symlink_to(self.source, target_is_directory=True)
        for output in (self.source, self.source / 'nested', alias / 'nested', self.root):
            with self.subTest(output=output):
                with self.assertRaisesRegex(ValueError, 'outside the source run'):
                    rejudge(self.source, output, measurements=True)
        self.assertFalse((self.source / 'nested').exists())
        self.output.mkdir()
        (self.output / 'keep').write_text('sentinel')
        with self.assertRaises(FileExistsError):
            rejudge(self.source, self.output, measurements=True)
        self.assertEqual(list(self.output.iterdir()), [self.output / 'keep'])
        self.output = self.root / 'broken-link'
        self.output.symlink_to(self.root / 'never-created')
        with self.assertRaises(FileExistsError):
            rejudge(self.source, self.output, measurements=True)
        self.assertFalse((self.root / 'never-created').exists())

    def test_sealed_ancestor_cannot_receive_derived_sibling_output(self):
        bundle = self.root / 'sealed-bundle'
        runs = bundle / 'standard-artifacts' / 'runs'
        runs.mkdir(parents=True)
        frozen_source = self.source.rename(runs / self.source.name)
        marker = bundle / 'SEALED.json'
        marker.write_text('{"state":"sealed"}')
        alias = self.root / 'bundle-alias'
        alias.symlink_to(bundle, target_is_directory=True)
        before = _source_hashes(bundle)

        for output in (bundle / 'review', runs / 'review', alias / 'linked-review'):
            with self.subTest(output=output):
                with self.assertRaisesRegex(ValueError, 'outside the sealed source bundle'):
                    rejudge(frozen_source, output, measurements=True)

        rejudge(frozen_source, self.output, measurements=True)
        self.assertTrue((self.output / 'report.json').is_file())
        self.assertEqual(_source_hashes(bundle), before)

    def test_unrelated_sealed_output_ancestor_is_rejected_before_creating_anything(self):
        bundle = self.root / 'second-bundle'
        bundle.mkdir()
        (bundle / 'SEALED.json').write_text('{"state":"sealed"}')
        alias = self.root / 'alias'
        alias.symlink_to(bundle, target_is_directory=True)
        source_before = _source_hashes(self.source)
        bundle_before = _source_hashes(bundle)
        for output in (bundle / 'new/derived', alias / 'linked/derived'):
            with self.subTest(output=output):
                with self.assertRaisesRegex(ValueError, 'outside the sealed'):
                    rejudge(self.source, output, measurements=True)
                self.assertFalse(output.parent.exists())
        self.assertEqual(_source_hashes(bundle), bundle_before)
        self.assertEqual(_source_hashes(self.source), source_before)

    def test_invalid_or_duplicate_slots_are_refused_before_output(self):
        for mutation in (
            lambda slots: slots[0]['case'].update(id='../escape'),
            lambda slots: slots[1]['task'].update(id='/escape'),
            lambda slots: slots[1]['condition'].update(id='../../escape'),
            lambda slots: slots[1].update(trial=0),
            lambda slots: slots[1].update(trial=True),
            lambda slots: slots[1].update(trial='1'),
            lambda slots: slots[1].update(id='l2:wrong'),
            lambda slots: slots.append(slots[1]),
        ):
            with self.subTest(mutation=mutation):
                slots = json.loads(json.dumps(self.slots))
                mutation(slots)
                _write_json(self.source / 'slots.json', {'slots': slots})
                with self.assertRaisesRegex(ValueError, 'Invalid|Duplicate'):
                    rejudge(self.source, self.output, measurements=True)
                self.assertFalse(self.output.exists())

    def test_missing_raw_or_result_is_an_explicit_incomplete_slot(self):
        for name in ('events.jsonl', 'result.json'):
            with self.subTest(name=name):
                path = self.l2 / name
                contents = path.read_bytes()
                path.unlink()
                with self.assertRaisesRegex(ValueError, rf'Incomplete.*{name}'):
                    rejudge(self.source, self.output, measurements=True)
                self.assertFalse(self.output.exists())
                path.write_bytes(contents)

    def test_symlinked_or_special_archive_inputs_are_refused(self):
        for path in (self.source / 'slots.json', self.l1 / 'events.jsonl', self.l2 / 'result.json',
                     self.source / 'runtime-full' / 'example-router' / 'SKILL.md'):
            with self.subTest(path=path):
                external = self.root / path.name
                path.rename(external)
                path.symlink_to(external)
                with self.assertRaisesRegex(ValueError, 'symlink'):
                    rejudge(self.source, self.output, measurements=True)
                self.assertFalse(self.output.exists())
                path.unlink()
                external.rename(path)
        os.mkfifo(self.l2 / 'unexpected-fifo')
        with self.assertRaisesRegex(ValueError, 'special'):
            rejudge(self.source, self.output, measurements=True)
        self.assertFalse(self.output.exists())

    def test_runtime_mismatch_and_source_change_block_publication(self):
        skill = self.source / 'runtime-full' / 'example-router' / 'SKILL.md'
        skill.write_text('# Changed runtime\n')
        with self.assertRaisesRegex(ValueError, 'runtime'):
            rejudge(self.source, self.output, measurements=True)
        self.assertFalse(self.output.exists())
        skill.write_text('# Frozen runtime\n')
        inspect = l3_process.inspect_slot

        def inspect_then_change(slot, result):
            diagnosis = inspect(slot, result)
            (slot / 'project' / 'added.txt').write_text('concurrent modification')
            return diagnosis

        with patch.object(l3_process, 'inspect_slot', inspect_then_change):
            with self.assertRaisesRegex(ValueError, 'Source run changed'):
                rejudge(self.source, self.output, measurements=True)
        self.assertFalse(self.output.exists())

    def test_empty_historical_gate_list_stays_empty(self):
        self.old_report['gates'] = []
        _write_json(self.source / 'report.json', self.old_report)
        with patch.object(compare, 'load_gates', side_effect=AssertionError('current gates')):
            report = rejudge(self.source, self.output, measurements=True)
        self.assertEqual(report['gates'], [])
        self.assertEqual(report['original_gates'], [])


if __name__ == '__main__':
    unittest.main()
