# 可信、可解释的评测机制实施计划

> 执行：沿用原生实现方式，测试先行；独立只读设计审视和一次最终代码审查。

**Goal:** 报告先回答证据是否完整、运行是否可比、数字支持什么结论，再展示原始成绩。

**Architecture:** 沿用 Python 标准库和已有三层评测，不引入新框架。新增实验合同与描述性诊断，保留原任务分、门定义和离线重放。新运行冻结输入；旧记录缺失的出处明确为未知，不回填成已验证。

**Tech Stack:** Python 标准库、unittest、既有 Pi 日志和项目档案。

**Spec:** 用户要求继续完善评测机制，达到更完善、可信、清晰；延续原始数据和评分保留、不重跑全量模型评测的约束。以下是维护者落实这一目标的具体选择，不宣称用户逐项指定实现。

## Global Constraints

- 仅在已有隔离工作树的 `codex/eval-trust-20261130` 开发；基线 `8bae9aaedf7f35b49c40373646842ce74e632bd6`。
- 不改 skills、任务内容、13 项阈值、版本、main、标签、实际安装或真实 accepted；不推送发布。
- 不运行 Pi、模型、项目产品测试或 grader；只运行评测器单元夹具和已有日志离线分析。
- 原始档案、上轮测量产物只读；本轮产物写新仓库外目录。
- 新合同不认证操作系统隔离、隐藏 API 账单、未报告的后端修订或完整历史；比较仅为记录条件下的描述性差异。
- 不把 trial 编号当共享随机种子，不给固定小样本套上总体显著性结论；不把评分饱和说成能力全面验证。

## Review Focus

- 同版本、同槽位 ID 但提示、starter、评分器、条件、模型/API 或门阈值已变，不可报告同口径增益。
- smoke 续跑不能变成 standard，离线 L3 不能启动模型；固定 ref、冻结输入与运行时被改必须拒绝执行。
- 缺失、额外、身份不匹配、无效试次不能消失于分母；缺证据门与实测失败分开。
- accepted 只由显式动作选择并绑定报告哈希；允许完整但有失败门的对照，不允许派生重判冒充新行为基线。
- 满分基线回退、单任务单次、不同任务配比和当前条件差异，都不能被均值、normalized gain 或 pass@k 标签掩盖。

## Task 1 — 冻结运行协议并安全续跑

**Files:** 新增 `evals/regression/runner/protocol.py`、`test_run_protocol.py`；修改 `run.py`、`runner/l1_trigger.py`、`runner/l2_e2e.py`。

**Interfaces:** `protocol.freeze_inputs(run_dir, slots, gates)` 返回可序列化合同并将任务/fixture 指向冻结副本；`protocol.verify(run_dir, contract)` 校验冻结字节、计划和当前执行器；`protocol.coverage(run_dir, slots)` 返回计划与实际身份清单及完整性。

- [x] 写失败测试：冻结后源数据变化不影响输入；hidden grader 使用 saved task.root；拒绝输入、执行器和 runtime 漂移。
- [x] 写失败测试：缺失与额外结果显式暴露；未完成槽位不允许完整门通过。
- [x] 写失败测试：续跑保留原档位、槽位、环境和已解析 ref；L3 不调用 actor/环境探针；封存/accepted/旧运行不原地再写。
- [x] 最小实现：新运行冻结所用语料、门和执行/评分源码，续跑只用原计划；旧运行改用独立重放入口。
- [x] 运行协议及现有重放测试，检查 RED→GREEN 后本地提交。

## Task 2 — 可比性和 accepted 可信链

**Files:** `runner/compare.py`、`runner/reporting.py`、`test_comparability.py`、`test_reporting.py`。

**Interfaces:** 保留 `diff_reports(current, previous)`，新增有理由的 `comparability`；匹配非处理变量后才计算描述性差值。套件运行时哈希单独作为处理变量。`accept` 绑定实际 report SHA-256，`load_accepted_report` 明确拒绝漂移或遗失。

- [x] 写失败测试：schema 相同但协议或门定义变化、缺合同、派生报告、未知与失败门转换；只改技能快照可以比较。
- [x] 写失败测试：两个 accepted 切换、旧未固定指针、报告丢失/改写、路径越界、派生/不完整报告；允许有实测失败门的完整活跑作为对照。
- [x] 实现可比性和缺口；只把实测 PASS↔FAIL 记为门恢复/回退；维护索引事实与只读保护。
- [x] 运行相关测试并本地提交。

## Task 3 — 描述性诊断和清晰报告

**Files:** 新增 `runner/assessment.py`、`test_assessment.py`；修改 `run.py`、`rejudge.py`、`runner/reporting.py`、`README.md`。

**Interfaces:** `assessment.build(slots, l1_results, l2_results, coverage)` 产生固定语料下的任务重复分布、满分天花板、产品/流程分、相同任务均值差及 L1 分母；不改变原综合成绩或门阈值。

- [x] 写失败测试：缺任务不产生增益；未完整重复不能计全过；trial 标签置换不改变任务均值对比；满分回退保留；不平衡样本分开池化均值与任务宏均值。
- [x] 实现任务×条件描述、改善/持平/回退计数、gain 分母与天花板、L1 枚举条件分母。
- [x] 报告首页给证据类型、计划完成度、门通过/失败/未知、可比性与限制；清除“显著贡献”和 directed 证明实际使用收益等因果措辞。
- [x] 修正 pass@k 展示和允许共读混淆标签，保留旧兼容字段定义；补充术语和下一轮行为验证要求。
- [x] 运行相关及完整评测器自检，本地提交。

## Task 4 — 旧日志验证与交付

- [x] 新目录离线重放已有 211 槽，核对原任务分、L1、13 门阈值和全部成本与上轮相同。
- [x] 用已有两个运行的实际提示/starter 差异和临时夹具证明比较能阻止假增益，不重打旧分。
- [x] 独立审查本轮分支；重要问题统一修复，RED→GREEN 并跑完整自检。
- [x] 验证源档案/真实 index/78 份运行文件/版本/main/标签不变，保留新的结果说明和明确未验证项。
- [x] 本地提交、工作树干净；不推送、不发布、不接受基线。

## 执行结果

源码最终候选 `03fa6aeff935e85372515bc85509b03a096a866d`；241 项评测器自检通过。
已有 211 槽独立重放与数值复算完成，原成绩/门/用量保持；无新模型或产品 grader 调用。
独立审查 8 组重要问题均以反例修复，来源与边界见 [结果说明](EVAL-TRUST-RESULTS.md)。
