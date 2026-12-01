# 0.6.4 控制器执行接入计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 将前置门禁接入实际 worker 调用，并由工具维护和复核报告事实段；完成行为评测、完整回归和 0.6.4 标签发布。

**Architecture:** 复用 `sdd_loop.dispatch` 增加 gate-then-call 的 `invoke` 入口；获准的 worker argv 来自控制器，不从检查点执行命令。复用 `verify/current_selection/verification_report` 增加显式写入 `publish` 和只读 `publish --check`；只维护报告中的一个事实区，模型继续负责覆盖和判断。

**Tech Stack:** Python 3 标准库，现有技能、测试、Pi 1.3.0 与标签发布工作流。

**Spec:** 用户本轮明确授权优化待办 1、2，并在完成后推送 0.6.4；上下文与基准见 [本轮之前的结果](MECHANICAL-GATES-RESULTS.md)。接口取舍由维护者在这一授权内确定。

## Global Constraints

- 保留阶段权限、小任务直达路径和旧 `status/identity/dispatch`、旧 `verify` 三种输出兼容。已有 mission 授权覆盖当前卡即可，不增加逐卡审批。
- 缺证明表示证明缺口；保留历史闭片、真实完整测试范围、无关文件变化后的适用证明复用和当前硬 DAG。
- 工具不认证断言、覆盖、环境、独立性、授权真实性；不得声称能拦截不通过入口的宿主派发或直接编辑。
- 事实发布仅用于已有写入授权的报告。历史记录、冻结项目格式、自足字段和报告外部人工判断字节保持；纯只读任务保留只读接口。
- 无新依赖、通用工作流引擎、强制全项目台账或新增模型选择回合。
- 开发在 `codex/controller-execution-064`，不改实际 skill 安装、不 `--accept`、不复用或移动既有标签。原始实验及评分保留在仓库外。

## Review Focus

- stale/缺证明/错误卡/待决/预算/畸形输入时 worker 必须零启动。
- worker 获得当次校验的精确 packet；失败、超时和退出 0 都不能直接写成闭片。
- 旧事实区不能为下一次验证自造输入引用；报告自身是记录源或日志时不得写。
- 发布后的手工改写、源码漂移与坏引用必须在只读检查中非零；不能由外层管道 0 认证。
- 损坏 marker、链接别名、并发目标修改不能破坏既有报告；正常人工判断段变化不自动使事实失效。

## Task 1: 受控前置派发

**Files:** `skills/sdd-workflow-router/scripts/sdd_loop.py`、`skills/sdd-workflow-router/tests/test_sdd_loop.py`、`skills/sdd-workflow-router/references/checkpoint-helper.md`。

**Interfaces:**
- 保留现有只读 `dispatch`；新增 CLI `invoke CHECKPOINT --root ROOT --slice ID --card PATH --timeout SECONDS --worker PROGRAM ARG...`。
- `--worker` 为最后一个 helper 参数，argv 完全来自当前获准控制器；timeout 为有限正数且不超过 2,000,000 秒，超上限在启动前拒绝，不接受后静默缩短。只在 invoke 接受这两个参数。
- 同次读取 checkpoint 原始字节、调用已有 dispatch、绑定 checkpoint SHA；仅 READY 时启动一次 argv，以项目 root 为 cwd，将完整 packet 作为 JSON stdin。worker stdout/stderr 走 stderr，CLI stdout 为紧凑结果 JSON，避免结果与 gate 混为同一协议。
- 返回 0 仅表示 gate READY 且实际 worker 退出 0，结果明确 `worker_started`、真实 `worker_exit` 和 dispatch；已知阻断/worker 非零或超时返回 1，无效输入/启动失败返回 2。不得写 checkpoint 或伪造 SLICE_DONE。
- 审阅修正：invoke 的受控执行先支持 POSIX 会话/进程组；超时、中断及直接 worker 结束时回收该组的普通子进程，避免捕获管道被遗留子进程拖住或出现迟到写入。无法提供这项执行所有权的宿主在启动前返回 2，沿用只读 packet/native handoff；旧诊断仍跨平台。故意逃逸的新会话不在保证内，不增加通用沙箱或平台 job 管理器。

- [x] 写正向真实 child 读取 stdin/写见证，以及 stale/missing/card/authority/budget/invalid/independent-future、worker 非零/超时测试；观察新能力缺失造成 RED，日志保存在本轮外部目录。
- [x] 最小实现并运行目标 tests；原 helper 状态输出与 1e 基准兼容。
- [x] 独立任务审阅通过后提交本任务文件；根控制器后续更新 RUN 实际入口。

## Task 2: 受管报告事实段

**Files:** `skills/sdd-implement-slice/scripts/evidence.py`、`tests/test_slice_evidence.py`、`skills/sdd-implement-slice/references/evidence-records.md`。

**Interfaces:**
- 新增 `publish --root ROOT --document INPUT --report-from REPORT [--current auto] [--check]`。只支持自动当前选择，默认 auto；旧 verify 的选项、输出、退出语义不改。
- 受管区为独占的 `<!-- sdd-evidence-facts:start -->` / `<!-- sdd-evidence-facts:end -->`；首次追加完整区，后续只替换区内事实表，保留其他字节和既有文件模式。stdout 返回简短 JSON 状态/目标/选择，模型不再复制表。
- `--check` 不写文件，重算完整证据与当前选择，再逐字检查事实区。成功仅在选择 CONFIRMED 且实际区与重算值一致时 exit 0；已知阻断或陈旧/改写为 1，结构/引用/路径无效为 2。
- 安全解析后的 BLOCKED/INVALID 可在显式发布时更新负事实和诊断，并保持非零；不安全路径、原始输入读取失败或损坏的受管布局不写。
- input==report 时先排除旧受管区再读取引用，不能自我续命。拒绝写原记录日志/任一 linked record 的 declared source、软/硬链接目标及损坏、重复、倒置或代码区内的 marker。
- 使用同目录原子替换和目标变更检测；不宣称跨文件快照原子性或 OS 沙箱。纯只读检查不得创建目录、临时文件或 lock。

- [x] 写发布成功、只读检查、真实源漂移/篡改/负诊断、旧自引用、self-source、日志/别名、坏 marker、目标冲突及外部判断修改的行为测试；观察新能力缺失 RED。
- [x] 最小实现，运行 recorder 目标套件和旧三模式字节兼容对照。
- [x] 独立任务审阅通过后提交本任务文件。

## Task 3: 现有消费者接入

**Files:** Router `SKILL.md` / `closed-loop-model.md`、Converge/Finish `SKILL.md` 与现有 artifact 模板、维护结果文件。

- [x] RUN 的适用 checkpoint Ready-card 入口使用 invoke 接受实际 worker 结果；没有 CLI worker 的宿主明确使用只读 packet handoff，披露强制边界，不伪造 API。
- [x] 对 bundled records 且报告写入已授权的 Converge，由直接负责报告的 agent 在判断段完成后自行 publish；仅显式委托时交给指定父控制器；Finish 在消费报告时 `publish --check`，最终修改后复核。纯只读/冻结报告/部分安装沿用已授权项目证据，保留限制。
- [x] 不复制整个 helper 手册、台账或命令日志；模板只容纳一个受管事实区和必要引用。
- [x] 独立整体代码与方法审阅，修复实际问题。

## Task 4: 行为验证和发布

评测发现并修复：7a6c05c 的六个自然收敛会话均读到指引但未发布，其中明确将其留给未指定 controller 的实际案例确立了职责歧义。22b7d70 明确直接报告受托者自行发布/最终检查，仅显式委托交给父控制器。旧六样本原封保留；旧 standard 在35个实际启动试次全部自然结束后终止调度，176个未启动，不混入新源码的完整211。原始评分/用量及中途停止原因保留，不用补跑替换相同条件的失败。

外部材料目录：`/home/wangyuan/.sdd-regression/experiments/controller-execution-064-20261201-h_0z_vx9`。前轮标准候选 `1e2967e` 的运行源与本轮开始 `b2a36a2` 相同，原报告 SHA 与模型身份保留；相同 scorer/corpus/gates/inputs 可作逐项描述性对照，未知成本不补零。

- [x] 定向：真实 gate→child 的阻断/恢复/独立/失败路径，记录当次 packet 与实际启动见证；报告生成/负事实/篡改检查由独立 oracle 在动作后判定。
- [x] 用匹配写入已授权的自然 Converge 任务验证基准与候选（至少每组 5 个新会话）；冻结提示、项目原始字节、权限、评分标准；人工复核每个标记。保留未启动、失败、provider 恢复和成本未知，不以补跑换样。
- [x] 使用注册模型 `deepseek/deepseek-flash`，记录实际身份与后端未报告限制。比较观察记录、命令次数和测试用例数时保留各自单位，不按是否出现更多 ID 判语义成功。
- [x] 对确切最终运行源完成受影响 forward 和 `python3 evals/regression/run.py --profile standard --suite-ref EXACT_COMMIT`，同口径对照旧报告，不 accept。完成本地 package、主单元、router、context、regression harness 和相关发布 CI 检查；UI 未改不新增 UI 实现。
- [x] 从 `origin/main` 形成独立发行树，仅选本次已验证的运行文件、依赖测试和发行文档；保留发行 CI，不混入维护 evals 或优化草稿。bump 0.6.4，确认运行 bytes 与已评测候选一致。
- [x] 临时目标执行六种安装/升级/回退/用户编辑保护、确定性双构建；候选 CI 通过后 ff-only main，推新 annotated v0.6.4。用户本轮已明确授权推送发布，无需再次索取许可。
- [x] 等标签 Release 完成，下载四资产，核 SHA、包版本与本地复建，并按仓库/工作流/标签/精确提交验证 Sigstore bundle；报告真实模型边界和发布 URL。

发布收尾：远端 main 与 annotated v0.6.4 均为 `5c21248be1455165d275d03dfd5c3fe263579a16`；标签工作流 `46652248236` 成功，实际四资产下载、双构建和三份 Sigstore 来源验证均通过。原始模型评分及未知用量保留，未执行 --accept。本次收尾只更新排除在包外的维护状态，不重复模型评测。
