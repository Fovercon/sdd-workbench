"""Descriptive diagnostics on a fixed task corpus, not population inference."""
from collections import Counter, defaultdict
import math
import statistics
from fractions import Fraction


CONTRASTS = (
    ('full_vs_baseline', 'baseline', 'full', '同 organic 提示下的套件可用性差异'),
    ('directed_vs_baseline', 'baseline', 'directed', '套件可用性与明确流程提示共同变化'),
    ('directed_vs_full', 'full', 'directed', '同技能集合下的明确流程提示差异'),
    ('no_router_vs_full', 'full', 'no-router', '移除 router 可用性'),
    ('core5_vs_full', 'full', 'core5', '同时移除多个技能的集合差异'),
)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1


def _mean(values):
    return round(float(_precise_mean(values)), 4) if values else None


def _precise_mean(values):
    return statistics.mean(Fraction(str(value)) for value in values)


def _relationship(slots, reference, treatment, tasks):
    pairs = {}
    for slot in slots:
        if slot['kind'] == 'l2':
            pairs[(slot['task']['id'], slot['condition']['id'])] = slot
    same_prompts, distinct_prompts, organic, directed, skills = [], [], [], [], []
    for task in tasks:
        a, b = pairs[(task, reference)], pairs[(task, treatment)]
        prompts = []
        for slot in (a, b):
            key = 'directed_prompt' if slot['condition'].get('prompt') == 'directed' else 'entry_prompt'
            prompts.append(slot['task'].get(key))
        known = all(isinstance(p, str) and p for p in prompts)
        same_prompts.append(known and prompts[0] == prompts[1])
        distinct_prompts.append(known and prompts[0] != prompts[1])
        organic.append(all(s['condition'].get('prompt', 'organic') == 'organic' for s in (a, b)))
        directed.append(a['condition'].get('prompt', 'organic') == 'organic' and b['condition'].get('prompt') == 'directed')
        skills.append((set(a['condition'].get('skills') or []), set(b['condition'].get('skills') or [])))
    generic = f'记录条件 {reference} → {treatment}；提示或技能集合关系未确认'
    if not tasks:
        return generic, False
    if reference == 'baseline' and treatment == 'full' and all(same_prompts) and all(organic) and all(not a and b for a, b in skills):
        return '同 organic 提示下的套件可用性差异', True
    if reference == 'full' and treatment == 'directed' and all(distinct_prompts) and all(directed) and all(a == b and bool(a) for a, b in skills):
        return '同技能集合下的明确流程提示差异', True
    if reference == 'baseline' and treatment == 'directed' and all(distinct_prompts) and all(directed) and all(not a and b for a, b in skills):
        return '套件可用性与明确流程提示共同变化', True
    if treatment == 'no-router' and all(same_prompts) and all('sdd-workflow-router' in a and b == a - {'sdd-workflow-router'} for a, b in skills):
        return '移除 router 可用性，其余已记录技能和提示一致', True
    if treatment == 'core5' and all(same_prompts) and all(b < a for a, b in skills):
        return '同时移除多个技能的集合可用性差异', True
    return generic, False


def build(slots, l1_results, l2_results, coverage):
    planned, observed = defaultdict(list), defaultdict(list)
    kinds, l1_cases = {}, {}
    for slot in slots:
        if slot['kind'] == 'l1':
            l1_cases[slot['case']['id']] = slot['case']
        elif slot['kind'] == 'l2':
            key = (slot['task']['id'], slot['condition']['id'])
            planned[key].append(f"t{slot['trial']}")
            kinds[key] = slot['task'].get('kind', 'code')
    for row in l2_results:
        observed[(row['task'], row['condition'])].append(row)
    cells = {}
    for (task, condition), trials in sorted(planned.items()):
        rows = observed[(task, condition)]
        raw = [r.get('task_score', r.get('hidden_partial')) for r in rows]
        scores = [score if r.get('valid_trial', True) else 0 for r, score in zip(rows, raw) if _number(score)]
        complete = (len(rows) == len(trials) == len(set(trials)) == len(scores)
                    and {r.get('trial') for r in rows} == set(trials)
                    and all(r.get('valid_trial', True) for r in rows))
        cells[f'{task}|{condition}'] = {
            'task': task, 'condition': condition, 'kind': kinds[(task, condition)],
            'scheduled': len(trials), 'recorded': len(rows),
            'valid': sum(r.get('valid_trial', True) is True for r in rows),
            'complete': complete, 'trial_ids': [r.get('trial') for r in rows],
            'raw_scores': raw, 'scores': scores, 'mean': _mean(scores),
            'range': [min(scores), max(scores)] if scores else None,
            'sample_stdev': round(statistics.stdev(scores), 4) if len(scores) > 1 else None,
            'maximum_runs': sum(score == 1 for score in scores),
        }
    conditions = {}
    for condition in sorted({c['condition'] for c in cells.values()}):
        items = [c for c in cells.values() if c['condition'] == condition]
        complete = all(c['complete'] for c in items)
        kinds_mean = {}
        for kind in ('code', 'process'):
            subset = [c for c in items if c['kind'] == kind]
            kinds_mean[kind + '_task_macro_mean'] = _mean([_precise_mean(c['scores']) for c in subset]) if subset and all(c['complete'] for c in subset) else None
        conditions[condition] = {
            'tasks': len(items), 'complete_tasks': sum(c['complete'] for c in items),
            'scheduled': sum(c['scheduled'] for c in items), 'recorded': sum(c['recorded'] for c in items),
            'any_max_tasks': sum(c['maximum_runs'] > 0 for c in items),
            'all_max_tasks': sum(c['complete'] and c['maximum_runs'] == c['scheduled'] for c in items),
            'code_tasks': sum(c['kind'] == 'code' for c in items),
            'process_tasks': sum(c['kind'] == 'process' for c in items),
            'code_saturated_tasks': [c['task'] for c in items if c['kind'] == 'code'
                                     and c['complete'] and c['maximum_runs'] == c['scheduled']],
            'task_macro_mean': _mean([_precise_mean(c['scores']) for c in items]) if complete else None,
            **kinds_mean,
        }
    contrasts = {}
    for name, reference, treatment, description in CONTRASTS:
        if reference not in conditions or treatment not in conditions:
            continue
        refs = {c['task']: c for c in cells.values() if c['condition'] == reference}
        treatments = {c['task']: c for c in cells.values() if c['condition'] == treatment}
        shared = sorted(refs.keys() & treatments.keys())
        unmatched = sorted(refs.keys() ^ treatments.keys())
        precise_deltas = {task: _precise_mean(treatments[task]['scores']) - _precise_mean(refs[task]['scores'])
                  if refs[task]['complete'] and treatments[task]['complete'] else None for task in shared}
        deltas = {task: round(float(d), 4) if d is not None else None for task, d in precise_deltas.items()}
        complete = (coverage.get('complete') is True and bool(shared) and not unmatched
                    and all(d is not None for d in deltas.values()))
        values = list(precise_deltas.values()) if complete else []
        leave_one_out = [(sum(values) - d) / (len(values) - 1) for d in values] if len(values) > 1 else []
        description, relationship_verified = _relationship(slots, reference, treatment, shared)
        contrasts[name] = {
            'reference': reference, 'treatment': treatment, 'description': description,
            'relationship_verified': relationship_verified,
            'state': 'COMPLETE' if complete else 'INCOMPLETE', 'tasks': shared, 'unmatched_tasks': unmatched,
            'task_deltas': deltas, 'task_macro_delta': _mean(values),
            'improved_tasks': [t for t, d in precise_deltas.items() if d is not None and d > 0],
            'tied_tasks': [t for t, d in precise_deltas.items() if d == 0],
            'regressed_tasks': [t for t, d in precise_deltas.items() if d is not None and d < 0],
            'baseline_ceiling_tasks': [t for t in shared if refs[t]['complete'] and _precise_mean(refs[t]['scores']) == 1],
            'normalized_gain_eligible_tasks': [t for t in shared if refs[t]['complete'] and _precise_mean(refs[t]['scores']) < 1],
            'leave_one_task_out_range': [round(float(min(leave_one_out)), 4), round(float(max(leave_one_out)), 4)] if leave_one_out else None,
        }
    enum_eligible = {key for key, case in l1_cases.items() if case.get('expect', {}).get('trigger') and case.get('enum_required', True)}
    enum_assessed, primary_unread, allowed_pairs, forbidden_pairs = 0, 0, Counter(), Counter()
    for row in l1_results:
        case = l1_cases.get(row.get('case'))
        if not case or not row.get('valid_trial', True):
            continue
        expected = case.get('expect', {}).get('trigger') or []
        fired = row.get('fired') or []
        if row['case'] in enum_eligible:
            enum_assessed += row.get('enum_ok') is not None
            primary_unread += expected[0] not in fired
        for missing in set(expected) - set(fired):
            for extra in set(fired) - set(expected):
                target = allowed_pairs if extra in (case.get('may_also') or []) else forbidden_pairs
                target[f'{missing} <- {extra}'] += 1
    return {'scope': 'descriptive_fixed_corpus', 'coverage_complete': coverage.get('complete') is True,
            'l1': {'enum_eligible': len(enum_eligible), 'enum_assessed': enum_assessed,
                   'enum_primary_unread': primary_unread,
                   'required_miss_allowed_coread': dict(allowed_pairs),
                   'required_miss_forbidden_read': dict(forbidden_pairs)},
            'l2': {'cells': cells, 'conditions': conditions, 'contrasts': contrasts}}


def summary(report):
    gates = report.get('gates') or []
    missing = [g['id'] for g in gates if g.get('missing') or g.get('observed') is None]
    failed = [g['id'] for g in gates if g['id'] not in missing and not g.get('passed')]
    passed = len(gates) - len(missing) - len(failed)
    offline = 'measurement_review' in report or report.get('profile', '').startswith('offline-')
    complete = (report.get('coverage') or {}).get('complete') is True
    verified = (report.get('protocol_verification') or {}).get('state') == 'VERIFIED'
    if offline:
        conclusion = 'MEASUREMENT_ONLY'
    elif not complete or not verified:
        conclusion = 'EVIDENCE_INCOMPLETE'
    elif failed:
        conclusion = 'GATES_NOT_MET'
    elif missing or not gates:
        conclusion = 'EVIDENCE_GAPS'
    else:
        conclusion = 'GATES_MET_IN_SCOPE'
    evidence_type = ('RECORDED_MODEL_RUN' if (report.get('coverage') or {}).get('native_evidence_complete') is True
                     else 'UNVERIFIED_RUN_RECORD')
    return {'evidence_type': 'OFFLINE_REMEASUREMENT' if offline else evidence_type,
            'conclusion': conclusion, 'passed': passed, 'failed': failed, 'unknown': missing,
            'coverage': 'COMPLETE' if complete else 'UNKNOWN_OR_INCOMPLETE',
            'protocol': (report.get('protocol_verification') or {}).get('state', 'UNKNOWN'),
            'baseline_comparability': ((report.get('comparison') or {}).get('comparability') or {}).get('state', 'NOT_COMPARED')}
