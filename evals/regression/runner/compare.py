"""Acceptance-gate evaluation and diffing against the previously accepted run."""
import json
import math
from pathlib import Path

from runner.paths import CONFIG

_OPS = {
    '>=': lambda a, b: a is not None and a >= b,
    '<=': lambda a, b: a is not None and a <= b,
}


def load_gates():
    return json.loads((CONFIG / 'gates.json').read_text(encoding='utf-8'))['gates']


def metric_layers(report):
    """The live collector and read-only replay use identical metric units."""
    l2 = (report.get('l2') or {}).get('aggregate')
    flat = dict(l2 or {})
    if l2 is not None:
        full = l2.get('full_vs_baseline') or {}
        directed = l2.get('directed_vs_baseline') or {}
        flat.update({'full_minus_baseline_macro': full.get('macro_delta'),
                     'gain_nonneg_task_fraction': full.get('gain_nonneg_task_fraction'),
                     'worst_task_delta': full.get('worst_task_delta'),
                     'full_over_baseline_token_ratio': full.get('token_ratio'),
                     'directed_invocation': directed.get('invocation_rate'),
                     'directed_minus_baseline_macro': directed.get('macro_delta'),
                     'directed_over_baseline_token_ratio': directed.get('token_ratio')})
    return {'l1': (report.get('l1') or {}).get('aggregate'),
            'l2': flat if l2 is not None else None,
            'l3': (report.get('l3') or {}).get('aggregate')}


def evaluate_gates(metrics, gates=None):
    """metrics maps layer -> flat metric dict; a missing layer fails its gates
    with missing=True instead of silently passing."""
    gates = gates or load_gates()
    rows = []
    for gate in gates:
        layer_metrics = (metrics or {}).get(gate['layer']) or {}
        observed = layer_metrics.get(gate['metric'])
        passed = _OPS[gate['op']](observed, gate['value'])
        rows.append({'id': gate['id'], 'layer': gate['layer'], 'metric': gate['metric'],
                     'op': gate['op'], 'threshold': gate['value'], 'observed': observed,
                     'missing': observed is None, 'passed': passed})
    return rows


def comparability(current, previous):
    """A match permits descriptive differences, never a causal claim."""
    mismatches, unknown, limits = [], [], ['fixed_corpus_observations_only', 'trial_labels_are_not_shared_seeds']
    for label, report in (('current', current), ('previous', previous)):
        integrity = (report.get('baseline_integrity') or {}).get('state')
        if integrity and integrity != 'VERIFIED':
            return {'state': 'UNKNOWN', 'reasons': [label + ':baseline_' + integrity.lower()],
                    'limitations': limits, 'scope': 'baseline_integrity_gap'}
    for label, report in (('current', current), ('previous', previous)):
        if 'measurement_review' in report or str(report.get('profile') or '').startswith('offline-'):
            mismatches.append(label + ':derived_measurement')
        state = (report.get('baseline_integrity') or {}).get('state')
        if state and state != 'VERIFIED':
            unknown.append(label + ':baseline_' + state.lower())
        if (report.get('protocol_verification') or {}).get('state') != 'VERIFIED':
            unknown.append(label + ':protocol_unverified')
        complete = (report.get('coverage') or {}).get('complete')
        if complete is not True:
            (mismatches if complete is False else unknown).append(label + ':coverage_incomplete')
    if current.get('measurement_schema', 1) != previous.get('measurement_schema', 1):
        mismatches.append('measurement_schema_mismatch')
    for key in ('profile',):
        a, b = current.get(key), previous.get(key)
        if not a or not b:
            unknown.append(key + ':unreported')
        elif a != b:
            mismatches.append(key + ':changed')
    a, b = current.get('experiment') or {}, previous.get('experiment') or {}
    for key in ('schema', 'plan_hash', 'corpus_hash', 'scorer_hash', 'gates_hash'):
        if a.get(key) is None or b.get(key) is None:
            unknown.append('experiment.' + key + ':unreported')
        elif a[key] != b[key]:
            mismatches.append('experiment.' + key + ':changed')
    for key, getter in (
        ('requested_model', lambda r: (r.get('manifest') or {}).get('provider_model')),
        ('pi_version', lambda r: ((r.get('manifest') or {}).get('pi_environment') or {}).get('pi_version')),
        ('concurrency', lambda r: (r.get('manifest') or {}).get('max_parallel')),
        ('host_environment', lambda r: (r.get('manifest') or {}).get('host_environment')),
    ):
        a, b = getter(current), getter(previous)
        if (not a or not b or any(isinstance(value, str) and
                (value.startswith('UNAVAILABLE:') or value == 'NOT_REPORTED') for value in (a, b))):
            unknown.append(key + ':unreported')
        elif a != b:
            mismatches.append(key + ':changed')
    models = []
    for label, report in (('current', current), ('previous', previous)):
        evidence = report.get('model_evidence') or {}
        identities = evidence.get('identities') or []
        if evidence.get('complete') is not True or len(identities) != 1:
            unknown.append(label + ':model_observation_incomplete')
            models.append(None)
        else:
            models.append(identities[0])
    if all(models):
        for key in ('provider', 'model', 'api'):
            if not models[0].get(key) or not models[1].get(key):
                unknown.append('observed_model.' + key + ':unreported')
            elif models[0][key] != models[1][key]:
                mismatches.append('observed_model.' + key + ':changed')
        revisions = [m.get('backend_revision') for m in models]
        if any(not r or r == 'NOT_REPORTED' for r in revisions):
            limits.append('backend_revision_unreported')
        elif revisions[0] != revisions[1]:
            mismatches.append('backend_revision:changed')
    definitions = lambda r: sorted((g.get('id'), g.get('layer'), g.get('metric'), g.get('op'), g.get('threshold'))
                                   for g in r.get('gates', []))
    if definitions(current) != definitions(previous):
        mismatches.append('gate_definitions:changed')
    return {'state': 'BLOCKED' if mismatches else ('UNKNOWN' if unknown else 'MATCHED'),
            'reasons': mismatches + unknown, 'limitations': limits,
            'scope': 'descriptive_differences_under_recorded_conditions'}


def diff_reports(current, previous):
    """Surface the deltas an optimizer cares about; raw numbers only."""
    if not previous:
        return None
    diff = {'previous_run_id': previous.get('run_id'),
            'gates_regressed': [], 'gates_recovered': [],
            'l1': None, 'l2_conditions': {}, 'evidence_gained': [], 'evidence_lost': [],
            'comparability': comparability(current, previous)}
    old_schema, new_schema = previous.get('measurement_schema', 1), current.get('measurement_schema', 1)
    if old_schema != new_schema:
        diff['measurement_schema_mismatch'] = {'previous': old_schema, 'current': new_schema}
    if diff['comparability']['state'] != 'MATCHED':
        return diff
    prev_gates = {g['id']: g for g in previous.get('gates', [])}
    cur_gates = {g['id']: g for g in current.get('gates', [])}
    for gate_id, gate in cur_gates.items():
        if gate_id in prev_gates:
            old = prev_gates[gate_id]
            old_missing = old.get('missing') or old.get('observed') is None
            new_missing = gate.get('missing') or gate.get('observed') is None
            if old_missing or new_missing:
                if old_missing and not new_missing:
                    diff['evidence_gained'].append(gate_id)
                elif new_missing and not old_missing:
                    diff['evidence_lost'].append(gate_id)
                continue
            if old['passed'] and not gate['passed']:
                diff['gates_regressed'].append(gate_id)
            if not old['passed'] and gate['passed']:
                diff['gates_recovered'].append(gate_id)
    prev_l1 = (previous.get('l1') or {}).get('aggregate') or {}
    cur_l1 = (current.get('l1') or {}).get('aggregate') or {}
    if prev_l1 or cur_l1:
        diff['l1'] = {'n_correct': [prev_l1.get('n_correct'), cur_l1.get('n_correct')],
                      'n_cases': [prev_l1.get('n_cases'), cur_l1.get('n_cases')]}
    prev_conds = ((previous.get('l2') or {}).get('aggregate') or {}).get('conditions') or {}
    cur_conds = ((current.get('l2') or {}).get('aggregate') or {}).get('conditions') or {}
    for cond, metrics in cur_conds.items():
        prev_mean = (prev_conds.get(cond) or {}).get('mean_partial')
        if (type(prev_mean) in (int, float) and math.isfinite(prev_mean)
                and type(metrics.get('mean_partial')) in (int, float) and math.isfinite(metrics['mean_partial'])):
            diff['l2_conditions'][cond] = {'mean_partial': [prev_mean, metrics['mean_partial']],
                                           'delta': round(metrics['mean_partial'] - prev_mean, 4)}
    return diff
