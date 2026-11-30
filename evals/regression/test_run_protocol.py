"""Run contracts and saved-plan collection, without actor or product runs."""
import json
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runner import protocol, l1_trigger, l2_e2e
from run import collect, main
import run as runmod


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


class TestRunProtocol(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.run = self.base / 'run'
        self.run.mkdir()
        task = self.base / 'pack'
        (task / 'project').mkdir(parents=True)
        (task / 'project' / 'code.py').write_text('original')
        (task / 'hidden' / 'tests').mkdir(parents=True)
        (task / 'hidden' / 'tests' / 'test_code.py').write_text('saved hidden')
        self.slots = [{'id': 'l2:task:full:t1', 'kind': 'l2', 'task': {'id': 'task', 'kind': 'code', 'root': str(task)},
                       'condition': {'id': 'full', 'skills': [], 'prompt': 'organic'}, 'trial': 1, 'timeout': 600}]

    def result(self, path=None, **changes):
        data = {'task': 'task', 'condition': 'full', 'trial': 't1', 'valid_trial': True}
        data.update(changes)
        put(path or self.run / 'l2/task/full/t1/result.json', data)

    def test_frozen_task_inputs_survive_source_changes_and_detect_saved_drift(self):
        old = Path(self.slots[0]['task']['root'])
        contract = protocol.freeze_inputs(self.run, self.slots, [])
        saved = Path(self.slots[0]['task']['root'])
        self.assertNotEqual(old, saved)
        (old / 'project/code.py').write_text('later edit')
        self.assertEqual((saved / 'project/code.py').read_text(), 'original')
        protocol.verify(self.run, contract, self.slots)
        (saved / 'hidden/tests/test_code.py').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'input'):
            protocol.verify(self.run, contract, self.slots)

    def test_contract_detects_plan_and_executor_drift(self):
        contract = protocol.freeze_inputs(self.run, self.slots, [])
        self.slots[0]['condition']['prompt'] = 'directed'
        with self.assertRaisesRegex(ValueError, 'plan'):
            protocol.verify(self.run, contract, self.slots)
        self.slots[0]['condition']['prompt'] = 'organic'
        with patch.object(protocol, 'scorer_hashes', return_value={'changed.py': 'b' * 64}):
            with self.assertRaisesRegex(ValueError, 'executor'):
                protocol.verify(self.run, contract, self.slots)

    def test_contract_cannot_redirect_frozen_roots_or_replace_gate_definitions(self):
        contract = protocol.freeze_inputs(self.run, self.slots, [])
        saved = self.slots[0]['task']['root']
        self.slots[0]['task']['root'] = str(self.base / 'pack')
        with self.assertRaisesRegex(ValueError, 'root'):
            protocol.verify(self.run, contract, self.slots)
        self.slots[0]['task']['root'] = saved

    def test_saved_gate_definitions_are_bound_to_frozen_bytes(self):
        contract = protocol.freeze_inputs(self.run, self.slots, [])
        contract['gates'] = [{'id': 'different'}]
        with self.assertRaisesRegex(ValueError, 'gate'):
            protocol.verify(self.run, contract, self.slots)

    def test_missing_unexpected_and_mismatched_results_cannot_disappear(self):
        missing = protocol.coverage(self.run, self.slots)
        self.assertFalse(missing['complete'])
        self.assertEqual(missing['layers']['l2']['missing'], ['l2:task:full:t1'])
        self.result(condition='baseline')
        bad = protocol.coverage(self.run, self.slots)
        self.assertEqual(bad['layers']['l2']['identity_mismatches'], ['l2:task:full:t1'])
        self.result()
        self.result(self.run / 'l2/extra/full/t1/result.json')
        extra = protocol.coverage(self.run, self.slots)
        self.assertFalse(extra['complete'])
        self.assertEqual(extra['layers']['l2']['recorded'], 1)
        self.assertEqual(extra['layers']['l2']['unexpected'], ['l2/extra/full/t1/result.json'])

    def test_saved_task_root_selects_hidden_tests(self):
        dest = self.run / 'l2/task/full/t1'
        (dest / 'project').mkdir(parents=True)
        task = self.slots[0]['task']
        parsed = {'final_text': '', 'native_status': {}, 'usage': {}, 'parse_errors': 0}
        put(dest / 'process-result.json', {'exit_code': 0, 'seconds': 1})
        with patch.object(l2_e2e, '_run_test_dir', return_value={'total': 1, 'passed': 1}) as grader, \
             patch.object(l2_e2e, '_visible_test_files', return_value=[]), \
             patch.object(l2_e2e.events, 'parse', return_value=parsed), \
             patch.object(l2_e2e.events, 'trial_valid', return_value=True):
            l2_e2e.adjudicate(dest, self.slots[0]['condition'], task)
        self.assertEqual(grader.call_args.args[0], Path(task['root']) / 'hidden/tests')

    def test_frozen_fixture_used_by_l1_prepare(self):
        fixture = self.base / 'fixture'
        fixture.mkdir()
        (fixture / 'README.md').write_text('frozen fixture')
        case = {'id': 'case-a', 'category': 'normal', 'prompt': 'inspect',
                'fixture': 'not-in-current-corpus', 'fixture_root': str(fixture)}
        dest = l1_trigger.prepare(case, self.run, 600)
        self.assertEqual((dest / 'project/README.md').read_text(), 'frozen fixture')

    def test_sealed_destination_is_rejected(self):
        (self.base / 'SEALED.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'sealed'):
            protocol.ensure_mutable(self.run)

    def test_observed_model_identity_needs_native_coverage(self):
        path = self.run / 'l2/task/full/t1/events.jsonl'
        put(path, {'type': 'message_end', 'message': {'role': 'assistant', 'provider': 'deepseek',
                                                     'model': 'deepseek-flash', 'api': 'openai-completions'}})
        evidence = protocol.observed_models(self.run, self.slots)
        self.assertTrue(evidence['complete'])
        self.assertEqual(evidence['identities'][0]['backend_revision'], 'NOT_REPORTED')
        put(path, {'type': 'message_end', 'message': {'role': 'assistant', 'model': 'alias-only'}})
        self.assertFalse(protocol.observed_models(self.run, self.slots)['complete'])
        for value in (None, [], 'invalid event'):
            put(path, value)
            self.assertFalse(protocol.observed_models(self.run, self.slots)['complete'])

    def test_l3_cli_never_launches_actor_or_probe(self):
        with patch.object(l2_e2e.pi_runner, 'run', side_effect=AssertionError('actor')), \
             patch.object(l2_e2e.pi_runner, 'environment', side_effect=AssertionError('probe')), \
             contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as result:
                main(['--run-dir', str(self.run), '--layer', 'l3'])
        self.assertEqual(result.exception.code, 2)
        self.assertEqual(list(self.run.iterdir()), [])

    def smoke_plan(self):
        artifacts = self.base / 'artifacts'
        with patch.object(runmod, 'runs_root', return_value=artifacts), \
             patch.object(runmod.pi_runner, 'run', side_effect=AssertionError('actor')), \
             patch.object(runmod.pi_runner, 'environment', side_effect=AssertionError('probe')), \
             contextlib.redirect_stdout(io.StringIO()):
            main(['--profile', 'smoke', '--dry-run'])
        return next(artifacts.iterdir())

    def test_smoke_resume_uses_saved_plan_and_does_not_rewrite_provenance(self):
        directory = self.smoke_plan()
        before = {name: (directory / name).read_bytes() for name in ('manifest.json', 'slots.json')}
        with patch.object(runmod.pi_runner, 'run', side_effect=AssertionError('actor')), \
             patch.object(runmod.pi_runner, 'environment', side_effect=AssertionError('probe')), \
             contextlib.redirect_stdout(io.StringIO()):
            main(['--run-dir', str(directory), '--dry-run'])
        self.assertEqual(before, {name: (directory / name).read_bytes() for name in before})
        self.assertEqual(len(json.loads(before['slots.json'])['slots']), 2)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(['--run-dir', str(directory), '--profile', 'standard', '--dry-run'])
        self.assertEqual(before['slots.json'], (directory / 'slots.json').read_bytes())

    def test_resume_rejects_runtime_drift_before_actor(self):
        directory = self.smoke_plan()
        skill = next((directory / 'runtime-full').rglob('SKILL.md'))
        skill.write_text(skill.read_text() + '\nchanged')
        with patch.object(runmod.pi_runner, 'run', side_effect=AssertionError('actor')), \
             contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(['--run-dir', str(directory), '--dry-run'])

    def test_incomplete_collection_does_not_evaluate_complete_quality_gates(self):
        contract = protocol.freeze_inputs(self.run, self.slots, runmod.compare.load_gates())
        put(self.run / 'slots.json', {'slots': self.slots})
        manifest = {'run_id': 'missing', 'created_utc': 'saved', 'experiment': contract}
        report = collect(self.run, [], SimpleNamespace(profile='smoke', judge=False), manifest)
        self.assertEqual(report['coverage']['layers']['l2']['scheduled'], 1)
        self.assertEqual(report['coverage']['layers']['l2']['recorded'], 0)
        self.assertTrue(all(g['missing'] for g in report['gates'] if g['layer'] in ('l2', 'l3')))


if __name__ == '__main__':
    unittest.main()
