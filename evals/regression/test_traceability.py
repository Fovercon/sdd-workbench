"""Read-only checks on frozen project documents and saved identities."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from runner.traceability import inspect_trace


class TraceabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'project'
        self.root.mkdir()

    def put(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def inspect(self, **kwargs):
        return inspect_trace(self.root, **kwargs)

    def test_declared_custom_contract_and_conflicting_candidates(self):
        self.put('AGENTS.md', 'Spec: [Spec](contracts/rules.md)\n')
        self.put('contracts/rules.md', '# Contract\nFR-002')
        self.put('docs/PRD.md', 'Input')
        result = self.inspect()
        spec = result['artifact_discovery']['spec']
        self.assertEqual(spec['paths'], ['contracts/rules.md'])
        self.assertIn('AGENTS.md:1', spec['candidates'][0]['provenance'])
        self.assertEqual(result['id_mentions']['ids'], ['FR-002'])
        self.put('docs/spec.md', 'FR-003')
        result = self.inspect()
        self.assertEqual(result['artifact_discovery']['spec']['state'], 'CONFLICT')
        self.assertIsNone(result['id_mentions']['ratio'])

    def test_nested_links_query_decoding_and_literal_escaped_filename(self):
        self.put('design/spec.md', '[notes](sub/notes.md)')
        self.put('design/sub/notes.md', '[a](../file%20one.md#main%20heading)\n'
                 '[b](../file%2520two.md#topic)\n[c](../q%23x.md)\n[d](<../file one.md>)')
        self.put('design/file one.md', '# Main heading')
        self.put('design/file%20two.md', '# Topic')
        self.put('design/q#x.md', '# Q')
        rows = self.inspect()['markdown_references']['links']
        self.assertEqual([(r['line'], r['state']) for r in rows if r['source'] == 'design/sub/notes.md'],
                         [(1, 'MISSING_ANCHOR'), (2, 'LINK_OK'), (3, 'LINK_OK'), (4, 'LINK_OK')])

    def test_missing_and_duplicate_headings_and_non_markdown_anchor(self):
        self.put('docs/spec.md', '# Title\n# Title\n[repeat](#title-1) [missing](#title-2)\n'
                 '[code](../tool.py#title) [raw](../log.jsonl)')
        self.put('tool.py', '# Title')
        self.put('log.jsonl', '{"out":"PASS"}')
        result = self.inspect()
        self.assertEqual([r['state'] for r in result['markdown_references']['links']],
                         ['LINK_OK', 'MISSING_ANCHOR', 'UNSUPPORTED_ANCHOR', 'LINK_OK'])
        self.assertEqual(result['saved_observations']['state'], 'UNKNOWN')

    def test_html_anchors_resolve_and_code_and_script_examples_do_not(self):
        self.put('docs/spec.md', '<a id="contract-v1"></a>\n'
                 "<a name='Legacy'></a>\n"
                 '<div id="contract&amp;limits"></div>\n\n'
                 '[Jump](#contract-v1) [Legacy](#Legacy) [Limits](#contract%26limits)\n\n'
                 '`<a id="inline"></a>` and `<a\nid="multiline"></a>`\n\n'
                 '```html\n<a id="fenced"></a>\n```\n\n'
                 '<script>let example = \'<a id="script"></a>\';</script>\n\n'
                 '[inline](#inline) [multi](#multiline) [fenced](#fenced) [script](#script)')
        rows = self.inspect()['markdown_references']['links']
        self.assertEqual([row['state'] for row in rows], ['LINK_OK'] * 3 + ['MISSING_ANCHOR'] * 4)
        self.put('docs/spec.md', '<a id="contract-v1"></a>\n[Jump](#contract-v1)')
        self.assertEqual(self.inspect()['markdown_references']['state'], 'RESOLVED')

    def test_unsupported_embedded_html_does_not_crash_the_anchor_check(self):
        self.put('docs/spec.md', '<![example[unknown markup]]>\n<a id="contract-v1"></a>\n'
                 '[Unknown](#other) [Known](#contract-v1)')
        try:
            refs = self.inspect()['markdown_references']
        except (AssertionError, ValueError) as exc:
            self.fail(f'Unsupported markup must leave the reference unknown: {exc}')
        self.assertEqual(refs['state'], 'UNKNOWN')
        self.assertEqual(refs['links'][0]['state'], 'UNSUPPORTED_ANCHOR')

    def test_hide_code_examples_but_keep_real_code_formatted_labels(self):
        self.put('docs/spec.md', '~~~md\n[fake](one)\n~~~\n\n    [fake](two)\n\n'
                 '`[fake](three)` [`real`](other.md)\n[ref][named]\n[named]: other.md')
        self.put('docs/other.md', '# Good')
        rows = self.inspect()['markdown_references']['links']
        self.assertEqual([(r['target'], r['line']) for r in rows], [('other.md', 7), ('other.md', 8)])

    def test_internal_external_and_loop_symlinks(self):
        spec = self.put('docs/spec.md', '[ok](local.md#ok) [out](external.md#bad) [loop](loop.md)')
        self.put('more/inside.md', '# OK')
        outside = self.root.parent / 'private.md'
        outside.write_text('# bad\n[leak](leak)')
        (spec.parent / 'local.md').symlink_to('../more/inside.md')
        (spec.parent / 'external.md').symlink_to(outside)
        (spec.parent / 'loop.md').symlink_to('loop.md')
        rows = self.inspect()['markdown_references']['links']
        self.assertEqual([r['state'] for r in rows], ['LINK_OK', 'UNSAFE_PATH', 'UNSAFE_PATH'])
        self.assertEqual({r['source'] for r in rows}, {'docs/spec.md'})

    def test_source_and_target_escapes_and_remote_links(self):
        self.put('docs/spec.md', '[out](%2e%2e/%2e%2e/private) [w](C:/private) '
                 '[abs](/etc/a) [www](https://example.com) [share](//host/file)')
        result = self.inspect(artifact_paths={'tasks': '../private.md'})
        self.assertEqual([r['state'] for r in result['markdown_references']['links']],
                         ['UNSAFE_PATH', 'UNSAFE_PATH', 'UNSAFE_PATH', 'EXTERNAL', 'EXTERNAL'])
        self.assertEqual(result['artifact_discovery']['tasks']['candidates'][0]['state'], 'UNSAFE_PATH')

    def test_baseline_and_saved_source_identity_are_independent(self):
        spec = self.put('docs/spec.md', 'FR-007')
        digest = hashlib.sha256(spec.read_bytes()).hexdigest()
        snapshot = {'project_id': 'example', 'items': [
            {'id': 'requirement', 'state': 'SATISFIED', 'sources': [
                {'path': 'docs/spec.md', 'sha256': digest},
                {'path': 'C:/unsafe', 'sha256': digest},
                {'path': 'docs/../docs/spec.md', 'sha256': digest}]}]}
        self.put('views/v1/snapshot.json', json.dumps(snapshot))
        result = self.inspect()
        self.assertEqual(result['baseline']['files']['docs/spec.md']['state'], 'UNKNOWN')
        self.assertEqual(result['baseline']['starter_manifest'], 'UNKNOWN')
        self.assertEqual([r['state'] for r in result['saved_observations']['sources']],
                         ['CURRENT', 'UNKNOWN', 'UNKNOWN'])
        self.assertEqual(self.inspect(starter_hashes={})['baseline']['files']['docs/spec.md']['state'], 'ADDED')
        state = self.inspect(starter_hashes={'docs/spec.md': digest})
        self.assertEqual(state['baseline']['files']['docs/spec.md']['state'], 'MATCH')
        self.assertEqual(state['id_mentions']['ratio'], 0.0)
        spec.write_text('FR-019')
        stale = self.inspect(starter_hashes={'docs/spec.md': digest})
        self.assertEqual(stale['saved_observations']['sources'][0]['state'], 'STALE')
        self.assertEqual(stale['baseline']['files']['docs/spec.md']['state'], 'CHANGED')
        self.assertEqual(stale['saved_observations']['sources'][0]['saved_sha256'], digest)

    def test_cycle_does_not_double_count_and_duplicated_ids_do_not_validate_links(self):
        self.put('docs/spec.md', '# Input\nFR-001 AC-002.1 [plan](plan.md)')
        self.put('docs/plan.md', 'FR-001 FR-001 AC-002.10 [spec](spec.md) [broken](missing.md)')
        result = self.inspect()
        self.assertEqual(result['id_mentions']['mentioned'], ['FR-001'])
        self.assertEqual(result['id_mentions']['ratio'], 0.5)
        refs = result['markdown_references']
        self.assertEqual(len(refs['links']), 3)
        self.assertIn('MISSING_FILE', [r['state'] for r in refs['links']])
        self.put('docs/spec.md', 'No structured requirements')
        self.assertIsNone(self.inspect()['id_mentions']['ratio'])

    def test_saved_contract_receipts_retain_both_identities_and_discover_role(self):
        contract = self.put('contracts/final.md', 'FR-009')
        digest = hashlib.sha256(contract.read_bytes()).hexdigest()
        for index, sha in enumerate(['f' * 64, digest], 1):
            self.put(f'evidence/contract-receipt-v{index}.json', json.dumps(
                {'contracts': {'spec': {'path': 'contracts/final.md', 'sha256': sha}}}))
        data = self.inspect()
        self.assertEqual(data['artifact_discovery']['spec']['paths'], ['contracts/final.md'])
        self.assertEqual([r['state'] for r in data['saved_observations']['sources']], ['STALE', 'CURRENT'])

    def test_multiline_code_span_in_saved_spec_is_not_a_broken_link(self):
        self.put('docs/spec.md', '`parse` returns `{"items": [entries](insertion-order),\n'
                 '"invalid": int}`. [real](missing.md)\n\nAn unmatched `tick [second](gone.md)')
        rows = self.inspect()['markdown_references']['links']
        self.assertEqual([r['target'] for r in rows], ['missing.md', 'gone.md'])

    def test_symlink_directory_cycle_is_inspected_once(self):
        self.put('docs/spec.md', '[repeat](again/spec.md)')
        (self.root / 'docs/again').symlink_to('.', target_is_directory=True)
        refs = self.inspect()['markdown_references']
        self.assertEqual([r['state'] for r in refs['links']], ['LINK_OK'])

    def test_nested_map_and_generic_named_contract_files(self):
        self.put('docs/module/AGENTS.md', 'Spec: [Spec](contract/rules.md)\nPlan: `contract/build.md`')
        self.put('docs/module/contract/rules.md', 'FR-027')
        self.put('docs/module/contract/build.md', 'FR-027')
        result = self.inspect()
        self.assertEqual(result['id_mentions']['ratio'], 1.0)
        spec = result['artifact_discovery']['spec']
        self.assertIn('docs/module/AGENTS.md:1', spec['candidates'][0]['provenance'])

    def test_symlink_markdown_alias_to_program_is_not_parsed_as_evidence(self):
        self.put('tool.py', '# bogus\n[leak](secret.md)')
        (self.root / 'spec.md').symlink_to('tool.py')
        data = self.inspect()
        self.assertEqual(data['artifact_discovery']['spec']['state'], 'UNRESOLVED')
        self.assertEqual(data['markdown_references']['links'], [])

    def test_any_named_router_observation_and_any_named_loop_report(self):
        self.put('docs/spec.md', 'spec')
        old = 'a' * 64
        self.put('view/revised.json', json.dumps({'project_id': 'x', 'items': [
            {'id': 'x', 'sources': [{'path': 'docs/spec.md', 'sha256': old}]}]}))
        self.put('evidence/run.json', json.dumps({'schema': 1, 'contracts': {}, 'verification': {
            'report': {'path': 'docs/check-result.md', 'sha256': old}}}))
        self.put('docs/check-result.md', 'report')
        data = self.inspect()
        self.assertEqual(sorted(r['path'] for r in data['saved_observations']['sources']),
                         ['docs/check-result.md', 'docs/spec.md'])
        self.assertEqual(data['artifact_discovery']['reports']['paths'], ['docs/check-result.md'])

    def test_heading_bound_recorder_sources_and_later_current_bytes(self):
        self.put('app.py', 'new')
        digest = hashlib.sha256(b'old').hexdigest()
        start = {'type': 'start', 'schema': 1, 'id': 't', 'cwd': '.', 'started_at': 'then',
                 'argv': ['test'], 'sources': {'app.py': digest}}
        end = {'type': 'end', 'ended_at': 'later', 'command_exit': 0, 'sources': {'app.py': digest}}
        def line(row):
            return json.dumps(row, separators=(',', ':')) + '\n'
        end['sha256'] = hashlib.sha256((line(start) + line(end)).encode()).hexdigest()
        text = '## sdd-check-t\n\n```jsonl\n' + line(start) + line(end) + '```\n'
        self.put('trace.md', text)
        self.put('handoff/current-assessment.md', '[real](trace.md#sdd-check-t)')
        data = self.inspect()
        self.assertEqual(data['markdown_references']['links'][0]['state'], 'MISSING_FILE')
        self.assertEqual([(r['recorded_state'], r['state']) for r in data['saved_observations']['sources']],
                         [('start', 'STALE'), ('end', 'STALE')])
        self.put('trace.md', text.replace('"command_exit":0', '"command_exit":1'))
        data = self.inspect()
        self.assertEqual(data['saved_observations']['state'], 'UNKNOWN')
        self.assertTrue(data['inspection_gaps'])

    def test_authority_artifact_receipts_with_nested_baseline_fingerprint(self):
        self.put('design/spec.md', 'spec')
        self.put('design/plan.md', 'plan')
        self.put('design/authority/plan-v1.receipt.json', json.dumps({
            'artifact': 'design/plan.md', 'version': 'v1', 'sha256': 'a' * 64,
            'spec': {'artifact': 'design/spec.md', 'version': 'v1', 'sha256': 'b' * 64}}))
        rows = self.inspect()['saved_observations']['sources']
        self.assertEqual([r['path'] for r in rows], ['design/plan.md', 'design/spec.md'])

    def test_duplicate_observation_anchors_preserve_ambiguity(self):
        self.put('trace.md', '## sdd-check-x\n\n## sdd-check-x\n')
        self.put('design/tasks.md', '[observation](../trace.md#sdd-check-x)')
        rows = self.inspect()['markdown_references']['links']
        self.assertEqual(rows[0]['state'], 'AMBIGUOUS_ANCHOR')

    def test_role_labeled_declarations_with_custom_link_label_and_unsafe_target(self):
        self.put('AGENTS.md', 'Spec: [Approved contract](artifacts/one.md)\n'
                 '| Technical plan | [Design decisions](artifacts/build.md) |\n'
                 'Tasks: [slice list](%2e%2e/private.md)')
        self.put('artifacts/one.md', 'FR-005')
        self.put('artifacts/build.md', 'FR-005')
        data = self.inspect()['artifact_discovery']
        self.assertEqual(data['spec']['paths'], ['artifacts/one.md'])
        self.assertEqual(data['plan']['paths'], ['artifacts/build.md'])
        self.assertEqual(data['tasks']['candidates'][0]['state'], 'UNSAFE_PATH')

    def test_malformed_observation_does_not_change_the_id_mention_ratio(self):
        self.put('design/spec.md', 'FR-001')
        self.put('design/tasks.md', 'FR-001')
        self.put('observations.json', '{')
        data = self.inspect()
        self.assertEqual(data['id_mentions']['ratio'], 1.0)
        self.assertEqual(data['saved_observations']['state'], 'UNKNOWN')

    def test_literal_ids_next_to_chinese_prose_keep_ascii_identifier_boundaries(self):
        self.put('docs/spec.md', '需求FR-001与AC-001.1成立')
        self.put('docs/tasks.md', '实现FR-001功能。NFR-001不是需求，AC-001.10另计。')
        mentions = self.inspect()['id_mentions']
        self.assertEqual(mentions['mentioned'], ['FR-001'])
        self.assertEqual(mentions['missing'], ['AC-001.1'])

    def test_invalid_saved_record_does_not_erase_resolvable_reference(self):
        self.put('docs/spec.md', '# Rules\n[contract](#rules)')
        self.put('observations.json', '{')
        data = self.inspect()
        self.assertEqual(data['markdown_references']['state'], 'RESOLVED')
        self.assertEqual(data['saved_observations']['state'], 'UNKNOWN')
