"""Frozen experiment inputs, saved slot identities and coverage diagnostics."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import math
import sys
from collections import Counter

from runner.paths import CORPUS, HARNESS


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tree_hashes(root):
    root = Path(root)
    if root.is_symlink():
        raise ValueError(f'Experiment input root symlink is unsupported: {root}')
    files = {}
    for path in sorted(root.rglob('*')):
        if '__pycache__' in path.parts or path.suffix in ('.pyc', '.pyo'):
            continue
        if path.is_symlink():
            raise ValueError(f'Experiment input symlink is unsupported: {path}')
        if path.is_file():
            files[path.relative_to(root).as_posix()] = file_hash(path)
    return files


def scorer_hashes():
    return {p.relative_to(HARNESS).as_posix(): file_hash(p)
            for p in sorted([HARNESS / 'run.py', * (HARNESS / 'runner').glob('*.py')])}


def ensure_mutable(run_dir):
    root = Path(run_dir).resolve()
    for parent in (root, *root.parents):
        if os.path.lexists(parent / 'SEALED.json'):
            raise ValueError(f'Cannot write a sealed run: {parent}; use rejudge.py with a fresh output')


def slot_path(slot):
    if slot.get('kind') == 'l1':
        parts = ['l1', slot['case']['id']]
    elif slot.get('kind') == 'l2' and type(slot.get('trial')) is int and slot['trial'] >= 1:
        parts = ['l2', slot['task']['id'], slot['condition']['id'], f"t{slot['trial']}"]
    else:
        raise ValueError('Invalid saved slot kind or trial')
    if any(not isinstance(p, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]*', p) for p in parts):
        raise ValueError('Invalid saved slot path')
    if slot.get('id', ':'.join(parts)) != ':'.join(parts):
        raise ValueError('Saved slot identity does not match its definition')
    return Path(*parts)


def plan(slots):
    """Path-independent effective definitions; statuses are execution state."""
    result = []
    for slot in slots:
        slot_path(slot)
        row = {k: v for k, v in slot.items() if k not in ('status', 'detail')}
        row.setdefault('id', ':'.join(slot_path(slot).parts))
        for key in ('case', 'task'):
            if key in row:
                row[key] = {k: v for k, v in row[key].items() if k not in ('root', 'fixture_root')}
        result.append(row)
    if len({s['id'] for s in result}) != len(result):
        raise ValueError('Duplicate saved slots')
    return result


def freeze_inputs(run_dir, slots, gates):
    ensure_mutable(run_dir)
    root = Path(run_dir) / 'inputs'
    root.mkdir(exist_ok=False)
    for slot in slots:
        slot_path(slot)
        if slot['kind'] == 'l2':
            source = Path(slot['task']['root'])
            target = root / 'corpus/tasks' / slot['task']['id']
            owner, key = slot['task'], 'root'
        elif slot['case'].get('fixture'):
            source = Path(slot['case'].get('fixture_root') or
                          CORPUS / 'l1/fixtures' / slot['case']['fixture'])
            target = root / 'corpus/l1/fixtures' / slot['case']['fixture']
            if not target.resolve().is_relative_to(root.resolve()):
                raise ValueError('Invalid fixture path')
            owner, key = slot['case'], 'fixture_root'
        else:
            continue
        if not target.exists():
            tree_hashes(source)  # Reject links before copying input bytes.
            shutil.copytree(source, target, ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo'))
        owner[key] = str(target.resolve())
    source_hashes = scorer_hashes()
    for name in source_hashes:
        target = root / 'scorer' / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(HARNESS / name, target)
    (root / 'gates.json').write_text(json.dumps(gates, ensure_ascii=False, indent=2), encoding='utf-8')
    corpus = tree_hashes(root / 'corpus')
    return {'schema': 1, 'plan': plan(slots), 'plan_hash': digest(plan(slots)),
            'corpus_hash': digest(corpus), 'scorer_hash': digest(source_hashes),
            'gates': gates, 'gates_hash': digest(gates), 'scorer_files': source_hashes,
            'input_files': tree_hashes(root)}


def verify(run_dir, contract, slots):
    root = Path(run_dir).resolve() / 'inputs'
    if (contract.get('schema') != 1 or contract.get('plan_hash') != digest(plan(slots))
            or contract.get('plan') != plan(slots)):
        raise ValueError('Saved experiment plan changed or is unavailable')
    for slot in slots:
        if slot['kind'] == 'l2':
            actual = slot['task'].get('root')
            expected = root / 'corpus/tasks' / slot['task']['id']
        elif slot['case'].get('fixture'):
            actual = slot['case'].get('fixture_root')
            expected = root / 'corpus/l1/fixtures' / slot['case']['fixture']
        else:
            continue
        if not actual or Path(actual).resolve() != expected:
            raise ValueError('Saved input root differs from the frozen experiment')
    if tree_hashes(root) != contract.get('input_files'):
        raise ValueError('Frozen experiment input bytes changed')
    if (json.loads((root / 'gates.json').read_text(encoding='utf-8')) != contract.get('gates')
            or digest(contract.get('gates')) != contract.get('gates_hash')):
        raise ValueError('Saved gate definitions differ from frozen gates')
    if digest(tree_hashes(root / 'corpus')) != contract.get('corpus_hash'):
        raise ValueError('Frozen corpus input hash differs')
    if scorer_hashes() != contract.get('scorer_files'):
        raise ValueError('Effective executor/scorer changed; resume with the original harness')
    if digest(contract['scorer_files']) != contract.get('scorer_hash'):
        raise ValueError('Effective executor hash differs')
    for slot in slots:
        verify_trial(Path(run_dir) / slot_path(slot), slot, Path(run_dir) / 'runtime-full')


def host_environment():
    return {'python': sys.version.split()[0], 'platform': sys.platform}


def verify_trial(dest, slot, runtime_full):
    """Check the effective inputs; an executed project's edits are preserved."""
    from runner import pi_runner
    dest = Path(dest)
    if not dest.exists():
        return
    try:
        if slot['kind'] == 'l2':
            task, condition = slot['task'], slot['condition']
            prompt = task['directed_prompt'] if condition.get('prompt') == 'directed' else task['entry_prompt']
            starter = tree_hashes(Path(task['root']) / 'project')
            names = condition['skills']
            skills_dir = dest / 'runtime' if names else None
            expected_runtime = {f'{name}/{rel}': value for name in names
                                for rel, value in tree_hashes(Path(runtime_full) / name).items()}
            if tree_hashes(dest / 'runtime') != expected_runtime:
                raise ValueError('runtime differs')
        else:
            from runner import l1_trigger
            case = slot['case']
            prompt, skills_dir = case['prompt'], Path(runtime_full)
            starter = (tree_hashes(case.get('fixture_root') or CORPUS / 'l1/fixtures' / case['fixture'])
                       if case.get('fixture') else {'README.md': hashlib.sha256(l1_trigger.EMPTY_README.encode()).hexdigest()})
        if (dest / 'prompt.txt').is_symlink() or (dest / 'prompt.txt').read_text(encoding='utf-8') != prompt:
            raise ValueError('prompt differs')
        if json.loads((dest / 'starter-manifest.json').read_text(encoding='utf-8')) != starter:
            raise ValueError('starter manifest differs')
        started = any((dest / name).exists() for name in ('events.jsonl', 'invocation.json', 'process-result.json'))
        if not started:
            if tree_hashes(dest / 'project') != starter:
                raise ValueError('unstarted project differs from starter')
        else:
            if not (dest / 'process-result.json').is_file():
                raise ValueError('unfinished native execution; retain logs and use a fresh run')
            invocation = json.loads((dest / 'invocation.json').read_text(encoding='utf-8'))
            argv = invocation['argv']
            expected = pi_runner.build_argv(dest, argv[0], skills_dir, prompt)
            if argv != expected or invocation.get('cwd') != str((dest / 'project').resolve()):
                raise ValueError('recorded invocation differs from planned inputs')
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise ValueError(f'Materialized trial {dest.name}: {exc}') from exc


def _result_problem(row, kind):
    if type(row.get('valid_trial', True)) is not bool:
        return 'invalid validity flag'
    if 'native_status' in row and not isinstance(row['native_status'], dict):
        return 'invalid native status'
    if kind == 'l1':
        if row.get('valid_trial', True) is False:
            return None
        if (type(row.get('correct')) is not bool or any(not isinstance(row.get(k), list)
                for k in ('expected', 'fired', 'misses')) or 'enum_ok' not in row
                or 'negative_false_positive' not in row):
            return 'missing L1 scorer fields'
    else:
        score, usage = row.get('hidden_partial'), row.get('usage')
        if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1:
            return 'missing or invalid task score'
        if not isinstance(row.get('fired_skills'), list) or not isinstance(usage, dict):
            return 'missing L2 scorer fields'
        if any(type(usage.get(k)) not in (int, float) or not math.isfinite(usage[k]) or usage[k] < 0
               for k in ('input', 'cache_read', 'cache_write', 'output')):
            return 'missing or invalid token fields'
        if any(row.get(k) is not None and not isinstance(row[k], dict) for k in ('hidden', 'visible')):
            return 'invalid product summary'
    return None


def _native_evidence(dest):
    try:
        for name in ('events.jsonl', 'invocation.json', 'process-result.json'):
            path = dest / name
            if not path.is_file() or path.is_symlink() or path.stat().st_size == 0:
                return False
        invocation = json.loads((dest / 'invocation.json').read_text(encoding='utf-8'))
        process = json.loads((dest / 'process-result.json').read_text(encoding='utf-8'))
        return (isinstance(invocation, dict) and isinstance(invocation.get('argv'), list)
                and bool(invocation['argv']) and all(isinstance(a, str) for a in invocation['argv'])
                and isinstance(process, dict) and 'exit_code' in process)
    except (OSError, ValueError):
        return False


def collect_results(run_dir, slots):
    root = Path(run_dir)
    plan(slots)
    layers = {kind: {'scheduled': 0, 'recorded': 0, 'valid': 0, 'missing': [],
                      'identity_mismatches': [], 'unreadable': [], 'unexpected': [], 'missing_native_evidence': []}
              for kind in ('l1', 'l2')}
    expected, rows = set(), {'l1': [], 'l2': []}
    for slot in slots:
        rel = slot_path(slot) / 'result.json'
        expected.add(rel.as_posix())
        layer = layers[slot['kind']]
        layer['scheduled'] += 1
        path = root / rel
        ident = ':'.join(rel.parts[:-1])
        if not path.exists():
            layer['missing'].append(ident)
            continue
        try:
            if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
                raise ValueError('result escapes archive')
            row = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(row, dict):
                raise ValueError('result is not an object')
        except (OSError, ValueError):
            layer['unreadable'].append(ident)
            continue
        identity = (row.get('case'),) if slot['kind'] == 'l1' else (row.get('task'), row.get('condition'), row.get('trial'))
        want = (slot['case']['id'],) if slot['kind'] == 'l1' else (slot['task']['id'], slot['condition']['id'], f"t{slot['trial']}")
        if identity != want:
            layer['identity_mismatches'].append(ident)
            continue
        if _result_problem(row, slot['kind']):
            layer['unreadable'].append(ident)
            continue
        native = _native_evidence(path.parent)
        if not native:
            layer['missing_native_evidence'].append(ident)
        layer['recorded'] += 1
        layer['valid'] += row.get('valid_trial', True) is True and native
        rows[slot['kind']].append(row)
    for kind, pattern in (('l1', 'l1/*/result.json'), ('l2', 'l2/*/*/t*/result.json')):
        layers[kind]['unexpected'] = sorted(p.relative_to(root).as_posix() for p in root.glob(pattern)
                                            if p.relative_to(root).as_posix() not in expected)
    for layer in layers.values():
        layer['complete'] = (layer['recorded'] == layer['scheduled'] and not any(layer[k] for k in
                             ('missing', 'unreadable', 'identity_mismatches', 'unexpected', 'missing_native_evidence')))
    return {'state': 'COMPLETE' if slots and all(x['complete'] for x in layers.values()) else 'INCOMPLETE',
            'complete': bool(slots) and all(x['complete'] for x in layers.values()),
            'native_evidence_complete': bool(slots) and all(_native_evidence(root / slot_path(s)) for s in slots),
            'layers': layers}, rows['l1'], rows['l2']


def coverage(run_dir, slots):
    return collect_results(run_dir, slots)[0]


def complete_metrics(metrics, coverage):
    result = dict(metrics)
    if not coverage['layers']['l1']['complete']:
        result['l1'] = None
    if not coverage['layers']['l2']['complete']:
        result['l2'] = result['l3'] = None
    return result


def observed_models(run_dir, slots):
    """Read reported identities, without inferring a backend from its alias."""
    identities, missing, malformed, assistant_events = Counter(), [], 0, 0
    for slot in slots:
        path = Path(run_dir) / slot_path(slot) / 'events.jsonl'
        seen = 0
        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(Path(run_dir).resolve()):
            with path.open(encoding='utf-8', errors='replace') as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        malformed += 1
                        continue
                    if not isinstance(event, dict):
                        malformed += 1
                        continue
                    message = event.get('message')
                    if event.get('type') != 'message_end' or not isinstance(message, dict) or message.get('role') != 'assistant':
                        continue
                    assistant_events += 1
                    values = tuple(message.get(k) for k in ('provider', 'model', 'api'))
                    if not all(isinstance(v, str) and v for v in values):
                        continue
                    revision = message.get('backendRevision') or message.get('backend_revision') or 'NOT_REPORTED'
                    identities[(*values, str(revision))] += 1
                    seen += 1
        if not seen:
            missing.append(':'.join(slot_path(slot).parts))
    reported = sum(identities.values())
    return {'identities': [dict(zip(('provider', 'model', 'api', 'backend_revision'), key), events=count)
                           for key, count in sorted(identities.items())],
            'assistant_events': assistant_events, 'identified_events': reported,
            'missing_slots': missing, 'malformed_events': malformed,
            'complete': bool(slots) and not missing and not malformed and reported == assistant_events}
