# 0.6.4 受控派发与报告事实区优化结果

本轮落实两项能力：同次检查并启动真实 worker；工具维护报告事实区并在收尾只读重算。这里记录技能维护实验，业务项目仍按自己的合同验收。

状态：本轮已完成并正式发布 v0.6.4。实现、独立审阅、受影响自然试验、最终 211 个标准试次、候选与标签 CI、main/tag 集成及实际资产来源核验均已完成。没有接受新评测基线。

## 实现和审阅

- `sdd_loop.py invoke` 复用既有派发判断，阻塞/无效零启动，获准 worker 读取当次 JSON packet；真实退出、超时与进程组生命周期有独立回归。只适用于具备所需能力的 POSIX 宿主，其他宿主保留 packet/native handoff；不拦截绕过入口的操作。
- `evidence.py publish` 维护唯一事实区、保护识别出的记录与所链接声明源文件、保留区外字节及模式；`--check` 不写文件。独立 `facts_match` 区分准确负事实与篡改，退出码继续表达当前选择结果。
- Router、Converge、Finish 已接入。自然试验暴露了未指定 controller 的职责歧义，最终版本明确直接报告受托者自行执行，只有显式父级委托才交接。
- 审阅修复包含损坏记录来源、路径别名、HTML/代码区 marker、HTML 包裹的历史日志，以及 Python 3.13 链接环/组合路径兼容。Windows 两个测试夹具改为跨平台输入。维护链接测试不再要求外部实验归档在 CI 存在；这一修复留在开发分支。

受影响 recorder 70 项、checkpoint/worker 62 项通过（Linux 大小写不敏感专用项跳过，Windows 真实执行通过）；Python 3.13 Router 全套 214 项通过。历史输出与退出码按实际记录逐字对照，不把 argparse 新帮助文字宣称为旧字节不变。

## 模型观察

模型：Pi 1.3.0 / 显式 `deepseek/deepseek-flash`，核对实际身份，后端修订号未报告。原提示、权限、项目字节/模式及评分固定，失败与未采用保留，无同版本替样。

Router 两类任务各两个新会话，前后均 4/4 正确交接；候选在两个可派发会话中有一个用真实受控 invoke。13 场景定向实际启动/阻断矩阵通过。最终 Converge 和标准源为 `22b7d70`；Router 自然运行来自 `7a6c05c`，实际暴露的 47 文件及读集合逐字相同，复用证明单列。

三个小项目各两次 Converge：初版 0/6 实际发布/最终检查，明确责任后 3/6，三张机械事实表均与独立 oracle 一致。最终六份报告历史前缀、模式及受保护文件保持。正文仍有 stdout/stderr 来源错误和未经合同依据的 JSON 范围缩限各一例；其中范围缩限会话的事实表正确。组合条件“发布+最终检查+已核实陈述条件”2/6，不表示只有两份报告准确。旧版没有 publish/check 接口，不用新接口采用指标判它的整体验收失败。

收敛原生累计 token 初版 4,667,186 / 106 请求，明确责任后 6,439,930 / 133 请求；总量增加 37.98%，主要为缓存重放，未缓存输入约增 1.14%、输出约增 2.79%。原基准两槽恢复缺用量，整体差异未知；不能以四个完整配对代替六槽。费用不由累计 token 倍数直接推断。

## 最终标准回归

`20261201T110947Z-standard`：211/211 有效（76 L1、135 L2）、协议 VERIFIED、最终执行失败 0。DeepSeek Flash 身份记录完整。门槛原分为 **9 达标、1 未达标、3 未知**，不修改评分器或门槛。

- L1 原始正确 68/76，前轮 69/76；严格 63/76，前轮 65/76；负例 11/11，前轮 10/11；标签规约 51/56、Router 8/8 均保持。独立记录变量 shell 读取漏归属、Converge 读 Implement 证据手册额外暴露等边界，原分不改。
- L2 无技能/全套自然/核心五/去 Router/强制定向均值为 0.8704 / 0.9074 / 0.9148 / 0.9296 / 1.0000。全套自然前轮为 0.9222，本轮低 0.0148；同轮无技能对照为 0.8704。各条件产品评分 21 个试次均为 1.0，差异来自流程分，未建立产品质量改善证据。
- ID 引用代理 0.487，低于 0.80，原失败保留。针对本地测试成功声明，1 试次有支持、22 未核实、112 未检测到；真实性指标仍未知，不写成全局 0 伪造。
- Full/direct 各 1 次恢复，完整用量 26/27，其余三条件 27/27。原始两项 token 比门槛未知；全组已报告小计另可导出全套自然下界 1.75、强制定向下界约 54.39（80552110/1481016）。强制定向下界已超过 8，不能把原始未知当作没有成本问题；大量缓存输入不等于账单金额。

前轮指定对照源 `1e2967e` 与本轮开始 `b2a36a2` 运行字节相同，旧报告 SHA `35f685541b5d885d2ce2de48e202867dc53df55077ae93839cafdfbcf5abad76`。只读比较 MATCHED，仅支持固定题库、非共享随机种子及未报告后端修订条件下的描述。最终报告 SHA `84f8f1d670f490b91417c5086e23400ad02332e184515b25a01721d80532eaf5`。

第一次候选 standard 因已复现职责歧义而停止排入新试次：35 个已启动试次全部自然结束，176 个未启动；32 个原评分及三个已完成原生流、退出观察与消耗原样保留。不是重跑替换相同源码失败，也不与最终 211 拼接。离线测量回放因原始聚合报告不存在而拒绝，未伪造部分聚合。

## 发行与下一步

22b7 的六个发行 CI 作业和六目标临时安装/升级/回退/编辑保护均通过。两个独立构建一致，222 载荷文件 / 12 技能，ZIP SHA `42e58acd3569dd9195e5f467b30b0106365db656c8ca077ca80dbc324bf1f627`。最终仅增加排除在包外的发行记录，78 文件运行快照仍为 `53198a43d11a547041c85b70d2308228b8aba732367c445dd23c1e7f9049e1fa`。

后续优先观察可用工具的实际采用、先消费机械事实再作判断以减少重复读取，以及合同归因/结果流来源。评测器后续可以区分阶段入口与共享资源读取，并支持缺失用量的界限推断；本轮冻结评分不改。本版提供可实际调用的机械保障，不宣称全流程稳定降本或普遍语义准确。

正式发布于 `2026-12-01T13:09:10Z`。远端 main 与 annotated `v0.6.4` 均指向 `5c21248be1455165d275d03dfd5c3fe263579a16`，标签对象为 `596bed24c25624b89d3a5f6523f91c8a6b316ce0`。[GitHub Release](https://github.com/Fovercon/sdd-workbench/releases/tag/v0.6.4) · [成功的标签工作流](https://github.com/Fovercon/sdd-workbench/actions/runs/46652248236)

实际下载四个资产的摘要与 GitHub 元数据一致，ZIP/manifest/SHA256SUMS 与两次精确提交复建逐字节相同；三个 Sigstore 验证均绑定仓库、工作流、tag 和精确源提交，21 个核验命令全 0。GitHub `immutable=false` 按实记录，不宣称远端锁定。发布后的最后一次维护提交只更新优化目录中的状态与证据索引，相关本地文档/链接检查通过，不改变包内容或重跑模型。

## 证据索引（仓库外原档）

- [原始标准报告](/home/wangyuan/.sdd-regression/experiments/controller-execution-064-20261201-h_0z_vx9/standard-release-final-role/runs/20261201T110947Z-standard/report.json)
- [指定旧运行的只读对照](/home/wangyuan/.sdd-regression/experiments/controller-execution-064-20261201-h_0z_vx9/FINAL-STANDARD-COMPARISON.json)
- [标准独立复核](/home/wangyuan/.sdd-regression/experiments/controller-execution-064-20261201-h_0z_vx9/FINAL-STANDARD-COUNTERREVIEW.md)
- [Converge 最终人工分裁](/home/wangyuan/.sdd-regression/experiments/controller-execution-064-20261201-h_0z_vx9/converge/22b7d70ce1e7/candidate/MANUAL-CONVERGE-AUDIT.json)
- [Converge 独立反证](/home/wangyuan/.sdd-regression/experiments/controller-execution-064-20261201-h_0z_vx9/converge/22b7d70ce1e7/INDEPENDENT-COUNTERREVIEW.md)
- [Router 独立复核](/home/wangyuan/.sdd-regression/experiments/controller-execution-064-20261201-h_0z_vx9/router-natural/INDEPENDENT-COUNTERREVIEW.md)
- [用量分项](/home/wangyuan/.sdd-regression/experiments/controller-execution-064-20261201-h_0z_vx9/FORWARD-USAGE-COMPONENTS.json)
- [停止中途调度的实际记录](/home/wangyuan/.sdd-regression/experiments/controller-execution-064-20261201-h_0z_vx9/INTERIM-STANDARD-ENDED.json)
- [最终源码双构建与六目标安装](/home/wangyuan/.sdd-regression/experiments/controller-execution-064-20261201-h_0z_vx9/INSTALL-BUILD-RESULTS-22b7d70.md)

- [实际发布下载与来源核验](/home/wangyuan/.sdd-regression/experiments/controller-execution-064-20261201-h_0z_vx9/RELEASE-PUBLISHED-VERIFICATION.md)
- [21 个实际核验命令及结果](/home/wangyuan/.sdd-regression/experiments/controller-execution-064-20261201-h_0z_vx9/release-download-v0.6.4/verification.json)
