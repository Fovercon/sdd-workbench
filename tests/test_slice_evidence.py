import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'skills/sdd-implement-slice/scripts/evidence.py'


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'project'
        self.root.mkdir()
        (self.root / 'design').mkdir()
        self.doc = self.root / 'design/tasks.md'
        self.doc.write_text('# Tasks\n', encoding='utf-8')
        self.log = self.root / 'my trace.md'
        self.log.write_text('# Existing trace\n', encoding='utf-8')
        self.src = self.root / 'jobs.py'
        self.src.write_text('a = 1\n', encoding='utf-8')
        (self.root / 'test_jobs.py').write_text('# tests\n', encoding='utf-8')

    def args(self, ident='s01-red-v1', code="print('ok')", options=()):
        return [sys.executable, '-B', str(SCRIPT), 'record', '--root', str(self.root),
                '--log', self.log.name, '--id', ident, '--source', 'jobs.py',
                '--source', 'test_jobs.py', '--from', 'design/tasks.md', *options,
                '--', sys.executable, '-B', '-c', code]

    def invoke(self, args, rc=0):
        p = subprocess.run(args, capture_output=True, timeout=12)
        self.assertEqual(p.returncode, rc, (p.stdout, p.stderr))
        self.assertTrue(p.stdout, (p.stdout, p.stderr))
        return json.loads(p.stdout)

    def record(self, ident='s01-red-v1', code="print('ok')", options=(), rc=0):
        return self.invoke(self.args(ident, code, options), rc)

    def verify(self, rc=0, *, summary=False):
        return self.invoke([sys.executable, '-B', str(SCRIPT), 'verify', '--root',
                            str(self.root), '--document', 'design/tasks.md',
                            *(['--summary'] if summary else [])], rc)

    def report_command(self, origin='design/tasks.md'):
        return [sys.executable, '-B', str(SCRIPT), 'verify', '--root', str(self.root),
                '--document', 'design/tasks.md', '--report-from', origin]

    def report(self, origin='design/tasks.md', rc=0, *, current=()):
        args = self.report_command(origin) + self.current_args(current)
        result = subprocess.run(args, capture_output=True, timeout=12)
        self.assertEqual(result.returncode, rc, (result.stdout, result.stderr))
        self.assertFalse(result.stderr)
        self.assertTrue(result.stdout)
        return result.stdout.decode('utf-8')

    @staticmethod
    def current_args(targets):
        return [argument for target in targets for argument in ('--current', target)]

    def select(self, *targets, rc=0, summary=False):
        return self.invoke(self.report_command()[:-2] + (['--summary'] if summary else [])
                           + self.current_args(targets), rc)

    def review_table_rows(self, report):
        heading, separator, *rows = report.splitlines()
        self.assertEqual(heading, '| Check | Exact command or source | Result | Currency / limitation |')
        self.assertEqual(separator, '|---|---|---|---|')
        cells = []
        for row in rows:
            self.assertTrue(row.startswith('| ') and row.endswith(' |'), row)
            columns = re.split(r'(?<!\\)\|', row[2:-2])
            self.assertEqual(len(columns), 4, row)
            cells.append(tuple(cell.strip() for cell in columns))
        return cells

    def add_link(self, result):
        with self.doc.open('a', encoding='utf-8') as f:
            f.write(result['link'] + '\n')

    def test_real_exits_binary_output_and_current_drift(self):
        bad = self.record(code="import os,sys; os.write(1,b'## sdd-check-trick\\n```\\n\\xff'); os.write(2,b'err\\xfe'); sys.exit(7)")
        self.assertEqual((bad['status'], bad['command_exit']), ('RECORDED', 7))
        self.assertIn('../my%20trace.md#sdd-check-s01-red-v1', bad['link'])
        self.add_link(bad)
        self.add_link(self.record('s01-green-v1'))
        data = [json.loads(line) for line in self.log.read_text('utf-8').splitlines() if line.startswith('{')]
        for stream, expected in [('stdout', b'## sdd-check-trick\n```\n\xff'), ('stderr', b'err\xfe')]:
            parts = [x['data'].encode('utf-8', 'surrogateescape') for x in data if x.get('type') == stream]
            self.assertIn(expected, b''.join(parts))
        links = self.verify()['links']
        self.assertEqual([x['command_exit'] for x in links], [7, 0])
        self.assertTrue(all(x['history'] == 'RECORDED' for x in links))
        self.assertEqual(links[0]['sources']['jobs.py'], 'MATCH')
        self.src.write_text('a = 2\n', encoding='utf-8')
        (self.root / 'test_jobs.py').unlink()
        links = self.verify()['links']
        self.assertEqual(links[0]['sources'], {'jobs.py':'CHANGED','test_jobs.py':'MISSING'})
        self.assertEqual(links[0]['history'], 'RECORDED')

    def test_bounded_output_tails_preserve_full_log_and_child_exit(self):
        out = b'initial stdout:' + b'A' * 21000 + b'out\xc3\xa9'
        err = b'initial stderr:' + b'B' * 9000 + b'err\xfe'
        child = ("import os,sys; os.write(1,b'initial stdout:'+b'A'*21000+b'out\\xc3\\xa9'); "
                 "os.write(2,b'initial stderr:'+b'B'*9000+b'err\\xfe'); sys.exit(23)")
        result = self.record(code=child)
        self.assertEqual(result['command_exit'], 23)
        rows = [json.loads(row) for row in self.log.read_text('utf-8').splitlines() if row.startswith('{')]
        for kind, data in [('stdout',out),('stderr',err)]:
            self.assertEqual(result[kind+'_tail'].encode('utf-8','surrogateescape'), data[-4096:])
            self.assertEqual(b''.join(row['data'].encode('utf-8','surrogateescape')
                                     for row in rows if row.get('type') == kind), data)

    def test_summary_keeps_each_record_target_and_actual_exit_without_writes(self):
        red = self.record(code='raise SystemExit(7)')
        green = self.record('s01-green-v1')
        self.add_link(red)
        self.add_link(red)
        self.add_link(green)
        with self.doc.open('a', encoding='utf-8') as stream:
            stream.write('[trace](../my%20trace.md#existing-trace)\n')
        before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        full = self.verify()
        result = self.verify(summary=True)
        self.assertEqual(set(full), {'status', 'links'})
        self.assertEqual(len(full['links']), 4)
        self.assertEqual({key:result[key] for key in ('status','links_checked','links')},
                         {'status':'VERIFIED', 'links_checked':4, 'links':[
            {'target':'../my%20trace.md#sdd-check-s01-red-v1', 'history':'RECORDED', 'command_exit':7},
            {'target':'../my%20trace.md#sdd-check-s01-red-v1', 'history':'RECORDED', 'command_exit':7},
            {'target':'../my%20trace.md#sdd-check-s01-green-v1', 'history':'RECORDED', 'command_exit':0}]})
        self.assertEqual({p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}, before)

    def test_summary_distribution_counts_omitted_and_duplicate_reference_occurrences(self):
        red = self.record(code='raise SystemExit(7)')
        self.add_link(red)
        self.add_link(red)
        self.add_link(self.record('s01-green-v1'))
        with self.doc.open('a', encoding='utf-8') as stream:
            stream.write('[trace](../my%20trace.md#existing-trace)\n'
                         '[again](../my%20trace.md#existing-trace)\n'
                         '[missing](../my%20trace.md#missing)\n')
        full = self.verify(2)
        result = self.verify(2, summary=True)
        self.assertIn('history_counts', result)
        self.assertEqual(result['history_counts'], {'RECORDED':3,'LINK_OK':2,'MISSING_ANCHOR':1})
        self.assertEqual(result['links_checked'], 6)
        self.assertEqual(sum(result['history_counts'].values()), result['links_checked'])
        self.assertEqual(len(result['links']), 4)
        self.assertEqual([(row['target'],row['command_exit']) for row in result['links']
                          if row['history']=='RECORDED'],
                         [('../my%20trace.md#sdd-check-s01-red-v1',7),
                          ('../my%20trace.md#sdd-check-s01-red-v1',7),
                          ('../my%20trace.md#sdd-check-s01-green-v1',0)])
        self.assertIn('omissions', result)
        self.assertEqual(result['omissions'], {
            'LINK_OK':{'whole_rows':2},
            'RECORDED':{'whole_rows':0, 'field_only_references':3,
                        'fields':['source_changes','sources']}})
        self.assertEqual(set(full['links'][0]) - set(result['links'][0]),
                         set(result['omissions']['RECORDED']['fields']))

    def test_summary_all_ordinary_links_remain_distinct_from_no_local_references(self):
        self.doc.write_text('[trace](../my%20trace.md#existing-trace)\n'
                            '[again](../my%20trace.md#existing-trace)\n', encoding='utf-8')
        result = self.verify(summary=True)
        self.assertIn('history_counts', result)
        self.assertEqual(result['history_counts'], {'LINK_OK':2})
        self.assertEqual(result['status'], 'VERIFIED')
        self.assertEqual(result['links_checked'], 2)
        self.assertEqual(result['links'], [])
        self.assertIn('omissions', result)
        self.assertEqual(result['omissions'], {
            'LINK_OK':{'whole_rows':2},
            'RECORDED':{'whole_rows':0, 'field_only_references':0, 'fields':[]}})

    def test_summary_keeps_execution_changes_even_after_current_source_is_restored(self):
        self.add_link(self.record(code="from pathlib import Path; Path('jobs.py').write_text('altered')"))
        self.src.write_text('a = 1\n', encoding='utf-8')
        result = self.verify(summary=True)
        item = result['links'][0]
        self.assertEqual(item['command_exit'], 0)
        self.assertEqual(item['sources'], {'jobs.py':'MATCH', 'test_jobs.py':'MATCH'})
        self.assertEqual(item['source_changes'], ['jobs.py'])
        self.assertIn('omissions', result)
        self.assertEqual(result['omissions']['RECORDED'],
                         {'whole_rows':0, 'field_only_references':0, 'fields':[]})

    def test_summary_keeps_current_drift_when_recorded_sources_did_not_change(self):
        self.add_link(self.record())
        self.src.write_text('a = 2\n', encoding='utf-8')
        (self.root/'test_jobs.py').unlink()
        result = self.verify(summary=True)
        self.assertEqual(result['status'], 'VERIFIED')
        self.assertEqual(result['links'][0]['source_changes'], [])
        self.assertEqual(result['links'][0]['sources'], {'jobs.py':'CHANGED', 'test_jobs.py':'MISSING'})
        self.assertEqual(result['links'][0]['history'], 'RECORDED')
        self.assertIn('omissions', result)
        self.assertEqual(result['omissions']['RECORDED'],
                         {'whole_rows':0, 'field_only_references':0, 'fields':[]})

    def test_summary_does_not_hide_broken_or_incomplete_evidence(self):
        self.add_link(self.record(code="print('original-value')"))
        self.add_link(self.record('interrupted', code='import time; time.sleep(10)',
                                  options=['--timeout','0.1'], rc=2))
        self.log.write_bytes(self.log.read_bytes().replace(b'original-value', b'tampered-value'))
        with self.doc.open('a', encoding='utf-8') as stream:
            stream.write('[missing](../my%20trace.md#missing)\n'
                         '[unsupported](\nmissing.md)\n'
                         '[trace](../my%20trace.md#existing-trace)\n')
        full = self.verify(2)
        result = self.verify(2, summary=True)
        self.assertEqual(result['status'], 'UNVERIFIED')
        self.assertEqual(result['links_checked'], 5)
        self.assertEqual({row['history'] for row in result['links']},
                         {'INVALID','INCOMPLETE','MISSING_ANCHOR','UNSUPPORTED'})
        self.assertIn('digest mismatch', next(row['error'] for row in result['links']
                                            if row['history']=='INVALID'))
        self.assertEqual(result['links'], [row for row in full['links'] if row['history']!='LINK_OK'])
        self.assertIn('history_counts', result)
        self.assertEqual(result['history_counts'], {'UNSUPPORTED':1,'INVALID':1,'INCOMPLETE':1,
                                                   'MISSING_ANCHOR':1,'LINK_OK':1})

    def test_summary_empty_document_and_top_level_errors_keep_failure_exit(self):
        result = self.verify(2, summary=True)
        self.assertEqual({key:result[key] for key in ('status','links_checked','links')},
                         {'status':'NO_LOCAL_REFERENCES', 'links_checked':0, 'links':[]})
        self.assertIn('history_counts', result)
        self.assertEqual(result['history_counts'], {})
        self.assertIn('omissions', result)
        self.assertEqual(result['omissions'], {
            'LINK_OK':{'whole_rows':0},
            'RECORDED':{'whole_rows':0, 'field_only_references':0, 'fields':[]}})
        self.doc.unlink()
        error = self.verify(2, summary=True)
        self.assertEqual(error['status'], 'ERROR')
        self.assertIn('error', error)
        self.assertNotIn('links', error)
        self.assertNotIn('history_counts', error)
        self.assertNotIn('omissions', error)

    def test_report_rebases_links_and_keeps_exits_and_current_paths(self):
        pipe = '|' if os.name != 'nt' else ''
        self.log = self.root / f'trace é [a](b){pipe}.md'
        self.log.write_text('# Trace\n', encoding='utf-8')
        special = f'input é [a](b) `tick`{pipe}.txt'
        (self.root / special).write_text('fixture', encoding='utf-8')
        old = self.record(
            code="from pathlib import Path; Path('child-runs.txt').open('a').write('ran\\n'); print('raw child stream')",
            options=['--source', special],
        )
        self.add_link(old)
        self.add_link({'link': old['link'].replace('(../', '(.././')})
        self.src.write_text('a = 2\n', encoding='utf-8')
        self.log = self.root / 'other trace.md'
        self.log.write_text('# Second trace\n', encoding='utf-8')
        self.add_link(self.record(code='raise SystemExit(7)'))
        (self.root / 'test_jobs.py').unlink()
        (self.root / 'design/reports').mkdir()
        origin = 'design/reports/review draft.md'
        receipt = self.root / origin
        receipt.write_text('# Review\n', encoding='utf-8')

        def inventory():
            return {p: (p.read_bytes(), p.stat().st_mode) for p in self.root.rglob('*') if p.is_file()}

        full_args = self.report_command()[:-2]
        full_before = subprocess.check_output(full_args)
        summary_before = subprocess.check_output(full_args + ['--summary'])
        before = inventory()
        report = self.report(origin)
        self.assertEqual(inventory(), before)
        self.assertEqual(subprocess.check_output(full_args), full_before)
        self.assertEqual(subprocess.check_output(full_args + ['--summary']), summary_before)
        self.assertEqual((self.root / 'child-runs.txt').read_text(), 'ran\n')
        self.assertNotIn('raw child stream', report)

        escaped_pipe = '%7C' if pipe else ''
        old_link = f'../../trace%20%C3%A9%20%5Ba%5D%28b%29{escaped_pipe}.md#sdd-check-s01-red-v1'
        new_link = '../../other%20trace.md#sdd-check-s01-red-v1'
        self.assertEqual(report.count(f']({old_link})'), 1)
        self.assertEqual(report.count(f']({new_link})'), 1)
        old_row, new_row = self.review_table_rows(report)
        self.assertIn(f']({old_link})', old_row[1])
        self.assertIn('Historical child exit `0`', old_row[2])
        self.assertIn('`jobs.py` CHANGED', old_row[3])
        escaped_path = special.replace('|', r'\|')
        self.assertIn(f'``{escaped_path}`` MATCH', old_row[3])
        self.assertIn(f']({new_link})', new_row[1])
        self.assertIn('Historical child exit `7`', new_row[2])
        self.assertIn('`jobs.py` MATCH', new_row[3])
        self.assertIn('`test_jobs.py` MISSING', new_row[3])
        self.assertNotIn('PASS', report)
        receipt.write_text(f'# Review\n\n## Verification Evidence\n\n{report}\n## Evidence Limits and Unknowns\n',
                           encoding='utf-8')
        reopened = self.invoke(full_args[:-1] + [origin])
        self.assertEqual([x['target'] for x in reopened['links']], [old_link, new_link])
        self.assertEqual([x['command_exit'] for x in reopened['links']], [0, 7])

    def test_report_keeps_recorded_start_end_differences_after_restore(self):
        self.add_link(self.record(code="from pathlib import Path; Path('jobs.py').write_text('changed')"))
        self.src.write_text('a = 1\n', encoding='utf-8')
        report = self.report()
        self.assertIn('`jobs.py` MATCH', report)
        self.assertIn('`test_jobs.py` MATCH', report)
        self.assertIn('Recorded start/end differences: `jobs.py`', report)

    def test_report_preserves_unavailable_file_status_and_read_diagnostic(self):
        self.add_link(self.record())
        self.src.chmod(0)
        self.addCleanup(self.src.chmod, 0o600)
        if os.access(self.src, os.R_OK):
            self.skipTest('Fixture must be unreadable to the current user')
        report = self.report()
        self.assertIn('`jobs.py` UNAVAILABLE', report)
        self.assertIn('Read diagnostics:', report)
        self.assertIn('`test_jobs.py` MATCH', report)
        self.assertIn('Historical child exit `0`', report)
        claim, = self.select('../my%20trace.md#sdd-check-s01-red-v1', rc=1)['current_selection']['claims']
        self.assertEqual(claim['status'], 'BLOCKED')
        self.assertIn('jobs.py: UNAVAILABLE', claim['reasons'])

    def test_report_keeps_broken_and_truncated_record_diagnostics(self):
        self.add_link(self.record(code="print('original')"))
        self.add_link(self.record('truncated'))
        text = self.log.read_text(encoding='utf-8').replace('original', 'tampered')
        self.log.write_text(text.removesuffix('```\n'), encoding='utf-8')
        with self.doc.open('a', encoding='utf-8') as stream:
            stream.write('[missing](../my%20trace.md#sdd-check-absent)\n'
                         '[missing file](../gone|file.md#sdd-check-original)\n'
                         '[bad](../../outside.md#sdd-check-original)\n'
                         '[unsupported](\nmissing.md)\n')
        report = self.report(rc=2)
        rows = self.review_table_rows(report)
        self.assertTrue(any(r'../gone\|file.md' in row[1] and '**MISSING_FILE**' == row[2] for row in rows))
        for token in ('UNVERIFIED', 'INVALID', 'Evidence digest mismatch', 'INCOMPLETE',
                      'MISSING_ANCHOR', 'MISSING_FILE', 'Reference escapes project', 'UNSUPPORTED'):
            self.assertIn(token, report)
        self.assertNotIn('Historical child exit', report)
        self.doc.write_text(report, encoding='utf-8')
        self.assertEqual(self.verify(2)['status'], 'NO_LOCAL_REFERENCES')

    def test_report_distinguishes_no_records_and_invalid_origin(self):
        self.assertIn('NO_LOCAL_REFERENCES', self.report(rc=2))
        self.doc.write_text('[ordinary](../my%20trace.md#existing-trace)\n', encoding='utf-8')
        ordinary = self.report()
        self.review_table_rows(ordinary)
        self.assertIn('No linked check records', ordinary)
        self.assertNotIn('PASS', ordinary)
        self.assertNotIn('Historical child exit', ordinary)
        for path in ('jobs.py', '../outside.md'):
            with self.subTest(path=path):
                self.assertIn('ERROR', self.report(path, rc=2))
        with self.assertRaises(subprocess.CalledProcessError) as cm:
            subprocess.check_output(self.report_command() + ['--summary'], stderr=subprocess.PIPE)
        self.assertEqual(cm.exception.returncode, 2)
        self.assertIn(b'not allowed with argument', cm.exception.stderr)

    def test_report_links_from_planned_origin_without_creating_it(self):
        self.add_link(self.record('original'))
        location = 'review/planned/future.md'
        report = self.report(location)
        self.assertIn('(../../my%20trace.md#sdd-check-original)', report)
        self.assertFalse((self.root / 'review').exists())

    def test_report_refuses_symlink_link_origin(self):
        outside = self.root.parent / 'outside.md'
        outside.write_text('# External\n', encoding='utf-8')
        origin = self.root / 'design/review.md'
        try:
            origin.symlink_to(outside)
        except OSError:
            self.skipTest('symlinks unavailable')
        self.assertIn('Symlink or reparse point', self.report('design/review.md', rc=2))
        parent = self.root / 'elsewhere'
        parent.symlink_to(outside.parent, target_is_directory=True)
        self.assertIn('Symlink or reparse point', self.report('elsewhere/planned.md', rc=2))
        self.assertEqual(outside.read_bytes(), b'# External\n')

    def test_current_rejects_historical_red_and_partial_green_accepts_whole_scope(self):
        self.add_link(self.record('s02-red', code='raise SystemExit(1)'))
        self.src.write_text('a = 2\n', encoding='utf-8')
        self.add_link(self.record('s02-green'))
        (self.root / 'test_jobs.py').write_text('# expanded tests\n', encoding='utf-8')
        self.add_link(self.record('whole-scope', code="from pathlib import Path; Path('observed').touch()"))
        prefix = '../my%20trace.md#sdd-check-'
        red, green, whole = (prefix + name for name in ('s02-red', 's02-green', 'whole-scope'))
        (self.root / 'observed').unlink()
        files = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

        full = self.verify()
        rejected = self.select(red, green, rc=1)
        self.assertEqual(rejected.pop('current_selection'), {
            'status': 'BLOCKED', 'claims': [
                {'target': red, 'status': 'BLOCKED', 'reasons': [
                    'Historical child exit 1', 'jobs.py: CHANGED', 'test_jobs.py: CHANGED']},
                {'target': green, 'status': 'BLOCKED', 'reasons': ['test_jobs.py: CHANGED']}]})
        self.assertEqual(rejected, full)
        accepted = self.select(whole, summary=True)
        self.assertEqual(accepted.pop('current_selection'), {'status': 'CONFIRMED', 'claims': [
            {'target': whole, 'status': 'CONFIRMED', 'reasons': []}]})
        self.assertEqual(accepted, self.verify(summary=True))
        report = self.report('design/review.md', current=(whole,))
        self.assertEqual(self.report('design/review.md', current=('auto',)), report)
        self.assertEqual(self.select('auto'), self.select(whole))
        self.assertEqual(self.select('auto', summary=True), self.select(whole, summary=True))
        rows = self.review_table_rows(report)
        self.assertEqual(sum(row[0] == 'Recorded check' for row in rows), 3)
        self.assertIn('Selected record file identities', report)
        self.assertIn('**CONFIRMED**', report)
        self.assertIn("Each selected record's declared files match its recorded start", report)
        self.assertIn('Whole-scope contract coverage, environment and independence require review', report)
        blocked_report = self.report(rc=1, current=(red,))
        self.assertIn('**BLOCKED**', blocked_report)
        self.assertIn('jobs.py: CHANGED', blocked_report)
        self.assertIn('Historical child exit `1`', blocked_report)
        self.assertNotIn('**CONFIRMED**', blocked_report)
        self.assertEqual({p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}, files)

    def test_current_rejects_nonzero_all_match_and_changes_during_a_restored_run(self):
        self.add_link(self.record('red', code='raise SystemExit(7)'))
        self.add_link(self.record('changed', code="from pathlib import Path; Path('jobs.py').write_text('different')"))
        self.src.write_text('a = 1\n', encoding='utf-8')
        base = '../my%20trace.md#sdd-check-'
        before = self.verify()
        self.assertTrue(all(set(row['sources'].values()) == {'MATCH'} for row in before['links']))
        red, changed = self.select(base + 'red', base + 'changed', rc=1)['current_selection']['claims']
        self.assertEqual(red['reasons'], ['Historical child exit 7'])
        self.assertEqual(changed['reasons'], ['Recorded start/end differences: jobs.py'])
        self.assertEqual(self.select('auto', rc=1)['current_selection'], {'status': 'BLOCKED', 'claims': []})
        report = self.report(rc=1, current=('auto',))
        self.assertIn('No linked records meet the selected file-identity check', report)
        self.assertIn('Recorded start/end differences: `jobs.py`', report)
        self.assertNotIn('**CONFIRMED**', report)
        (self.root / 'test_jobs.py').unlink()
        _, missing = self.select(base + 'red', base + 'changed', rc=1)['current_selection']['claims']
        self.assertIn('test_jobs.py: MISSING', missing['reasons'])

    def test_current_selects_only_saved_generated_records(self):
        linked = '../my%20trace.md#sdd-check-linked'
        self.add_link(self.record('linked'))
        self.record('not-linked')
        self.add_link({'link': '[ordinary](../my%20trace.md#existing-trace)'})
        choices = ('../my%20trace.md#sdd-check-not-linked', '../my%20trace.md#existing-trace',
                   'https://example.test/trace.md#sdd-check-linked', linked + '?unexpected',
                   '../../outside.md#sdd-check-linked')
        for target in choices:
            with self.subTest(target=target):
                result = self.select(target, rc=2)
                self.assertEqual(result['status'], 'VERIFIED')
                selection = result['current_selection']
                self.assertEqual(selection['status'], 'INVALID')
                claim, = selection['claims']
                self.assertEqual(claim['status'], 'INVALID')
                self.assertTrue(claim['reasons'])
        self.add_link({'link': '[dangling](../my%20trace.md#sdd-check-absent)'})
        selected = self.select(linked, rc=2)
        self.assertEqual(selected['status'], 'UNVERIFIED')
        self.assertEqual(selected['current_selection']['status'], 'INVALID')
        self.assertIn('MISSING_ANCHOR', self.select('../my%20trace.md#sdd-check-absent', rc=2)
                      ['current_selection']['claims'][0]['reasons'][0])
        self.doc.unlink()
        self.assertEqual(self.select(linked, rc=2)['current_selection']['status'], 'INVALID')

    def test_current_deduplicates_canonical_aliases_but_keeps_distinct_logs(self):
        self.add_link(self.record('original'))
        self.log = self.root / 'second.md'
        self.log.touch()
        self.add_link(self.record('original'))
        original = '../my%20trace.md#sdd-check-original'
        alias = '.././my%20trace.md#%73dd-check-original'
        self.add_link({'link': f'[alias]({alias})'})
        second = '../second.md#sdd-check-original'
        result = self.select(alias, original, alias, second)
        self.assertEqual(result['current_selection']['status'], 'CONFIRMED')
        self.assertEqual([row['target'] for row in result['current_selection']['claims']], [original, second])
        self.assertEqual(len(result['links']), 3)
        self.record('unlinked')
        self.assertEqual(self.select('auto')['current_selection'], result['current_selection'])

    def test_current_auto_rejects_multiple_selectors_and_preserves_reference_failures(self):
        self.add_link(self.record('original'))
        link = '../my%20trace.md#sdd-check-original'
        for targets in (('auto', link), (link, 'auto'), ('auto', 'auto')):
            with self.subTest(targets=targets):
                selection = self.select(*targets, rc=2)['current_selection']
                self.assertEqual(selection['status'], 'INVALID')
                self.assertIn('Use --current auto by itself', selection['claims'][0]['reasons'])
        self.add_link({'link': '[dangling](../my%20trace.md#sdd-check-absent)'})
        auto = self.select('auto', rc=2)
        self.assertEqual(auto['status'], 'UNVERIFIED')
        self.assertEqual(auto['current_selection']['status'], 'INVALID')

    def test_duplicate_id_never_reruns_and_digest_tampering_is_visible(self):
        self.add_link(self.record(code="print('original-value')"))
        prior = self.log.read_bytes()
        self.record(code="open('forbidden','w').close()", rc=2)
        self.assertEqual(self.log.read_bytes(), prior)
        self.assertFalse((self.root / 'forbidden').exists())
        self.log.write_bytes(prior.replace(b'original-value', b'tampered-value'))
        self.assertEqual(self.verify(2)['links'][0]['history'], 'INVALID')

    def test_actual_links_duplicate_missing_fences_and_external(self):
        self.add_link(self.record())
        with self.log.open('a',encoding='utf-8') as f:
            f.write('\n## sdd-check-s01-red-v1\n')
        with self.doc.open('a',encoding='utf-8') as f:
            f.write('[missing](../my%20trace.md#missing)\n[gone](gone.md)\n'
                    '[plain](../my%20trace.md#existing-trace)\n'
                    '`[example](ignored.md)`\n~~~\n[fake](ignored.md)\n~~~\n[web](https://example.org)\n')
        links = self.verify(2)['links']
        self.assertEqual([x['history'] for x in links], ['AMBIGUOUS','MISSING_ANCHOR','MISSING_FILE','LINK_OK'])

    def test_nested_receipt_continuation_reports_missing_anchor(self):
        good = '[log](../my%20trace.md#existing-trace)'
        failed = '[post-repair](../my%20trace.md#bad-repair)'
        self.doc.write_text(f'{good}\n\n- Repair\n  - Observed exit 0. Raw record:\n'
                            f'    {failed}\n', encoding='utf-8')
        self.assertEqual([link['history'] for link in self.verify(2)['links']],
                         ['LINK_OK', 'MISSING_ANCHOR'])

    def test_code_formatted_link_labels_are_checked(self):
        good = '[log](../my%20trace.md#existing-trace)'
        for label in ('`sdd-check-s01`', '``sdd-check-s01``', '`[raw label]`'):
            with self.subTest(label=label):
                self.doc.write_text(f'{good}\n[{label}](../my%20trace.md#missing)\n'
                                    '`[literal example](absent.md)`\n', encoding='utf-8')
                self.assertEqual([link['history'] for link in self.verify(2)['links']],
                                 ['LINK_OK', 'MISSING_ANCHOR'])

    def test_code_labels_keep_reference_identity(self):
        self.doc.write_text('[log](../my%20trace.md#existing-trace)\n'
                            '[`missing`][target]\n[`shortcut`]\n'
                            '[target]: ../my%20trace.md#missing\n'
                            '[`shortcut`]: ../my%20trace.md#missing-too\n', encoding='utf-8')
        self.assertEqual([link['history'] for link in self.verify(2)['links']],
                         ['LINK_OK', 'MISSING_ANCHOR', 'MISSING_ANCHOR'])

    def test_link_titles_and_empty_labels_do_not_hide_missing_targets(self):
        for citation in ("[check](../my%20trace.md#missing 'receipt')",
                         '[check](../my%20trace.md#missing (receipt))',
                         '[](../my%20trace.md#missing)'):
            with self.subTest(citation=citation):
                self.doc.write_text('[log](../my%20trace.md#existing-trace)\n'+citation,
                                    encoding='utf-8')
                self.assertEqual([link['history'] for link in self.verify(2)['links']],
                                 ['LINK_OK', 'MISSING_ANCHOR'])

    def test_unsupported_multiline_link_prevents_verified_status(self):
        self.doc.write_text('[log](../my%20trace.md#existing-trace)\n'
                            '[check](\n../my%20trace.md#missing)\n', encoding='utf-8')
        result = self.verify(2)
        self.assertEqual(result['status'], 'UNVERIFIED')
        self.assertIn('UNSUPPORTED', [link['history'] for link in result['links']])

    def test_escaped_backticks_do_not_hide_a_live_link(self):
        for count in (1, 2, 3):
            with self.subTest(backslashes=count):
                escape = '\\' * count
                self.doc.write_text('[log](../my%20trace.md#existing-trace)\n'
                                    f'{escape}`[check](../my%20trace.md#missing){escape}`\n',
                                    encoding='utf-8')
                histories = [link['history'] for link in self.verify(2 if count % 2 else 0)['links']]
                self.assertEqual(histories, ['LINK_OK', 'MISSING_ANCHOR'] if count % 2 else ['LINK_OK'])

    def test_list_containers_exclude_real_code_and_keep_ordered_continuations(self):
        good = '[log](../my%20trace.md#existing-trace)'
        code = '[literal example](not-a-real-document.md)'
        text = (f'    {code}\n\n'
                f'10. Stage\n    * Receipt\n      {good}\n'
                f'      `{code}`\n\n          {code}\n\n'
                f'      ```md\n      {code}\n      ```\n'
                f'    + Another check\n      {good}\n\n'
                f'Next section.\n\n    {code}\n\n{good}\n')
        self.doc.write_text(text, encoding='utf-8')
        self.assertEqual([link['history'] for link in self.verify()['links']], ['LINK_OK'] * 3)

    def test_indented_paragraph_and_quoted_fences(self):
        good = '[log](../my%20trace.md#existing-trace)'
        code = '[example](missing.md)'
        self.doc.write_text(f'Raw record follows on the next line:\n    {good}\n\n'
                            f'> - In a quote\n>   - Nested receipt\n>     {good}\n'
                            f'>     ~~~md\n>     {code}\n>     ~~~\n\n'
                            f'> ~~~\n> {code}\n\n{good}\n', encoding='utf-8')
        self.assertEqual([link['history'] for link in self.verify()['links']], ['LINK_OK'] * 3)

    def test_source_changed_during_check(self):
        note = self.record(code="from pathlib import Path; Path('jobs.py').write_text('altered')")
        self.assertEqual(note['source_changes'], ['jobs.py'])
        self.add_link(note)
        fact = self.verify()['links'][0]
        self.assertEqual(fact['source_changes'], ['jobs.py'])
        self.assertEqual(fact['sources']['jobs.py'], 'CHANGED')

    def test_timeout_is_incomplete_and_retry_uses_new_id(self):
        bad = self.record(code="import time; print('started',flush=True); time.sleep(20)", options=['--timeout','0.3'], rc=2)
        self.assertEqual(bad['status'], 'INCOMPLETE')
        self.add_link(bad)
        self.assertEqual(self.verify(2)['links'][0]['history'], 'INCOMPLETE')
        self.record(rc=2)
        self.add_link(self.record('next'))
        self.assertEqual(self.verify(2)['links'][1]['history'], 'RECORDED')

    def test_open_ordinary_markdown_fence_refuses_before_execution(self):
        self.log.write_bytes(b'Existing text\n  ````python\n  ```\n')
        prior = self.log.read_bytes()
        self.record(code="open('forbidden','w').close()",rc=2)
        self.assertEqual(prior,self.log.read_bytes())
        self.assertFalse((self.root/'forbidden').exists())

    def test_concurrent_lock_and_abrupt_termination(self):
        # No child process is left alive when the helper itself is killed.
        script = "import pathlib,time; pathlib.Path('ready').touch(); p=pathlib.Path('release');\nwhile not p.exists(): time.sleep(.02)"
        child = subprocess.Popen(self.args(code=script),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            deadline=time.monotonic()+6
            # Windows byte-range locks reject reads of the locked log as well.
            while not (self.root/'ready').exists() and time.monotonic()<deadline:
                if child.poll() is not None: break
                time.sleep(.03)
            self.assertIsNone(child.poll())
            self.assertTrue((self.root/'ready').exists())
            self.record('other', code="open('forbidden','w').close()",rc=2)
            self.assertFalse((self.root/'forbidden').exists())
            child.kill()
            child.communicate(timeout=4)
        finally:
            (self.root/'release').touch()
            if child.poll() is None: child.kill()
            child.communicate(timeout=4)
        self.record(rc=2)
        next_note=self.record('resumed')
        self.doc.write_text('[original](../my%20trace.md#sdd-check-s01-red-v1)\n'+next_note['link'],encoding='utf-8')
        self.assertEqual([x['history'] for x in self.verify(2)['links']],['INCOMPLETE','RECORDED'])

    def test_paths_do_not_escape_or_follow_symlinks(self):
        outside = self.root.parent/'outside.md'
        outside.write_text('private',encoding='utf-8')
        for option,value in [('--log','../outside.md'),('--source','../outside.md'),('--from','../outside.md')]:
            args=self.args(code="open('forbidden','w').close()")
            args[args.index(option)+1]=value
            self.invoke(args,2)
        self.assertFalse((self.root/'forbidden').exists())
        self.assertEqual(outside.read_bytes(),b'private')
        self.doc.write_text('[outside](../../outside.md#private)',encoding='utf-8')
        self.assertEqual(self.verify(2)['links'][0]['history'],'INVALID')
        try: (self.root/'linked.md').symlink_to(outside)
        except OSError: self.skipTest('symlinks unavailable')
        for option in ['--log','--source']:
            args=self.args();args[args.index(option)+1]='linked.md';self.invoke(args,2)
        self.assertEqual(outside.read_bytes(),b'private')

    def test_reference_links_and_shortcuts_resolve_from_definitions(self):
        self.add_link(self.record())
        with self.doc.open('a',encoding='utf-8') as f:
            f.write('[bad link][my BUG]\n[alias][]\n[shortcut]\n'
                    '[my bug]: ../wrong.md#missing\n'
                    '[alias]: <../my%20trace.md#existing-trace>\n'
                    '[shortcut]: ../my%20trace.md#sdd-check-s01-red-v1 "old proof"\n')
        items=self.verify(2)['links']
        self.assertEqual([x['history'] for x in items], ['RECORDED','MISSING_FILE','LINK_OK','RECORDED'])

    def test_source_replaced_by_symlink_keeps_historical_evidence(self):
        self.add_link(self.record())
        self.src.unlink()
        try: self.src.symlink_to(self.root.parent/'not-in-project')
        except OSError: self.skipTest('symlinks unavailable')
        item=self.verify()['links'][0]
        self.assertEqual(item['history'],'RECORDED')
        self.assertEqual(item['sources']['jobs.py'],'CHANGED')
        self.assertEqual(self.verify(summary=True)['links'][0], item)
        self.assertIn('jobs.py', item['source_errors'])

    @unittest.skipUnless(os.name=='posix','Signal handling applies to POSIX termination')
    def test_sigterm_cleans_up_direct_child(self):
        code = "import time; from pathlib import Path; print('ready',flush=True); time.sleep(.70); Path('late').touch()"
        child = subprocess.Popen(self.args(code=code),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            deadline=time.monotonic()+4
            while b'"stdout"' not in self.log.read_bytes() and time.monotonic()<deadline:
                time.sleep(.02)
            self.assertIn(b'"stdout"',self.log.read_bytes())
            child.terminate()
            output,errors=child.communicate(timeout=3)
            self.assertEqual(child.returncode,2,(output,errors))
            self.assertEqual(json.loads(output)['status'],'INCOMPLETE')
            time.sleep(.72)
            self.assertFalse((self.root/'late').exists())
        finally:
            if child.poll() is None: child.kill()
            child.communicate(timeout=3)

    def test_crlf_markdown_transfer_preserves_escaped_native_bytes(self):
        self.add_link(self.record(code="import os; os.write(1,b'line\\r\\nend')"))
        self.log.write_bytes(self.log.read_bytes().replace(b'\r\n',b'\n').replace(b'\n',b'\r\n'))
        self.assertEqual(self.verify()['links'][0]['history'],'RECORDED')

    def test_ordinary_closure_can_be_followed_without_helper_links(self):
        self.doc.write_text('[slice closure](../my%20trace.md#existing-trace)',encoding='utf-8')
        self.assertEqual(self.verify()['links'][0]['history'],'LINK_OK')
        self.doc.write_text('[external](https://example.org)',encoding='utf-8')
        self.assertEqual(self.verify(2)['status'],'NO_LOCAL_REFERENCES')

    def test_resigned_malformed_metadata_is_invalid(self):
        self.add_link(self.record())
        template = self.log.read_text(encoding='utf-8').splitlines(keepends=True)
        start, end = (next(i for i,line in enumerate(template) if line.startswith('{"type":"'+kind+'"'))
                      for kind in ('start','end'))
        def line(obj):
            return json.dumps(obj,separators=(',',':'),ensure_ascii=True)+'\n'
        for which,field,value in [(start,'schema',True),(start,'argv','python'),
                                  (start,'argv',[42]),(start,'id','s01_bad'),
                                  (start,'started_at',True),(end,'ended_at',42)]:
            with self.subTest(field=field,value=value):
                lines=template.copy()
                metadata=json.loads(lines[which])
                metadata[field]=value
                lines[which]=line(metadata)
                if field=='id':
                    lines=[r.replace('## sdd-check-s01-red-v1','## sdd-check-s01_bad') for r in lines]
                    self.doc.write_text('[x](../my%20trace.md#sdd-check-s01_bad)',encoding='utf-8')
                else:
                    self.doc.write_text('[x](../my%20trace.md#sdd-check-s01-red-v1)',encoding='utf-8')
                footer=json.loads(lines[end])
                del footer['sha256']
                footer['sha256']=hashlib.sha256((''.join(lines[start:end])+line(footer)).encode()).hexdigest()
                lines[end]=line(footer)
                self.log.write_text(''.join(lines),encoding='utf-8')
                self.assertEqual(self.verify(2)['links'][0]['history'],'INVALID')

    def test_uncreated_sources_and_link_origin(self):
        self.src.unlink()
        self.doc.unlink()
        red = self.record(code="import sys; sys.exit(1)")
        self.assertFalse(self.doc.exists())
        self.add_link(red)
        first = self.verify()['links'][0]
        self.assertEqual(first['sources']['jobs.py'], 'MISSING')
        self.src.write_text('implemented',encoding='utf-8')
        self.assertEqual(self.verify()['links'][0]['sources']['jobs.py'],'CHANGED')
        self.assertEqual(self.verify()['links'][0]['history'],'RECORDED')

    def test_ordinary_heading_aliases_and_no_markdown_links_in_code(self):
        self.add_link(self.record())
        with self.log.open('a',encoding='utf-8') as f:
            f.write('\n## Notes\n\n## Notes\n\nOverview\n--------\n')
        with self.doc.open('a',encoding='utf-8') as f:
            f.write('[second](../my%20trace.md#notes-1)\n[first](../my%20trace.md#notes)\n'
                    '[setext](../my%20trace.md#overview)\n')
        self.assertEqual([x['history'] for x in self.verify()['links']],
                         ['RECORDED','LINK_OK','LINK_OK','LINK_OK'])

    def test_external_in_place_edit_is_not_successfully_sealed(self):
        code = "with open('my trace.md','a') as f: f.write('manual concurrent note\\n')"
        result = self.record(code=code, rc=2)
        self.assertIn('manual concurrent note',self.log.read_text())
        self.assertIn('modifi',result['error'].lower())

    def test_start_failure_and_ordinary_dangling_links_preserved(self):
        args = self.args()
        del args[args.index('--')+1:]
        args.append(str(self.root/'missing-program'))
        hit = self.invoke(args,2)
        self.assertEqual(hit['status'],'INCOMPLETE')
        self.add_link(hit)
        self.assertEqual(self.verify(2)['links'][0]['history'],'INCOMPLETE')

    @unittest.skipUnless(os.name=='posix','Unix permits renaming an open locked file')
    def test_replaced_log_reports_conflict_and_preserves_replacement(self):
        code = "from pathlib import Path; p=Path('my trace.md'); p.rename('retained.md'); p.write_text('replacement')"
        result=self.record(code=code,rc=2)
        self.assertIn('replac',result['error'].lower())
        self.assertEqual(self.log.read_text(), 'replacement')
        self.assertNotIn('"type":"end"',(self.root/'retained.md').read_text())
