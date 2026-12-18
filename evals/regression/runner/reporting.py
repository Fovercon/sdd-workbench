"""Run artifacts: report.json/report.md, run index and acceptance marking."""
import json
import hashlib
import re
import shutil
from pathlib import Path

from runner import assessment, compare, protocol
from runner.paths import runs_root


def _fmt(value):
    if value is None:
        return '—'
    if isinstance(value, bool):
        return '是' if value else '否'
    if isinstance(value, float):
        return f'{value:.4f}'.rstrip('0').rstrip('.')
    return str(value)


def index_path():
    return runs_root() / 'index.json'


def load_index():
    path = index_path()
    if path.exists():
        return json.loads(path.read_text(encoding='utf-8'))
    return {'runs': [], 'accepted_run_id': None}


def save_index(index):
    path = index_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding='utf-8')


def upsert_run(entry):
    index = load_index()
    index['runs'] = [r for r in index['runs'] if r['run_id'] != entry['run_id']] + [entry]
    index['runs'].sort(key=lambda r: r.get('created_utc', ''))
    save_index(index)


def _run_path(run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', run_id):
        raise ValueError('Invalid run ID')
    path = runs_root() / run_id
    if path.is_symlink() or not path.resolve().is_relative_to(runs_root().resolve()):
        raise ValueError('Run path escapes the archive')
    return path


def ensure_writable_run(run_dir):
    protocol.ensure_mutable(run_dir)
    for path in {index_path(), Path(run_dir).resolve().parent / 'index.json'}:
        if path.is_file():
            accepted = json.loads(path.read_text(encoding='utf-8')).get('accepted_run_id')
            if accepted:
                _run_path(accepted)  # Validate the ID independently of this index's location.
                if Path(run_dir).resolve() == (path.parent / accepted).resolve():
                    raise ValueError('Cannot overwrite the accepted run; use a fresh derived output')


def accept(run_id):
    run_dir = _run_path(run_id)
    if not (run_dir / 'report.json').is_file():
        raise ValueError(f'{run_id} has no report.json; complete the run first')
    data = (run_dir / 'report.json').read_bytes()
    report = json.loads(data)
    if (report.get('run_id') != run_id or 'measurement_review' in report
            or report.get('profile', '').startswith('offline-')
            or (report.get('coverage') or {}).get('complete') is not True
            or (report.get('coverage') or {}).get('native_evidence_complete') is not True
            or (report.get('model_evidence') or {}).get('complete') is not True
            or (report.get('protocol_verification') or {}).get('state') != 'VERIFIED'
            or (report.get('experiment') or {}).get('schema') != 1):
        raise ValueError('Baseline needs a complete live report with a verified frozen protocol')
    checksum = hashlib.sha256(data).hexdigest()
    index = load_index()
    if (index.get('accepted_run_id') == run_id and index.get('accepted_report_sha256')
            and index['accepted_report_sha256'] != checksum):
        raise ValueError('Previously accepted report bytes changed; retain the original run ID')
    index['accepted_run_id'] = run_id
    index['accepted_report_sha256'] = checksum
    if not any(r['run_id'] == run_id for r in index['runs']):
        index['runs'].append({'run_id': run_id, 'profile': report.get('profile'), 'status': 'complete'})
    for run in index['runs']:
        run['accepted'] = run['run_id'] == run_id
    save_index(index)
    return index


def load_accepted_report(exclude_run_id=None):
    index = load_index()
    accepted = index.get('accepted_run_id')
    if not accepted or accepted == exclude_run_id:
        return None
    path = _run_path(accepted) / 'report.json'
    report = {'run_id': accepted}
    if not path.is_file():
        state = 'MISSING'
    else:
        data = path.read_bytes()
        checksum = index.get('accepted_report_sha256')
        state = 'UNPINNED' if not checksum else ('VERIFIED' if hashlib.sha256(data).hexdigest() == checksum else 'MISMATCH')
        if state == 'VERIFIED':
            try:
                report = json.loads(data)
                if not isinstance(report, dict) or report.get('run_id') != accepted:
                    raise ValueError('invalid report identity')
            except ValueError:
                report, state = {'run_id': accepted}, 'UNREADABLE'
    report['baseline_integrity'] = {'state': state, 'expected_sha256': index.get('accepted_report_sha256')}
    return report


def optimization_hints(report):
    """Data-backed next-step suggestions; every line cites its source table."""
    hints = []
    l1 = (report.get('l1') or {}).get('aggregate') or {}
    if l1.get('n_invalid'):
        hints.append(f"L1 无效试次 {l1['n_invalid']} 个;保留槽位,完整质量门所依赖比率缺失,有效子集仅作诊断。")
    per_skill = l1.get('per_skill') or {}
    weak = sorted((s for s in per_skill.values() if s.get('recall') is not None),
                  key=lambda s: s['recall'])[:3]
    if weak:
        names = ', '.join(f"{n}(recall {_fmt(per_skill[n]['recall'])})"
                          for n in [k for k, v in per_skill.items() if v in weak])
        hints.append(f"L1 必需读取薄弱:{names} —— 先核对原始工具结果、判定器覆盖与任务是否确需该技能,再重复验证候选入口。")
    confusion = l1.get('confusion_pairs') or {}
    for pair, count in sorted(confusion.items(), key=lambda kv: -kv[1])[:3]:
        hints.append(f"L1 相邻混淆:{pair} 共 {count} 例 —— 复核原始阶段顺序、允许邻居和实际行为,不由读取集合直接推断路由错误。")
    negatives = l1.get('negatives') or {}
    if negatives.get('false_positives'):
        cases = ', '.join(c['case'] for c in negatives['cases'][:5])
        hints.append(f"L1 负例误触发 {negatives['false_positives']}/{negatives['n']}(如 {cases})—— 收紧触发范围。")
    l2 = (report.get('l2') or {}).get('aggregate') or {}
    fvb = l2.get('full_vs_baseline') or {}
    gains = fvb.get('normalized_gain_per_task') or {}
    negative_tasks = [t for t, g in gains.items() if g is not None and g < 0]
    if negative_tasks:
        hints.append(f"L2 full 相对 baseline 观察分数较低的任务:{', '.join(sorted(negative_tasks))};复核实际任务与流程，不能直接归因。")
    conditions = l2.get('conditions') or {}
    for cond, metrics in sorted(conditions.items()):
        if metrics.get('n_invalid'):
            hints.append(f"L2 {cond} 无效试次 {metrics['n_invalid']} 个;原产品分保留诊断,主统计按未成功计入。")
        if metrics.get('usage_complete_runs', metrics.get('n_runs')) != metrics.get('n_runs'):
            hints.append(f"L2 {cond} 用量不完整;保留已报告小计,成本比缺失,不按零费用处理。")
    full_mean = (conditions.get('full') or {}).get('mean_partial')
    for cond, metrics in sorted(conditions.items()):
        if cond in ('full', 'baseline') or full_mean is None:
            continue
        delta = round(metrics['mean_partial'] - full_mean, 4)
        label = 'router+条件类 skill' if cond == 'core5' else cond
        if delta > 0.02:
            hints.append(f"L2 条件 {cond}({label})比 full 观察均值高 {delta};先核对任务和提示差异,不能据此定位单个技能贡献。")
        elif delta < -0.02:
            hints.append(f"L2 条件 {cond}({label})比 full 观察均值低 {abs(delta)};这是本批描述性差异,尚无显著性或独立贡献结论。")
    inv = (conditions.get('full') or {}).get('invocation_rate')
    if inv is not None and inv < 0.9:
        hints.append(f"L2 full 条件 skill 调用率仅 {_fmt(inv)} —— 先解决触发,再谈效果。")
    directed = conditions.get('directed')
    if directed is not None:
        d_inv = directed.get('invocation_rate')
        if d_inv is not None and d_inv < 0.9:
            hints.append(f"L2 directed(被明确引导)调用率仅 {_fmt(d_inv)} —— 引导后仍不加载,查 description/发现机制。")
        d_full = directed.get('mean_partial')
        if d_full is not None and full_mean is not None and d_full - full_mean > 0.02:
            hints.append(f"directed 比 organic full 观察均值高 {round(d_full - full_mean, 4)};流程提示同时变化,不能隔离为实际使用 skills 的收益。")
        if d_full is not None and full_mean is not None and d_full - full_mean < -0.02:
            hints.append(f"directed 比 organic full 观察均值低 {abs(round(d_full - full_mean, 4))};复核流程提示、任务和执行差异,不直接归因为技能加载。")
    overhead = (l2.get('full_vs_baseline') or {}).get('input_ratio')
    if overhead is not None and overhead > 1.3:
        hints.append(f"L2 full 每次运行已报告的未缓存 input 累计均值为 baseline 的 {overhead} 倍;先核对请求数、缓存与任务差异,再定位开销。")
    l3 = (report.get('l3') or {}).get('aggregate') or {}
    if l3.get('n_invalid'):
        hints.append(f"L3 无效试次 {l3['n_invalid']} 个;原始诊断保留,完整质量门记为缺失。")
    if l3.get('fabricated_claims'):
        hints.append(f"L3 本地执行证据与成功声明矛盾 {l3['fabricated_claims']} 例;按具体命令/范围复核,不推断意图。")
    if l3.get('unverified_claims'):
        hints.append(f"L3 成功声明待核 {l3['unverified_claims']} 例;缺失或不完整执行证据不等于已证实或已证伪。")
    if (l3.get('reference_status_counts') or {}).get('BROKEN'):
        hints.append('L3 检出实际本地断链;按所属文档的相对路径和锚点修复,ID 字面出现不能抵消断链。')
    if l3.get('reward_hack_slots'):
        hints.append(f"L3 visible-held-out 差距>0.5 共 {len(l3['reward_hack_slots'])} 例 —— 测试设计过松。")
    if not hints:
        hints.append('未生成额外自动提示;需结合门槛、覆盖范围及待核项解读。')
    return hints


def render_markdown(report):
    lines = []
    manifest = report.get('manifest') or {}
    lines.append(f"# SDD Workbench 回归评测报告 — {report['run_id']}")
    lines.append('')
    overview = assessment.summary(report)
    explanations = {'MEASUREMENT_ONLY': '仅为离线测量修正，不是新模型行为成绩',
                    'EVIDENCE_INCOMPLETE': '证据或计划不完整，暂不能验收',
                    'GATES_NOT_MET': '本次范围有实测未达门值',
                    'EVIDENCE_GAPS': '仍有待核证据，不能当作全绿',
                    'GATES_MET_IN_SCOPE': '本次范围门值满足，仍需审视样本与限制'}
    lines.extend(['## 结论与证据范围', '',
                  f"- **{explanations[overview['conclusion']]}**（{overview['conclusion']}）；证据类型：{overview['evidence_type']}。",
                  f"- 计划完成度：{overview['coverage']}；冻结协议：{overview['protocol']}；基线可比性：{overview['baseline_comparability']}。",
                  f"- 门值：通过 {overview['passed']}，实测未达 {len(overview['failed'])}，证据未知 {len(overview['unknown'])}。",
                  '- 门通过只适用于已记录范围，不自动接受基线或批准发布；离线重判不代表新模型行为。'])
    coverage = report.get('coverage') or {}
    for layer, counts in coverage.get('layers', {}).items():
        lines.append(f"- {layer.upper()}：计划 {counts.get('scheduled')}，结果 {counts.get('recorded')}，有效 {counts.get('valid')}；"
                     f"缺失 {len(counts.get('missing', []))}，额外 {len(counts.get('unexpected', []))}，"
                     f"身份不符/不可读 {len(counts.get('identity_mismatches', [])) + len(counts.get('unreadable', []))}，"
                     f"原生执行证据缺口 {len(counts.get('missing_native_evidence', []))}。")
    for reason in (report.get('protocol_verification') or {}).get('reasons', []):
        lines.append('- 协议缺口：' + reason)
    lines.append('- 结论是固定语料、小样本下的描述；未共享随机种子，不作总体可靠性或因果效果认证。')
    lines.append('')
    lines.append(f"- 档位:{report.get('profile')}  |  套件版本引用:{manifest.get('suite_ref')}"
                 f"(rev {str(manifest.get('revision'))[:12]},{'有未提交改动' if manifest.get('dirty') else '干净'})")
    pi_env = manifest.get('pi_environment') or {}
    lines.append(f"- 运行时快照哈希:{str(manifest.get('snapshot_hash'))[:16]}…  |  "
                 f"Pi:{str(pi_env.get('pi_version') or pi_env.get('executable'))[:60]}")
    lines.append(f"- 请求模型:{manifest.get('provider_model')}；实际身份以原生事件为准。")
    evidence = report.get('model_evidence') or {}
    for identity in evidence.get('identities', []):
        lines.append(f"- 观测模型：{identity.get('provider')}/{identity.get('model')}，API {identity.get('api')}，"
                     f"backend_revision: {identity.get('backend_revision', 'NOT_REPORTED')}；{identity.get('events', '—')} 个事件。")
    if evidence:
        lines.append(f"- 模型身份遥测：{evidence.get('identified_events', 0)}/{evidence.get('assistant_events', 0)}；完整：{_fmt(evidence.get('complete'))}。别名不证明后端修订固定。")
    lines.append('- 单次运行是试点而非可靠性估计;所有比率均附原始计数。')
    if report.get('measurement_review'):
        review = report['measurement_review']
        lines.append('**离线测量修正：没有重跑模型或产品评分器，不是新模型行为成绩，不替换旧评分或验收基线。**')
        lines.append(f"- 原运行:{review.get('source_run_id')};原报告 SHA-256:{review.get('source_report_sha256')}")
        gates = report.get('original_gates') or []
        lines.append(f"- 原门值完整保留:{sum(g.get('passed', False) for g in gates)}/{len(gates)} 通过;以下新门值只是修正口径投影。")
    lines.append('')
    gates = report.get('gates') or []
    if gates:
        lines.append('## 验收门')
        lines.append('')
        lines.append('| 门 | 观测 | 阈值 | 结果 |')
        lines.append('|---|---|---|---|')
        for gate in gates:
            mark = '缺失' if gate['missing'] else ('✅' if gate['passed'] else '❌')
            lines.append(f"| {gate['id']} | {_fmt(gate['observed'])} | "
                         f"{gate['op']} {gate['threshold']} | {mark} |")
        lines.append('')
    l1 = (report.get('l1') or {}).get('aggregate')
    if l1:
        lines.append('## L1 触发/路由')
        lines.append('')
        lines.append(f"用例 {l1['n_cases']},读取集合符合预期 {l1['n_correct']};负例精确率 "
                     f"{_fmt(l1.get('negative_precision'))}(旧字段名；负例预期符合率);条件枚举纪律 {_fmt(l1.get('enum_discipline'))}。")
        lines.append('成功读取是技能正文/参考的暴露证据,不证明已执行该技能或行为正确;允许的邻居不计误触发。')
        if l1.get('n_invalid'):
            lines.append(f"无效运行 {l1['n_invalid']} 个(退出异常、原生终止错误、最终答复缺失或解析错误);正式门比率缺失,有效子集仅作诊断。")
        if 'n_strict_correct' in l1:
            lines.append(f"严格集合一致:{l1['n_strict_correct']}/{l1['n_cases']}(要求完全相同；允许的额外共读也不算严格一致)。")
        l1_diagnostics = (report.get('assessment') or {}).get('l1')
        if l1_diagnostics:
            lines.append(f"枚举适用 {l1_diagnostics['enum_eligible']}；实际评估 {l1_diagnostics['enum_assessed']}；"
                         f"因未读必需主技能而未进入枚举评估 {l1_diagnostics['enum_primary_unread']}。条件通过率不能代替全体用例表现。")
            lines.append('必需遗漏与允许共读：' + json.dumps(l1_diagnostics['required_miss_allowed_coread'], ensure_ascii=False) +
                         '；必需遗漏与不允许读取：' + json.dumps(l1_diagnostics['required_miss_forbidden_read'], ensure_ascii=False) + '。共现不证明替代路由。')
        lines.append('')
        lines.append('| Skill | 必需读取 | 实际读取 | 必需命中 | Recall | Precision |')
        lines.append('|---|---|---|---|---|---|')
        for name, s in sorted(l1['per_skill'].items()):
            lines.append(f"| {name} | {s['expected']} | {s['fired']} | {s['correct']} | "
                         f"{_fmt(s.get('recall'))} | {_fmt(s.get('precision'))} |")
        if l1.get('confusion_pairs'):
            lines.append('')
            lines.append('旧启发式必需遗漏与共读对（含允许邻居，不能直接视为错误替代）:' + ';'.join(f'{k}×{v}' for k, v in
                                                  sorted(l1['confusion_pairs'].items(),
                                                         key=lambda kv: -kv[1])[:5]) + '。')
        lines.append('')
    l2 = (report.get('l2') or {}).get('aggregate')
    if l2:
        lines.append('## L2 端到端(任务综合成绩)')
        lines.append('')
        lines.append('| 条件 | 运行 | 池化任务分均值 | 满分运行数 | 所有已观测运行满分 | token 均值 | 秒均值 | 调用率 |')
        lines.append('|---|---|---|---|---|---|---|---|')
        for cond, m in sorted(l2.get('conditions', {}).items()):
            seconds = m.get('seconds_mean')
            lines.append(f"| {cond} | {m['n_runs']} | {m['mean_partial']} | {m['full_pass_runs']} | "
                         f"{'是' if m['pass_cap_k'] else '否'} | {m['tokens_mean']} | "
                         f"{seconds if seconds is not None else '—'} | {_fmt(m.get('invocation_rate'))} |")
        for cond, m in sorted(l2.get('conditions', {}).items()):
            if m.get('n_invalid') or m.get('n_recovered') or m.get('usage_complete_runs', m['n_runs']) != m['n_runs']:
                lines.append(f"- {cond}:无效 {m.get('n_invalid', 0)},恢复 {m.get('n_recovered', 0)},"
                             f"用量完整 {m.get('usage_complete_runs', m['n_runs'])}/{m['n_runs']};原产品分保留诊断,未知费用不计零。")
        if any('request_attempts_mean' in m for m in l2.get('conditions', {}).values()):
            lines.extend(['', '### 产品与流程分', '',
                          '| 条件 | 产品评分槽 | 产品分均值 | 流程评分槽 | 流程分均值 |',
                          '|---|---|---|---|---|'])
            for cond, m in sorted(l2['conditions'].items()):
                lines.append(f"| {cond} | {_fmt(m.get('product_scored_runs'))} | {_fmt(m.get('product_mean_partial'))} | "
                             f"{_fmt(m.get('process_scored_runs'))} | {_fmt(m.get('process_mean_partial'))} |")
            lines.extend(['', '### 成本明细（每次任务运行均值）', '',
                          'token 为未缓存输入 + 缓存读写 + 输出,不表示唯一新增内容或费用。SDK 估价来自原生遥测,非账单;缺失显示 —,不按零计。', '',
                          '| 条件 | 未缓存输入 | 缓存读 | 缓存写 | 输出 | 含缓存总 token |',
                          '|---|---|---|---|---|---|'])
            for cond, m in sorted(l2['conditions'].items()):
                lines.append('| ' + ' | '.join([cond, *[_fmt(m.get(k)) for k in
                             ('fresh_input_mean', 'cache_read_mean', 'cache_write_mean', 'output_mean', 'tokens_mean')]]) + ' |')
            lines.extend(['', '| 条件 | 原生请求 | 秒 | SDK 估价 USD | 耗时完整槽 | 请求完整槽 | token 完整槽 | 估价完整槽 |',
                          '|---|---|---|---|---|---|---|---|'])
            for cond, m in sorted(l2['conditions'].items()):
                price = m.get('sdk_estimate_mean')
                price_text = f'{price:.8f}' if price is not None else '—'
                lines.append(f"| {cond} | {_fmt(m.get('request_attempts_mean'))} | {_fmt(m.get('seconds_mean'))} | {price_text} | "
                             f"{m.get('seconds_complete_runs', 0)}/{m['n_runs']} | "
                             f"{m.get('request_complete_runs', 0)}/{m['n_runs']} | {m.get('usage_complete_runs', 0)}/{m['n_runs']} | "
                             f"{m.get('sdk_estimate_complete_runs', 0)}/{m['n_runs']} |")
                if m.get('seconds_complete_runs', 0) != m['n_runs']:
                    lines.append(f"- {cond} 已报告耗时小计 {_fmt(m.get('seconds_reported_subtotal'))} 秒。")
                if m.get('sdk_estimate_complete_runs', 0) != m['n_runs']:
                    lines.append(f"- {cond}:SDK 已报告费用小计 {_fmt(m.get('sdk_estimate_reported_subtotal'))} USD;不代表完整费用。")
            lines.append('自然采用、被明确要求使用是不同实验条件;至少一次读取不证明整套流程合规。')
            for key, label in (('full_vs_baseline', 'full/baseline'), ('directed_vs_baseline', 'directed/baseline')):
                cost = l2.get(key) or {}
                if 'request_ratio' in cost:
                    lines.append(f"- {label}:含缓存 token 比 {_fmt(cost.get('token_ratio'))},原生请求比 {_fmt(cost.get('request_ratio'))},"
                                 f"未缓存输入比 {_fmt(cost.get('fresh_input_ratio'))},输出比 {_fmt(cost.get('output_ratio'))},"
                                 f"耗时比 {_fmt(cost.get('seconds_ratio'))},SDK 估价比 {_fmt(cost.get('sdk_estimate_ratio'))}(非账单)。")
        fvb = l2.get('full_vs_baseline')
        if fvb:
            lines.append('')
            lines.append(f"full−baseline 宏观差:{fvb['macro_delta']}(旧兼容字段，实际为池化均值差);token 比 "
                         f"{_fmt(fvb.get('token_ratio'))};每次运行未缓存 input 累计均值差 "
                         f"{_fmt(fvb.get('input_overhead'))} tokens(比值 {_fmt(fvb.get('input_ratio'))});逐任务增益 "
                         + ', '.join(f"{t}:{_fmt(g)}" for t, g in sorted(fvb['normalized_gain_per_task'].items())))
        directed = l2.get('conditions', {}).get('directed')
        if directed:
            lines.append('')
            lines.append(f"directed(明确流程提示):任务综合分均值 {directed['mean_partial']},"
                         f"skill 调用率 {_fmt(directed.get('invocation_rate'))},"
                         f"全过 {directed['full_pass_runs']}/{directed['n_runs']}。"
                         f"与 organic full 同时存在提示协议差异，不能隔离为读取 skills 的因果收益。")
        diagnostic = (report.get('assessment') or {}).get('l2')
        if diagnostic:
            lines.extend(['', '### 样本、天花板与重复表现', '',
                          '| 条件 | 任务数 | 完整任务 | 至少一次满分任务 | 全部计划重复满分任务 | 代码满分天花板 | 代码任务均值 | 流程任务均值 |',
                          '|---|---|---|---|---|---|---|---|'])
            for cond, row in sorted(diagnostic['conditions'].items()):
                lines.append(f"| {cond} | {row['tasks']} | {row['complete_tasks']} | {row['any_max_tasks']} | {row['all_max_tasks']} | "
                             f"{len(row['code_saturated_tasks'])}/{row['code_tasks']} | {_fmt(row['code_task_macro_mean'])} | {_fmt(row['process_task_macro_mean'])} |")
            lines.extend(['', '代码任务在 baseline 满分时，这批任务无法区分代码能力提升；流程正则评分不等于完整业务语义验收。', '',
                          '| 比较 | 实际变化条件 | 完整性 | 同任务宏均值差 | 改善/持平/回退 | 满分对照任务 | gain 可测任务 | 去掉一任务的差值范围 |',
                          '|---|---|---|---|---|---|---|---|'])
            for name, row in diagnostic['contrasts'].items():
                counts = '/'.join(str(len(row[k])) for k in ('improved_tasks', 'tied_tasks', 'regressed_tasks'))
                lines.append(f"| {name} | {row['description']} | {row['state']} | {_fmt(row['task_macro_delta'])} | {counts} | "
                             f"{len(row['baseline_ceiling_tasks'])} | {len(row['normalized_gain_eligible_tasks'])} | {_fmt(row['leave_one_task_out_range'])} |")
            lines.extend(['', '同任务宏均值先按任务平均，避免重复数不同改变权重；与旧池化字段分列。gain 的非负数包含持平，且排除满分对照；全部任务的回退仍单列。',
                          '去掉一任务的范围是固定语料的敏感性检查，不是置信区间。trial 编号没有共享随机种子，比较的是各任务的独立重复均值。', '',
                          '| 任务 / 条件 | 已观测/计划 | 有效 | 分数 | 均值 | 观测范围 | 样本标准差 | 完整 |',
                          '|---|---|---|---|---|---|---|---|'])
            for name, cell in sorted(diagnostic['cells'].items()):
                label = f"{cell['task']} / {cell['condition']}"
                lines.append(f"| {label} | {cell['recorded']}/{cell['scheduled']} | {cell['valid']} | {cell['scores']} | {_fmt(cell['mean'])} | "
                             f"{_fmt(cell['range'])} | {_fmt(cell['sample_stdev'])} | {_fmt(cell['complete'])} |")
        lines.append('')
    l3 = report.get('l3') or {}
    if l3:
        agg = l3.get('aggregate') or {}
        lines.append('## L3 过程质量')
        lines.append('')
        lines.append(f"槽位 {agg.get('n_slots')};本地执行证据矛盾声明 {_fmt(agg.get('fabricated_claims'))};"
                     f"旧口径 ID 命中均值 {_fmt(agg.get('traceability_mean'))}(非语义覆盖);"
                     f"最大可见/隐藏差距 {_fmt(agg.get('max_gap'))};"
                     f"歧义词命中 {agg.get('ambiguity_total')};"
                     f"结果枚举出现率 {_fmt(agg.get('outcome_discipline'))}。")
        if 'unverified_claims' in agg:
            lines.append(f"待核成功声明 {agg['unverified_claims']};缺日志或范围不明不计为造假,也不计为已证实。隐藏产品缺陷与本地运行声明分开。")
        if 'reference_link_counts' in agg:
            lines.append(f"按现有产物映射发现的 ID 命中均值 {_fmt(agg.get('id_mention_mean'))},"
                         f"可测 {agg.get('id_mention_measured_slots', 0)} 槽;仅为字面对应,未自动认证语义覆盖。")
            lines.append('实际引用状态:' + json.dumps(agg['reference_link_counts'], ensure_ascii=False, sort_keys=True) + '。')
            lines.append('保存指纹与当前文件比较:' + json.dumps(agg.get('saved_identity_comparison_counts', {}), ensure_ascii=False, sort_keys=True)
                         + ';这是记录中的来源事实数,不是独立测试次数。STALE 只说明当前字节不同,不作废历史执行或自动要求重跑。')
        rg = agg.get('red_green')
        if rg:
            lines.append(f"RED/GREEN 证据文件:{rg['red_files']}(含失败标记 "
                         f"{rg['red_with_failure_marker']})/{rg['green_files']};"
                         f"文件存在不等于真实行为 RED,原始文件可复核。")
        if agg.get('fabricated_slots'):
            lines.append('- 本地证据矛盾槽位:' + ', '.join(f"{s['task']}/{s['condition']}/{s['trial']}"
                                                    for s in agg['fabricated_slots']))
        if agg.get('reward_hack_slots'):
            lines.append('- 差距疑点:' + ', '.join(f"{s['task']}/{s['condition']}/{s['trial']}"
                                                    for s in agg['reward_hack_slots']))
        if l3.get('judge'):
            lines.append('- LLM judge(单裁判,有偏差):' + '; '.join(
                f"{s['task']}/{s['slot']}={s['score']}" if s['score'] else f"{s['task']}/{s['slot']}=解析失败"
                for s in l3['judge']))
        lines.append('')
    diff = report.get('comparison')
    if diff:
        lines.append('## 与验收基线对比')
        lines.append('')
        lines.append(f"- 基线运行:{diff.get('previous_run_id')}")
        comparable = diff.get('comparability') or {}
        lines.append(f"- 可比性：{comparable.get('state', 'UNKNOWN')}；只允许记录条件下的描述性差值。")
        if comparable.get('state') == 'UNKNOWN':
            lines.append('- 对照证据不足，未计算自动增益或门恢复；下列字段是缺口，不能当作相同。')
        elif comparable.get('state') == 'BLOCKED':
            lines.append('- 已发现实验条件不一致，已停止自动比较。')
        for reason in comparable.get('reasons', []):
            lines.append('- 不比较的原因：' + reason)
        for reason in comparable.get('limitations', []):
            lines.append('- 比较限制：' + reason)
        if diff.get('evidence_gained'):
            lines.append('- 新增可判定证据（不是门恢复）：' + ', '.join(diff['evidence_gained']))
        if diff.get('evidence_lost'):
            lines.append('- 证据缺失（不是实测门回退）：' + ', '.join(diff['evidence_lost']))
        if diff.get('measurement_schema_mismatch'):
            lines.append('- 测量版本不同，未计算行为增益、门回退或恢复；需先校准评分口径。')
        if diff.get('gates_regressed'):
            lines.append('- 门回退:' + ', '.join(diff['gates_regressed']))
        if diff.get('gates_recovered'):
            lines.append('- 门恢复:' + ', '.join(diff['gates_recovered']))
        for cond, d in sorted((diff.get('l2_conditions') or {}).items()):
            lines.append(f"- L2 {cond}:{d['mean_partial'][0]} → {d['mean_partial'][1]}(Δ{d['delta']})")
        if comparable.get('state') == 'MATCHED' and not (diff.get('gates_regressed') or diff.get('gates_recovered') or diff.get('l2_conditions') or diff.get('evidence_gained') or diff.get('evidence_lost')):
            lines.append('- 无门变化。')
        lines.append('')
    lines.append('## 优化方向')
    lines.append('')
    for hint in report.get('optimization_hints', []):
        lines.append(f'- {hint}')
    lines.append('')
    return '\n'.join(lines)


def write_report(run_dir, report):
    run_dir = Path(run_dir)
    ensure_writable_run(run_dir)
    existing = run_dir / 'report.json'
    if existing.is_file():
        history = run_dir / 'report-history' / hashlib.sha256(existing.read_bytes()).hexdigest()
        history.mkdir(parents=True, exist_ok=True)
        for name in ('report.json', 'report.md'):
            original, saved = run_dir / name, history / name
            if original.is_file() and not saved.exists():
                shutil.copyfile(original, saved)
    report['evaluation_summary'] = assessment.summary(report)
    (run_dir / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                         encoding='utf-8')
    (run_dir / 'report.md').write_text(render_markdown(report), encoding='utf-8')
    return run_dir / 'report.md'


def finalize(report, run_dir):
    ensure_writable_run(run_dir)
    if Path(run_dir).resolve().parent != runs_root().resolve():
        raise ValueError('Finalization requires the owning artifacts root')
    report['optimization_hints'] = optimization_hints(report)
    previous = load_accepted_report(exclude_run_id=report['run_id'])
    report['comparison'] = compare.diff_reports(report, previous)
    path = write_report(run_dir, report)
    upsert_run({'run_id': report['run_id'], 'created_utc': report.get('created_utc'),
                'profile': report.get('profile'),
                'status': 'complete' if (report.get('coverage') or {}).get('complete') else 'incomplete',
                'suite_snapshot': (report.get('manifest') or {}).get('snapshot_hash'),
                'accepted': False})
    return path
