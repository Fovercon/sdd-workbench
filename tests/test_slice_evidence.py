import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'skills/sdd-implement-slice/scripts/evidence.py'
FACTS_START = b'<!-- sdd-evidence-facts:start -->'
FACTS_END = b'<!-- sdd-evidence-facts:end -->'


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

    def publish_command(self, report='design/review.md', document='design/tasks.md', *, check=False):
        return [sys.executable, '-B', str(SCRIPT), 'publish', '--root', str(self.root),
                '--document', document, '--report-from', report, *(['--check'] if check else [])]

    def test_publish_appends_current_table_and_only_replaces_managed_bytes(self):
        self.add_link(self.record())
        report = self.root / 'design/review.md'
        prefix = b'# Review\r\n\r\nHuman judgment: accept\t \r\n'
        suffix = b'\r\n## Limits\r\nIndependent review pending\t'
        report.write_bytes(prefix)
        if os.name != 'nt':
            report.chmod(0o640)
        mode = stat.S_IMODE(report.stat().st_mode)
        expected = self.report('design/review.md', current=('auto',)).encode('utf-8')
        expected = expected.replace(b'\n', b'\r\n')
        result = self.invoke(self.publish_command() + ['--current', 'auto'])
        self.assertEqual(result['status'], 'PUBLISHED')
        self.assertEqual(result['report'], 'design/review.md')
        self.assertEqual(result['current_selection']['status'], 'CONFIRMED')
        self.assertTrue(result['updated'])
        block = FACTS_START + b'\r\n' + expected + FACTS_END + b'\r\n'
        self.assertEqual(report.read_bytes(), prefix + b'\r\n' + block)
        report.write_bytes(prefix + b'\r\n' + block.replace(b'MATCH', b'changed by hand', 1) + suffix)
        self.assertTrue(self.invoke(self.publish_command())['updated'])
        self.assertEqual(report.read_bytes(), prefix + b'\r\n' + block + suffix)
        self.assertEqual(stat.S_IMODE(report.stat().st_mode), mode)
        before = report.stat()
        self.assertFalse(self.invoke(self.publish_command())['updated'])
        self.assertEqual(report.stat().st_mtime_ns, before.st_mtime_ns)

    def test_publish_check_uses_same_document_in_memory_and_never_opens_for_write(self):
        self.add_link(self.record())
        args = self.publish_command('design/./tasks.md')
        self.invoke(args)
        self.doc.write_bytes(self.doc.read_bytes() + b'\nHuman judgment updated.\n')
        expected = self.doc.read_bytes()
        code = """
import os, runpy, sys
def readonly(event, args):
    creates_file = event == 'open' and args[2] & (os.O_CREAT | os.O_WRONLY | os.O_RDWR)
    if creates_file or event in ('os.mkdir', 'os.remove', 'os.rename', 'fcntl.flock'):
        raise AssertionError((event, args))
sys.addaudithook(readonly)
sys.argv[:] = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""
        result = self.invoke(args[:2] + ['-c', code] + args[2:] + ['--check'])
        self.assertEqual(result['status'], 'MATCH')
        self.assertIs(result.get('facts_match'), True)
        self.assertFalse(result['updated'])
        self.assertEqual(self.doc.read_bytes(), expected)

    def test_publish_check_reports_missing_or_tampered_facts_without_repair(self):
        self.add_link(self.record())
        report = self.root / 'design/review.md'
        result = self.invoke(self.publish_command(check=True), 1)
        self.assertEqual(result['status'], 'STALE')
        self.assertIs(result.get('facts_match'), False)
        self.assertFalse(report.exists())
        self.invoke(self.publish_command())
        tampered = report.read_bytes().replace(b'Historical child exit `0`', b'Historical child exit `9`')
        report.write_bytes(tampered)
        result = self.invoke(self.publish_command(check=True), 1)
        self.assertEqual(result['status'], 'STALE')
        self.assertIs(result.get('facts_match'), False)
        self.assertEqual(report.read_bytes(), tampered)

    def test_publish_retains_historical_exit_and_updates_blocked_facts_on_source_drift(self):
        self.add_link(self.record())
        self.invoke(self.publish_command())
        report = self.root / 'design/review.md'
        old = report.read_bytes()
        self.src.write_text('a = 2\n', encoding='utf-8')
        result = self.invoke(self.publish_command(check=True), 1)
        self.assertEqual(result['current_selection']['status'], 'BLOCKED')
        self.assertEqual(report.read_bytes(), old)
        result = self.invoke(self.publish_command(), 1)
        self.assertTrue(result['updated'])
        self.assertIn(b'`jobs.py` CHANGED', report.read_bytes())
        self.assertIn(b'Historical child exit `0`', report.read_bytes())
        self.assertIn(b'**BLOCKED**', report.read_bytes())
        exact = report.read_bytes()
        tampered = exact.replace(b'Historical child exit `0`', b'Historical child exit `99`', 1)
        for facts, expected in ((exact, True), (tampered, False)):
            with self.subTest(facts_match=expected):
                report.write_bytes(facts)
                result = self.invoke(self.publish_command(check=True), 1)
                self.assertEqual(result['status'], 'BLOCKED')
                self.assertEqual(result['current_selection']['status'], 'BLOCKED')
                self.assertEqual(report.read_bytes(), facts)
                self.assertIs(result.get('facts_match'), expected)

    def test_publish_invalid_record_updates_diagnostic_and_stays_nonzero(self):
        self.add_link(self.record())
        self.invoke(self.publish_command())
        report = self.root / 'design/review.md'
        old = report.read_bytes()
        self.log.write_bytes(self.log.read_bytes().replace(b'print(\'ok\')', b'print(\'no\')'))
        result = self.invoke(self.publish_command(check=True), 2)
        self.assertEqual(result['current_selection']['status'], 'INVALID')
        self.assertIs(result.get('facts_match'), False)
        self.assertEqual(report.read_bytes(), old)
        result = self.invoke(self.publish_command(), 2)
        self.assertTrue(result['updated'])
        self.assertIn(b'Evidence digest mismatch', report.read_bytes())
        self.assertNotIn(b'**CONFIRMED**', report.read_bytes())
        self.assertIs(self.invoke(self.publish_command(check=True), 2).get('facts_match'), True)

    def test_publish_ignores_its_own_links_when_original_citation_is_removed(self):
        original = self.record()
        self.add_link(original)
        args = self.publish_command('design/tasks.md')
        self.invoke(args)
        cover, block = self.doc.read_bytes().split(FACTS_START, 1)
        self.assertIn(b'#sdd-check-s01-red-v1', block)
        self.doc.write_bytes(cover.replace(original['link'].encode('ascii'), b'') + FACTS_START + block)
        result = self.invoke(args + ['--check'], 2)
        self.assertEqual(result['current_selection']['status'], 'INVALID')
        result = self.invoke(args, 2)
        self.assertTrue(result['updated'])
        self.assertIn(b'**NO_LOCAL_REFERENCES**', self.doc.read_bytes())
        self.assertNotIn(b'#sdd-check-s01-red-v1', self.doc.read_bytes())

    def test_publish_ignores_old_facts_through_case_insensitive_input_alias(self):
        alias = self.doc.with_name('Tasks.md')
        if not alias.exists() or not alias.samefile(self.doc):
            self.skipTest('requires a case-insensitive directory')
        original = self.record()
        self.add_link(original)
        args = self.publish_command('design/tasks.md', 'design/Tasks.md')
        self.invoke(args)
        with_old_facts = self.doc.read_bytes().replace(original['link'].encode('ascii'), b'', 1)
        self.doc.write_bytes(with_old_facts)
        self.assertEqual(self.invoke(args + ['--check'], 2)['status'], 'INVALID')
        self.assertEqual(self.doc.read_bytes(), with_old_facts)
        self.assertTrue(self.invoke(args, 2)['updated'])
        self.assertNotIn(b'#sdd-check-s01-red-v1', self.doc.read_bytes())

    def test_publish_refuses_report_declared_as_linked_record_source(self):
        report = self.root / 'design/review.md'
        source = b'# Report is also tested input\n'
        report.write_bytes(source)
        first = self.record()
        second = self.record('s01-different', options=('--source', 'design/review.md'))
        self.add_link(first)
        self.add_link(second)
        self.assertFalse(self.invoke(self.publish_command(), 2)['updated'])
        self.assertEqual(report.read_bytes(), source)
        self.log.write_bytes(self.log.read_bytes().replace(b'"id":"s01-different"', b'"id":"s01-tampered!"'))
        self.assertFalse(self.invoke(self.publish_command(), 2)['updated'])
        self.assertEqual(report.read_bytes(), source)

    def test_publish_rejects_unsupported_citation_before_touching_declared_source(self):
        report = self.root / 'design/review.md'
        source = b'# Tested report\r\n'
        report.write_bytes(source)
        if os.name != 'nt':
            report.chmod(0o640)
        mode = stat.S_IMODE(report.stat().st_mode)
        cited = self.record(options=('--source', 'design/review.md'))
        multiline = cited['link'].replace('](', '](\n', 1)
        good = self.record('s01-other')['link']
        for prefix in ('', '[ordinary](../jobs.py)\n' + good + '\n'):
            self.doc.write_text(prefix + multiline + '\n', encoding='utf-8')
            for check in (True, False):
                with self.subTest(mixed=bool(prefix), check=check):
                    report.write_bytes(source)
                    result = self.invoke(self.publish_command(check=check), 2)
                    self.assertEqual(report.read_bytes(), source)
                    self.assertEqual(stat.S_IMODE(report.stat().st_mode), mode)
                    self.assertEqual(result['status'], 'INVALID')
                    self.assertFalse(result['updated'])
                    self.assertIsNone(result['current_selection'])
                    self.assertNotIn('facts_match', result)

    def test_publish_protects_declared_sources_of_ambiguous_records(self):
        report = self.root / 'design/review.md'
        original = b'# Declared source\n'
        report.write_bytes(original)
        self.add_link(self.record(options=('--source', 'design/review.md')))
        record_text = self.log.read_bytes().split(b'## sdd-check-s01-red-v1', 1)[1]
        with self.log.open('ab') as stream:
            stream.write(b'\n## sdd-check-s01-red-v1' + record_text)
        self.assertFalse(self.invoke(self.publish_command(), 2)['updated'])
        self.assertEqual(report.read_bytes(), original)

    def test_publish_refuses_report_with_unresolved_record_provenance(self):
        report = self.root / 'design/review.md'
        original = b'# Declared source\n'
        report.write_bytes(original)
        self.add_link(self.record(options=('--source', 'design/review.md')))
        recorded = self.log.read_bytes()
        for damaged in (
            recorded.replace(b'{"type":"start"', b'!{"type":"start"', 1),
            recorded.replace(b'## sdd-check-s01-red-v1', b'##  sdd-check-s01-red-v1', 1),
            b'# Lost check record\n',
        ):
            with self.subTest(damaged=damaged[:85]):
                self.log.write_bytes(damaged)
                self.assertFalse(self.invoke(self.publish_command(), 2)['updated'])
                self.assertEqual(report.read_bytes(), original)
                self.assertEqual(self.log.read_bytes(), damaged)

    def test_publish_refuses_report_reachable_through_declared_source_symlink(self):
        report = self.root / 'design/review.md'
        source_directory = self.root / 'tested'
        source_directory.mkdir()
        tested = source_directory / report.name
        tested.write_text('# Original tested source\n', encoding='utf-8')
        self.add_link(self.record(options=('--source', 'tested/review.md')))
        tested.unlink()
        original = b'# Judgment to preserve\n'
        report.write_bytes(original)
        try:
            tested.symlink_to(report)
        except OSError as exc:
            self.skipTest(str(exc))
        p = subprocess.run(self.publish_command(), capture_output=True, timeout=12)
        self.assertEqual(report.read_bytes(), original)
        self.assertEqual(p.returncode, 2, (p.stdout, p.stderr))
        self.assertFalse(json.loads(p.stdout)['updated'])

    def test_publish_refuses_missing_report_reachable_through_declared_source_ancestor(self):
        report = self.root / 'design/review.md'
        source_directory = self.root / 'tested'
        source_directory.mkdir()
        tested = source_directory / report.name
        tested.write_text('# Original tested source\n', encoding='utf-8')
        self.add_link(self.record(options=('--source', 'tested/review.md')))
        tested.unlink()
        source_directory.rmdir()
        try:
            source_directory.symlink_to(report.parent, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        p = subprocess.run(self.publish_command(), capture_output=True, timeout=12)
        self.assertFalse(report.exists())
        self.assertEqual(p.returncode, 2, (p.stdout, p.stderr))
        self.assertFalse(json.loads(p.stdout)['updated'])

    def test_publish_refuses_log_targets_even_without_a_citation_to_that_log(self):
        self.add_link(self.record())
        original = self.log.read_bytes()
        self.invoke(self.publish_command(self.log.name), 2)
        self.assertEqual(self.log.read_bytes(), original)
        orphan = self.root / 'orphan.md'
        orphan.write_bytes(original)
        self.invoke(self.publish_command(orphan.name), 2)
        self.assertEqual(orphan.read_bytes(), original)

    def test_publish_preserves_unlinked_html_wrapped_record_log(self):
        record = self.record()
        archive = self.root / 'archived.md'
        original = b'<details>\n\n' + self.log.read_bytes() + b'\n</details>\n'
        archive.write_bytes(original)
        self.doc.write_text('[passing check](../archived.md#sdd-check-s01-red-v1)\n', encoding='utf-8')
        self.assertEqual(self.select('auto')['current_selection']['status'], 'CONFIRMED')

        self.doc.write_text(record['link'] + '\n', encoding='utf-8')
        for check in (True, False):
            with self.subTest(check=check):
                result = subprocess.run(self.publish_command(archive.name, check=check),
                                        capture_output=True, timeout=12)
                self.assertEqual(archive.read_bytes(), original)
                self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
                data = json.loads(result.stdout)
                self.assertEqual(data['status'], 'INVALID')
                self.assertFalse(data['updated'])

    def test_publish_refuses_symlink_and_hardlink_targets(self):
        self.add_link(self.record())
        report = self.root / 'design/review.md'
        before = self.log.read_bytes()
        for link in (report.symlink_to, lambda p: os.link(p, report)):
            with self.subTest(link=link):
                try:
                    link(self.log)
                except OSError as exc:
                    self.skipTest(str(exc))
                try:
                    self.assertFalse(self.invoke(self.publish_command(), 2)['updated'])
                    self.assertEqual(self.log.read_bytes(), before)
                finally:
                    report.unlink()

    def test_publish_refuses_unsafe_paths_and_unreadable_inputs(self):
        self.add_link(self.record())
        report = self.root / 'design/review.md'
        for target in ('../outside.md', 'missing/review.md', 'design'):
            with self.subTest(target=target):
                self.assertFalse(self.invoke(self.publish_command(target), 2)['updated'])
        self.assertFalse((self.root.parent / 'outside.md').exists())
        self.assertFalse((self.root / 'missing').exists())
        self.doc.write_bytes(b'\xff')
        self.assertFalse(self.invoke(self.publish_command(), 2)['updated'])
        self.assertFalse(report.exists())

    def test_publish_refuses_damaged_or_hidden_markers(self):
        self.add_link(self.record())
        report = self.root / 'design/review.md'
        pair = FACTS_START + b'\n' + FACTS_END + b'\n'
        fixtures = (FACTS_START + b'\n', FACTS_END + b'\n' + pair,
                    FACTS_END + b'\n' + FACTS_START + b'\n', pair * 2,
                    b'```md\n' + pair + b'```\n', b'```md\n', b'<!-- open comment\n' + pair,
                    b'> ~~~\n> ' + FACTS_START + b'\n> ' + FACTS_END + b'\n> ~~~\n',
                    b'    ' + FACTS_START + b'\n    ' + FACTS_END + b'\n',
                    b'`' + FACTS_START + b'`\n' + FACTS_END + b'\n',
                    b'<pre>\n' + pair + b'</pre>\n',
                    FACTS_START[:-1] + b'\n' + FACTS_END + b'\n')
        for before in fixtures:
            with self.subTest(before=before):
                report.write_bytes(before)
                self.assertFalse(self.invoke(self.publish_command(), 2)['updated'])
                self.assertEqual(report.read_bytes(), before)

    def test_publish_preserves_marker_example_inside_nested_html_code(self):
        self.add_link(self.record())
        report = self.root / 'design/review.md'
        for opening in (b'<div class="with > inside"><pre>',
                        b'<div>Example:<pre>',
                        b'<div><code>example</code><pre>',
                        b'<div>\nExample: `<pre>`',
                        b'<div>\n- Example <pre>',
                        b'<div>\n```\n<pre>\n```'):
            with self.subTest(opening=opening):
                before = opening + b'\n' + FACTS_START + b'\nHuman example.\n' + FACTS_END + b'\n</pre></div>\n'
                report.write_bytes(before)
                result = subprocess.run(self.publish_command(), capture_output=True, timeout=12)
                self.assertEqual(report.read_bytes(), before)
                self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
                self.assertFalse(json.loads(result.stdout)['updated'])

    def test_publish_refuses_managed_markers_inside_raw_html_block(self):
        self.add_link(self.record())
        report = self.root / 'design/review.md'
        original = b'<div>Example markup\n' + FACTS_START + b'\nHuman example\n' + FACTS_END + b'\n</div>\n'
        report.write_bytes(original)
        result = subprocess.run(self.publish_command(), capture_output=True, timeout=12)
        self.assertEqual(report.read_bytes(), original)
        self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
        self.assertFalse(json.loads(result.stdout)['updated'])

    def test_publish_does_not_append_in_an_unterminated_region(self):
        self.add_link(self.record())
        report = self.root / 'design/review.md'
        for original in (b'<div title="unterminated\n', b'<div>\nHuman note\n', b'```md\n'):
            with self.subTest(original=original):
                report.write_bytes(original)
                result = subprocess.run(self.publish_command(), capture_output=True, timeout=12)
                self.assertEqual(report.read_bytes(), original)
                self.assertEqual(result.returncode, 2, (result.stdout, result.stderr))
                self.assertFalse(json.loads(result.stdout)['updated'])

    def test_publish_check_preserves_markdown_inline_html_literals(self):
        report = self.root / 'design/review.md'
        report.write_bytes(b'# Review\n\n<div>Ordinary HTML</div>\n\n'
                           b'The literal `<pre>` stands for a code example.\n')
        options = ()
        if os.name != 'nt':
            literal_source = '<pre>.md'
            (self.root / literal_source).write_text('# Source\n', encoding='utf-8')
            options = ('--source', literal_source)
        self.add_link(self.record(options=options))
        self.invoke(self.publish_command())
        published = report.read_bytes()
        if options:
            self.assertIn(b'`<pre>.md` MATCH', published)
        self.assertEqual(self.invoke(self.publish_command(check=True))['status'], 'MATCH')
        self.assertEqual(report.read_bytes(), published)

    def test_publish_does_not_replace_report_changed_during_atomic_write(self):
        self.add_link(self.record())
        report = self.root / 'design/review.md'
        report.write_bytes(b'# Original judgment\n')
        code = """
import os, pathlib, runpy, sys
sync = os.fsync
def append_concurrent_edit(fd):
    sync(fd)
    with pathlib.Path(sys.argv[sys.argv.index('--root') + 1], 'design/review.md').open('ab') as f:
        f.write(b'Decision revised.\\n')
os.fsync = append_concurrent_edit
sys.argv[:] = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""
        args = self.publish_command()
        self.assertFalse(self.invoke(args[:2] + ['-c', code] + args[2:], 2)['updated'])
        self.assertEqual(report.read_bytes(), b'# Original judgment\nDecision revised.\n')
        self.assertEqual(set(report.parent.iterdir()), {self.doc, report})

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
