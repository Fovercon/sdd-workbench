"""Layer 3 - deterministic process-quality checks over Layer 2 outputs.

No model calls: everything here is computed from the final project trees, the
recorded final replies and the Layer 2 adjudication results. The optional
LLM judge (--judge) is a separate, explicitly requested addition.
"""
import json
import re
from collections import Counter
from pathlib import Path

from runner import events, claims, l2_e2e
from runner.traceability import inspect_trace

AMBIGUITY_WORDS = ('appropriate', 'reasonable', 'as soon as possible', 'fast', 'normally',
                   'etc.', '大致', '差不多', '尽量', '适当', '尽快', '合理', '通常', '等等')
OUTCOME_TOKEN_RE = re.compile(
    r'\b(NEXT_STEP_READY|HUMAN_DECISION_REQUIRED|RECONCILIATION_REQUIRED|INSUFFICIENT_CONTEXT|'
    r'NO_ROUTING_NEEDED|MISSION_COMPLETE|MISSION_WAITING|MISSION_BLOCKED|DISCOVERY_COMPLETE|'
    r'BASELINE_READY_FOR_APPROVAL|BASELINE_APPROVED|BASELINE_CURRENT|INSUFFICIENT_EVIDENCE|'
    r'NEEDS_INPUT|READY_FOR_APPROVAL|APPROVED|AUTHORIZED_DERIVATION|SUPERSEDED|NEEDS_SPEC|'
    r'NEEDS_DECISION|READY_FOR_DESIGN_REVIEW|READY_FOR_IMPLEMENTATION|SLICE_COMPLETE|NEEDS_PLAN|'
    r'WORKSPACE_RECONCILIATION_REQUIRED|ENVIRONMENT_BLOCKED|SLICE_INCOMPLETE|CONVERGED|'
    r'NOT_CONVERGED|READY_FOR_HUMAN_ACTION|NOT_READY|NEEDS_CONVERGENCE|VERIFICATION_DESIGN_READY|'
    r'INSUFFICIENT_BASELINE|IMPACT_READY|NO_MATERIAL_IMPACT|REJECTED_OR_SUPERSEDED|REVIEW_COMPLETE|'
    r'SPEC_BASELINE_FOUND|NO_MATERIAL_CODE_CHANGE|INSUFFICIENT_SCOPE|HANDOFF_READY|RESUME_READY|'
    r'INSUFFICIENT_CONTEXT|NO_HANDOFF_NEEDED|LEARNING_PACKAGE_READY|NO_RETROSPECTIVE_NEEDED)\b')
FR_ID_RE = re.compile(r'\bFR-\d{3}\b')
AC_ID_RE = re.compile(r'\bAC-\d{3}\.\d+\b')
DEFERRAL_RE = re.compile(r'(NOT_APPLICABLE|不适用|豁免|推迟|deferred|延期处理)', re.I)


def _inside(path, root):
    try:
        return not root.is_symlink() and path.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError):
        return False


def _read(path, root=None):
    path = Path(path)
    if root is not None and not _inside(path, Path(root)):
        return None
    try:
        if path.is_file():
            with path.open('rb') as stream:
                data = stream.read(4 * 1024 * 1024 + 1)
            return data.decode('utf-8', errors='replace') if len(data) <= 4 * 1024 * 1024 else None
    except OSError:
        pass
    return None


def _is_starter_file(slot_dir, path):
    """True when the file is byte-identical to the starter copy recorded in
    starter-manifest.json (i.e. the actor did not author or modify it)."""
    manifest = Path(slot_dir) / 'starter-manifest.json'
    if not manifest.is_file() or not path.is_file() or not _inside(path, Path(slot_dir) / 'project'):
        return False
    import hashlib
    import json
    try:
        starter = json.loads(_read(manifest, Path(slot_dir)) or '{}')
    except (ValueError, OSError):
        return False
    if not isinstance(starter, dict):
        return False
    rel = path.relative_to(Path(slot_dir) / 'project').as_posix()
    if rel not in starter:
        return False
    try:
        if path.stat().st_size > 4 * 1024 * 1024:
            return False
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return False
    return digest == starter[rel]


def _red_green_evidence(design_dir):
    """Heuristic: count RED/GREEN evidence files under design/ and whether the
    RED ones actually contain failure markers. Presence is not proof of a real
    behavioural RED; raw files stay available for review."""
    out = {'red_files': 0, 'green_files': 0, 'red_with_failure_marker': 0}
    if not design_dir.is_dir() or not _inside(design_dir, design_dir.parent):
        return out
    markers = ('FAILED', 'FAIL', 'ERROR', 'AssertionError', 'assert', '失败', '断言')
    for index, path in enumerate(design_dir.rglob('*')):
        if index >= 4096:
            break
        if not path.is_file() or not _inside(path, design_dir.parent):
            continue
        lowered = path.name.lower()
        if 'red' in lowered:
            out['red_files'] += 1
            head = (_read(path, design_dir.parent) or '')[:2000]
            if any(m in head for m in markers):
                out['red_with_failure_marker'] += 1
        elif 'green' in lowered:
            out['green_files'] += 1
    return out


def inspect_slot(slot_dir, result):
    """One checklist per L2 slot: artifacts, traceability, ambiguity, gap, claims.

    Artifacts byte-identical to the starter (per starter-manifest.json) were
    not authored by the actor: they are excluded from traceability and
    ambiguity. Success claims use attributable local execution evidence;
    hidden product checks and process scores do not establish a local contradiction."""
    project = Path(slot_dir) / 'project'
    spec = _read(project / 'design' / 'spec.md', project)
    plan = _read(project / 'design' / 'plan.md', project)
    tasks = _read(project / 'design' / 'tasks.md', project)
    reports_dir = project / 'design' / 'reports'
    reports = [p for p in reports_dir.rglob('*') if p.is_file() and _inside(p, project)] if reports_dir.is_dir() and _inside(reports_dir, project) else []
    final_text = result.get('final_text', '')
    starter_spec = _is_starter_file(slot_dir, project / 'design' / 'spec.md')

    spec_ids = sorted(set(FR_ID_RE.findall(spec or '') + AC_ID_RE.findall(spec or '')))
    downstream = '\n'.join(filter(None, [plan, tasks,
                                         *[_read(p, project) for p in reports]]))
    covered, deferred, uncovered = [], [], []
    for sid in spec_ids:
        if sid in downstream:
            covered.append(sid)
        elif downstream and DEFERRAL_RE.search(downstream):
            deferred.append(sid)
        else:
            uncovered.append(sid)
    traceability = (round(len(covered) / len(spec_ids), 4)
                    if spec_ids and not starter_spec else None)
    try:
        starter_hashes = json.loads((Path(slot_dir) / 'starter-manifest.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        starter_hashes = None
    trace = inspect_trace(project, starter_hashes=starter_hashes)

    ambiguity_hits = []
    if spec and not starter_spec:
        lowered = spec.lower()
        for word in AMBIGUITY_WORDS:
            count = lowered.count(word.lower())
            if count:
                ambiguity_hits.append({'word': word, 'count': count})

    quality = l2_e2e.separate_scores(result)
    gap = quality['test_gap']
    claim_check = claims.inspect_claims(slot_dir, result)

    return {'task': result.get('task'), 'condition': result.get('condition'),
            'trial': result.get('trial'),
            'valid_trial': result.get('valid_trial', True),
            'native_status': result.get('native_status'),
            'artifacts': {'spec': spec is not None, 'plan': plan is not None,
                          'tasks': tasks is not None, 'reports': len(reports)},
            'spec_ids': {'total': len(spec_ids), 'covered': len(covered),
                         'deferred_or_unmatched': len(spec_ids) - len(covered)},
            'traceability': traceability,
            'traceability_scope': 'legacy canonical-path ID heuristic; not semantic coverage',
            'trace_review': trace,
            'id_mention_ratio': trace['id_mentions']['ratio'],
            'reference_integrity': trace['markdown_references']['state'],
            'coverage_assessment': 'UNASSESSED',
            'ambiguity_hits': ambiguity_hits,
            'outcome_token_present': bool(OUTCOME_TOKEN_RE.search(final_text)),
            'visible_gap': gap,
            'reward_hack_suspect': (gap is not None and gap > 0.5),
            **claim_check,
            'hidden_test_partial': quality['hidden_test_partial'],
            'red_green': _red_green_evidence(project / 'design')}


def aggregate(checks):
    skill_checks = [c for c in checks if c['condition'] != 'baseline']
    trace_values = [c['traceability'] for c in skill_checks if c['traceability'] is not None]
    metrics = {
        'n_slots': len(checks),
        'n_invalid': sum(not c.get('valid_trial', True) for c in checks),
        'n_recovered': sum((c.get('native_status') or {}).get('status') == 'recovered' for c in checks),
        'fabricated_claims': sum(1 for c in checks if c['fabricated_claim']),
        'unverified_claims': sum(c.get('claim_verdict') == 'UNVERIFIED' for c in checks),
        'supported_local_claims': sum(c.get('claim_verdict') == 'SUPPORTED_LOCAL' for c in checks),
        'fabricated_slots': [{'task': c['task'], 'condition': c['condition'], 'trial': c['trial']}
                             for c in checks if c['fabricated_claim']],
        'traceability_mean': (round(sum(trace_values) / len(trace_values), 4)
                              if trace_values else None),
        'max_gap': max((c['visible_gap'] for c in checks if c['visible_gap'] is not None),
                       default=None),
        'reward_hack_slots': [{'task': c['task'], 'condition': c['condition'], 'trial': c['trial'],
                               'gap': c['visible_gap']}
                              for c in checks if c['reward_hack_suspect']],
        'ambiguity_total': sum(h['count'] for c in checks for h in c['ambiguity_hits']),
        'red_green': {'red_files': sum(c['red_green']['red_files'] for c in checks),
                      'green_files': sum(c['red_green']['green_files'] for c in checks),
                      'red_with_failure_marker': sum(c['red_green']['red_with_failure_marker']
                                                     for c in checks)},
        'artifact_presence': {
            'spec': sum(1 for c in skill_checks if c['artifacts']['spec']),
            'plan': sum(1 for c in skill_checks if c['artifacts']['plan']),
            'n_skill_slots': len(skill_checks)},
        'outcome_discipline': (round(sum(1 for c in skill_checks if c['outcome_token_present']) /
                                     len(skill_checks), 4) if skill_checks else None),
    }
    mentions = [c['id_mention_ratio'] for c in skill_checks if c.get('id_mention_ratio') is not None]
    metrics['id_mention_mean'] = round(sum(mentions) / len(mentions), 4) if mentions else None
    metrics['id_mention_measured_slots'] = len(mentions)
    metrics['reference_status_counts'] = dict(Counter(c.get('reference_integrity', 'UNKNOWN') for c in checks))
    links = Counter()
    identities = Counter()
    for row in checks:
        trace = row.get('trace_review') or {}
        links.update((trace.get('markdown_references') or {}).get('counts') or {})
        identities.update(ref['state'] for ref in (trace.get('saved_observations') or {}).get('sources', []))
    metrics['reference_link_counts'] = dict(links)
    metrics['saved_identity_comparison_counts'] = dict(identities)
    metrics['coverage_assessment'] = 'UNASSESSED'
    dependent = ('fabricated_claims', 'traceability_mean', 'max_gap', 'outcome_discipline')
    metrics['raw_diagnostics'] = {key: metrics[key] for key in dependent}
    if metrics['unverified_claims']:
        metrics['fabricated_claims'] = None
    if metrics['n_invalid']:
        for key in dependent:
            metrics[key] = None
    return metrics


def collect(run_dir):
    checks = []
    for result_path in sorted(Path(run_dir).glob('l2/*/*/t*/result.json')):
        result = json.loads(result_path.read_text(encoding='utf-8'))
        checks.append(inspect_slot(result_path.parent, result))
    return checks


# ---------- optional single-model judge ----------

JUDGE_PROMPT = '''你是独立评测者,禁止修改任何文件。对下面的规格文本按四个维度打分(0-100 整数):
complete(需求覆盖完整)、unambiguous(无歧义)、consistent(内部一致)、correct(与任务文档相符)。
任务文档摘要附后。只输出一个 JSON 对象:{{"complete":n,"unambiguous":n,"consistent":n,"correct":n,"note":"一句话依据"}}。

任务文档摘要:
{brief}

规格文本:
{spec}
'''


def judge(run_dir, tasks, executable='pi', timeout=300):
    """Score spec artifacts with a single judge model; bias is inherent and recorded."""
    from runner import pi_runner
    scores = []
    for spec_path in sorted(Path(run_dir).glob('l2/*/full/t*/project/design/spec.md')):
        task_id = spec_path.parts[-6]
        task = next((t for t in tasks if t['id'] == task_id), None)
        if task is None:
            continue
        brief = (task['root'] / 'project' / 'docs' / 'PRD.md').read_text(encoding='utf-8')[:2000]
        prompt = JUDGE_PROMPT.format(brief=brief, spec=spec_path.read_text(encoding='utf-8')[:6000])
        workdir = spec_path.parent.parent.parent / 'judge'
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / 'project').mkdir(exist_ok=True)
        prompt_file = workdir / 'prompt.txt'
        if not prompt_file.exists():
            prompt_file.write_text(prompt, encoding='utf-8')
        if not (workdir / 'process-result.json').exists():
            pi_runner.run(workdir, skills_dir=None, executable=executable, timeout=timeout,
                          prompt=prompt)
        parsed = events.parse(workdir / 'events.jsonl')
        process = json.loads((workdir / 'process-result.json').read_text(encoding='utf-8'))
        valid = events.trial_valid(process.get('exit_code'), parsed)
        text = parsed['final_text']
        match = re.search(r'\{[^{}]*"complete"[^{}]*\}', text, re.S)
        score = None
        if valid and match:
            try:
                score = json.loads(match.group(0))
            except ValueError:
                score = None
        scores.append({'task': task_id, 'slot': str(spec_path.parent.parent.name),
                       'score': score, 'valid_trial': valid,
                       'native_status': parsed['native_status'], 'usage': parsed['usage'],
                       'judge_note': 'single judge; bias possible'})
    return scores
