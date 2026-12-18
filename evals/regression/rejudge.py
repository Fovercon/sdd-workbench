#!/usr/bin/env python3
"""Offline L1 rejudgment or measurement review from a saved run."""
import argparse
import datetime
import hashlib
import json
import os
import re
import stat
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runner import (assessment, claims, compare, events, l1_trigger, l2_e2e, l3_process, paths,
                    protocol, reporting, runtime, traceability)
from runner.paths import ROOT, runs_root


def rejudge(source, output, *, measurements=False):
    if Path(output).is_symlink():
        raise FileExistsError(f'Derived output already exists: {output}')
    source, output = Path(source).resolve(), Path(output).resolve()
    if output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError('Derived output must be outside the source run')
    if output.is_relative_to(ROOT):
        raise ValueError('Derived output must be outside the repository')
    for ancestor in output.parents:
        if os.path.lexists(ancestor / 'SEALED.json'):
            bundle = 'source bundle' if source.is_relative_to(ancestor) else 'bundle'
            raise ValueError(f'Derived output must be outside the sealed {bundle}: {ancestor}')
    reporting.ensure_writable_run(output)  # All modes guard before any derived write.
    if output.exists():
        raise FileExistsError(f'Derived output already exists: {output}')
    if measurements:
        return _review_measurements(source, output)
    source, output = Path(source).resolve(), Path(output).resolve()
    if output == source or source in output.parents:
        raise ValueError('Derived output must be outside the source run')
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    slots = json.loads((source / 'slots.json').read_text(encoding='utf-8'))['slots']
    for slot in slots:
        if slot['kind'] == 'l1' and not re.fullmatch(r'[a-z0-9][a-z0-9-]*', slot['case']['id']):
            raise ValueError('Invalid L1 case id')
    snapshot = runtime.snapshot_hash(source / 'runtime-full')
    if manifest.get('snapshot_hash') and manifest['snapshot_hash'] != snapshot['total']:
        raise ValueError('Source runtime differs from its recorded snapshot')
    output.mkdir(parents=True, exist_ok=False)
    hashes, results = {}, []

    def record(path):
        hashes[path.relative_to(source).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()

    record(source / 'slots.json')
    record(source / 'manifest.json')
    for slot in slots:
        if slot['kind'] != 'l1':
            continue
        case = slot['case']  # historical expectation, never today's edited corpus
        trial = source / 'l1' / case['id']
        if not (trial / 'result.json').is_file():
            continue
        for name in ('result.json', 'events.jsonl'):
            record(trial / name)
        for name in ('invocation.json', 'process-result.json'):
            if (trial / name).is_file():
                record(trial / name)
        parsed = events.parse(trial / 'events.jsonl')
        old_result = json.loads((trial / 'result.json').read_text(encoding='utf-8'))
        fired = events.detect_skills(parsed, source / 'runtime-full', trial / 'project')
        result = {'case': case['id'], 'category': case['category'],
                  **l1_trigger.score(case, fired, parsed['final_text']),
                  'valid_trial': l1_trigger.trial_valid(old_result.get('exit_code'), parsed),
                  'native_status': parsed['native_status'], 'usage': parsed['usage'],
                  'parse_errors': parsed['parse_errors'], 'unknown_types': parsed['unknown_types'],
                  'unclassified_shell_calls': len(parsed.get('unclassified_reads', []))}
        results.append(result)
        dest = output / 'l1' / case['id']
        dest.mkdir(parents=True)
        (dest / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                        encoding='utf-8')
    provenance = {'source': str(source), 'source_run_id': manifest['run_id'],
                  'scope': 'L1 detector/scoring only; original cases; no actor rerun',
                  'source_files': hashes,
                  'runtime_hash': snapshot,
                  'scorer_files': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in
                      (Path(__file__), Path(events.__file__), Path(l1_trigger.__file__),
                       Path(runtime.__file__), Path(protocol.__file__), Path(compare.__file__),
                       Path(assessment.__file__), Path(reporting.__file__))}}
    (output / 'provenance.json').write_text(json.dumps(provenance, ensure_ascii=False, indent=2),
                                          encoding='utf-8')
    aggregate = l1_trigger.aggregate(results)
    coverage = protocol.coverage(source, slots)
    metrics = protocol.complete_metrics({'l1': aggregate}, coverage)
    report = {'run_id': output.name, 'profile': 'offline-rejudge', 'manifest': manifest,
              'l1': {'aggregate': aggregate}, 'l2': None, 'l3': None,
              'coverage': coverage, 'protocol_verification': {'state': 'NOT_APPLICABLE', 'reasons': ['Offline L1 detector calibration']},
              'gates': compare.evaluate_gates(metrics),
              'optimization_hints': [provenance['scope']], 'comparison': None}
    if (source / 'report.json').is_file():
        report['original_gates'] = json.loads((source / 'report.json').read_text(encoding='utf-8')).get('gates', [])
    reporting.write_report(output, report)  # no index mutation or baseline acceptance
    return report


def _sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _source_inventory(source):
    """Hash archive files without descending through links in saved projects."""
    files, directories = {}, set()

    def scan(directory, in_project=False):
        for path in directory.iterdir():
            rel = path.relative_to(source)
            name = rel.as_posix()
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                if not in_project:
                    raise ValueError(f'Unexpected archive symlink: {name}')
                files[name] = {'symlink': os.readlink(path)}
            elif stat.S_ISREG(mode):
                files[name] = _sha256(path)
            elif stat.S_ISDIR(mode):
                directories.add(name)
                project = (path.name == 'project' and
                           (rel.parts[0], len(rel.parts)) in (('l1', 3), ('l2', 5)))
                scan(path, in_project or project)
            else:
                raise ValueError(f'Unexpected special archive file: {name}')

    scan(source)
    return files, directories


def _slot_paths(slots):
    def slug(value, label):
        if not isinstance(value, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]*', value):
            raise ValueError(f'Invalid {label} id: {value!r}')
        return value

    paths = {}
    for slot in slots:
        kind = slot.get('kind')
        if kind == 'l1':
            parts = [kind, slug(slot['case']['id'], 'L1 case')]
        elif kind == 'l2':
            trial = slot.get('trial')
            if type(trial) is not int or trial < 1:
                raise ValueError(f'Invalid L2 trial: {trial!r}')
            parts = [kind, slug(slot['task']['id'], 'L2 task'),
                     slug(slot['condition']['id'], 'L2 condition'), f't{trial}']
        else:
            raise ValueError(f'Invalid slot kind: {kind!r}')
        slot_id = ':'.join(parts)
        if slot.get('id', slot_id) != slot_id:
            raise ValueError(f'Invalid slot id: expected {slot_id}')
        path = Path(*parts)
        if path in paths:
            raise ValueError(f'Duplicate slot: {slot_id}')
        paths[path] = slot
    return paths


def _telemetry(rows):
    cost = l2_e2e.cost_details(rows)
    tokens = [cost[name + '_total'] for name in ('fresh_input', 'cache_read', 'cache_write', 'output')]
    return {'n_slots': len(rows), **cost,
            'tokens_total': sum(tokens) if all(n is not None for n in tokens) else None}


def _review_measurements(source, output):
    source, requested_output = Path(source).resolve(), Path(output)
    output = requested_output.resolve()
    if output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError('Derived output must be outside the source run')
    for ancestor in output.parents:
        if os.path.lexists(ancestor / 'SEALED.json'):
            bundle = 'source bundle' if source.is_relative_to(ancestor) else 'bundle'
            raise ValueError(f'Derived output must be outside the sealed {bundle}: {ancestor}')
    if requested_output.is_symlink() or output.exists():
        raise FileExistsError(f'Derived output already exists: {requested_output}')
    if output.is_relative_to(ROOT):
        raise ValueError('Derived output must be outside the repository')

    files, directories = _source_inventory(source)
    for name in ('manifest.json', 'slots.json', 'report.json'):
        if name not in files:
            raise ValueError(f'Missing archive input: {name}')
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    original = json.loads((source / 'report.json').read_text(encoding='utf-8'))
    slots = _slot_paths(json.loads((source / 'slots.json').read_text(encoding='utf-8'))['slots'])
    if not slots:
        raise ValueError('Source run has no recorded slots')
    if 'runtime-full' not in directories:
        raise ValueError('Source run is missing the frozen runtime directory')
    snapshot = runtime.snapshot_hash(source / 'runtime-full')
    expected_snapshot = manifest.get('snapshot_hash')
    if expected_snapshot and expected_snapshot != snapshot['total']:
        raise ValueError('Source runtime differs from its recorded snapshot')
    original_gates = original['gates']
    frozen_gates = [{**gate, 'value': gate['threshold']} for gate in original_gates]
    scorer_paths = [Path(__file__).resolve(), *(Path(module.__file__).resolve() for module in
                    (assessment, claims, compare, events, l2_e2e, l3_process, paths, protocol, reporting, runtime, traceability))]
    scorer_files = {path.relative_to(Path(__file__).resolve().parent).as_posix(): _sha256(path)
                    for path in scorer_paths}

    rows, checks, l2_rows, conditions = {}, {}, [], {}
    for rel, slot in sorted(slots.items()):
        trial = source / rel
        result_key = (rel / 'result.json').as_posix()
        for name in ('events.jsonl', 'result.json'):
            if (rel / name).as_posix() not in files:
                raise ValueError(f'Incomplete slot {rel.as_posix()}: missing {name}')
        row = json.loads((trial / 'result.json').read_text(encoding='utf-8'))
        parsed = events.parse(trial / 'events.jsonl')
        row.update(usage=parsed['usage'], native_status=parsed['native_status'],
                   original_result={'path': result_key, 'sha256': files[result_key]})
        if slot['kind'] == 'l2':
            if (rel / 'project').as_posix() not in directories:
                raise ValueError(f'Incomplete slot {rel.as_posix()}: missing project')
            task, condition, trial_id = rel.parts[1:]
            if (row['task'], row['condition'], row['trial']) != (task, condition, trial_id):
                raise ValueError(f'Invalid saved result identity: {result_key}')
            row['kind'] = slot['task'].get('kind', 'code')
            row = l2_e2e.separate_scores(row)
            conditions[condition] = slot['condition']
            l2_rows.append(row)
            checks[rel] = l3_process.inspect_slot(trial, row)
        elif row['case'] != slot['case']['id']:
            raise ValueError(f'Invalid saved result identity: {result_key}')
        rows[rel] = row

    scope = 'Offline measurement review of recorded slots, saved task scores, native logs and final projects'
    review = {'source': str(source), 'source_run_id': manifest['run_id'],
              'source_report_sha256': files['report.json'], 'scope': scope,
              'actor_calls': 0, 'grader_calls': 0, 'original_scores_preserved': True}
    report = {'run_id': output.name, 'profile': 'offline-measurement-review', 'measurement_schema': 2,
              'manifest': manifest, 'l1': original.get('l1'),
              'l2': {'aggregate': l2_e2e.aggregate(l2_rows, list(conditions.values()))} if l2_rows else None,
              'l3': {'aggregate': l3_process.aggregate(list(checks.values()))} if checks else None,
              'original_gates': original_gates, 'measurement_review': review,
              'telemetry': _telemetry(list(rows.values())), 'comparison': None}
    report['coverage'] = protocol.coverage(source, list(slots.values()))
    report['protocol_verification'] = {'state': 'NOT_APPLICABLE',
                                     'reasons': ['Offline derived measurements retain historical task scores']}
    report['model_evidence'] = protocol.observed_models(source, list(slots.values()))
    report['assessment'] = assessment.build(list(slots.values()),
        [row for rel, row in rows.items() if rel.parts[0] == 'l1'], l2_rows, report['coverage'])
    report['gates'] = compare.evaluate_gates(protocol.complete_metrics(compare.metric_layers(report), report['coverage']), frozen_gates) if frozen_gates else []
    if _source_inventory(source) != (files, directories):
        raise ValueError('Source run changed during measurement replay')
    if any(_sha256(path) != expected for path, expected in zip(scorer_paths, scorer_files.values())):
        raise ValueError('Scorer source changed during measurement replay')
    provenance = {**review, 'source_files': dict(sorted(files.items())),
                  'source_directories': sorted(directories), 'source_integrity_verified': True,
                  'runtime_hash': snapshot, 'runtime_snapshot_verified': bool(expected_snapshot),
                  'scorer_files': scorer_files}

    output.mkdir(parents=True, exist_ok=False)
    for rel, row in rows.items():
        dest = output / rel
        dest.mkdir(parents=True)
        _write_json(dest / 'result.json', row)
        if rel in checks:
            _write_json(dest / 'diagnostic.json', checks[rel])
    _write_json(output / 'provenance.json', provenance)
    reporting.write_report(output, report)
    return report


def _write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--measurements', action='store_true',
                        help='replay all recorded measurement layers without rerunning actors or graders')
    parser.add_argument('--output', type=Path, help='fresh destination for the derived review')
    args = parser.parse_args()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    mode = 'measurements' if args.measurements else 'rejudge'
    destination = args.output or runs_root() / f'{stamp}-{mode}-{args.source.name}'
    result = rejudge(args.source, destination, measurements=args.measurements)
    print(json.dumps({'output': str(destination), 'l1': (result['l1'] or {}).get('aggregate')},
                     ensure_ascii=False))
