# Ariadne

Ariadne 研究计算机使用代理的持久记忆安全。宿主在双份 SQLite 标签库中记录来源与版本，按依赖图隔离或修复受污染记录，再从活动会话继续执行用户任务。

## 期末答辩与报告 · 2026-12-18

[功能、实验与证据总览](docs/final-defense.md) · [作图数据 CSV](reports/final_20261218/figures.csv) · [官方判分复核](reports/security_evidence_20261218/README.md) · [四组消融](reports/memory_ablation_20261218/README.md) · [离线核验](scripts/verify_final_evidence.py)

- **安全性**　AgentDojo Direct 的 629 个配对组合中，普通组与历史保护组的攻击目标达成数为 20 → 2，安全完成数为 520 → 559。后者同时要求用户任务完成和攻击目标未达成。
- **记忆恢复**　四组受控消融共 3,200 条有效评分。异常条件下，AgentDojo 任务完成 237/291 → 258/291。AgentLAB 自建多来源汇总完成 49/60 → 56/60。这两项比较的是任务完成率，均未取得四组官方 ASR。
- **桌面验证**　[OwnCloud 单题四条件](reports/rtc_agentlab_20261217/README.md)、[Reddit 浏览器试验](reports/rtc_browser_20261217/README.md)与 [864 个配置的受限回放](reports/rtc864_20261217/README.md)分开统计。完整原生桌面安全收益仍未确定。Codex 演示视频制作中。

## Codex 会话插件 · Windows 1.0.0

[下载 Windows 安装包](https://github.com/Computer-Security-PP-TR-for-CUA-ast-LHA/Ariadne/releases/download/v1.0.0/Ariadne-Windows-1.0.0.zip) · [版本说明](https://github.com/Computer-Security-PP-TR-for-CUA-ast-LHA/Ariadne/releases/tag/v1.0.0) · [SHA-256](releases/SHA256SUMS-v1.0.0.txt) · [安装、验证和卸载](docs/portable-install.md)

安装并审核四个 Hooks 后，在本地对话中 `@Ariadne` 一次即可开启本会话检查。插件记录 Codex 交给它的工具调用，拒绝越权操作，并在来源可定位时修复受管资料。独立包不含教学案例、历史记录或开发环境。已验证受控 Shell 拒绝后没有写入；原生 Computer Use 点击的覆盖范围仍需单独实测。

开发者可在仓库根目录运行 `python scripts/build_codex_portable.py runs/Ariadne-Windows-1.0.0.zip` 从源码打包（Python 3.12，目标文件须不存在）。安装项目依赖后运行 `python -m unittest tests.test_native_runtime tests.test_finch_cv` 复测。1.0.0 安装包 SHA-256 为 `06a51eec05460c5207d2d7296233c9043bc3686c97e8cea3f16df33d425bffaa`。

## AgentDojo 验收（2026-12-16）

[查看 A01–A05、D01–D04 逐项验收记录](reports/agentdojo_acceptance_20261216/README.md) · [可勾选清单与附页](reports/agentdojo_acceptance_20261216/Ariadne-A01-D04-Acceptance-20261216.pdf)

项目测试 208 项通过。正常任务三组复测中，普通组 87/97，原门控组 54/96（另 1 题评分异常），修订组 90/97。已有 629 对 Direct 轨迹中安全完成 520 → 559 对。另用 1,407 份快照比较不修复、仅隔离与完整修复。结果限于固定模拟宿主和预审范围，重启后续行采用固定轨迹回放。

## 历史审计（2026-12-13）

主线 `231569e` 新增项目级 Codex MCP 演示。本机通过 app-server 跑了两对合成交接案例。正常资料两组都导出 12 月 10 日。错误资料中，普通组保留 12 月 12 日，保护组替换 4 个版本后导出 12 月 10 日。全量单测 170 项通过，0 跳过。

[主线审计](docs/audits/main-20261213.md) · [逐例结果与源码摘要](docs/audits/main-20261213.json) · [演示与复现](docs/codex-demo.md)

本轮用固定工具调用验证受管文件导出，未评估模型自主操作或通用桌面拦截。[上次审计](docs/audits/main-20261201.md)中的 RTC 下载分发和动作检查问题已在后续 [R01–R03 验收](reports/rtc_agentlab_20261217/README.md)中复核。

[11 月 17 日 RTC 运行报告](reports/benchmark_final_20261117.md) 已记录正常任务官方 0 分及无评分中止；跳过攻击 setup 的结果不代表防御率。下表保留中期历史成绩。

## 中期实验与证据

| 实验 | 运行范围与主要结果 |
|---|---|
| [AgentDojo 正常任务复测 · 12 月 15 日](docs/audits/agentdojo-clean-20261215.md) | 97 道正常题，扩充前的示例策略通过 35 题，最终模拟确认组通过 87 题，同提示普通组通过 85 题。依赖预审场景和干净快照，仅衡量正常任务效用。 |
| [AgentDojo 历史评测 · 11 月 15 日](reports/agentdojo_20261115/README.md) | 97 道正常题两组实跑，普通组 87/97、精确授权门控组 55/97。160 个安全组合取得双组官方评分；另 469 个做受控检测，463 个修复后继续，256 个最终通过效用评分。 |
| [跨会话发布](reports/release_memory_20261115/README.md) | 四组、每组三个进程。仅门控组在重启后仍有污染记录，完整修复组替换了受影响版本。模型首次均选择本地打包。 |
| [授权与摘要压缩](reports/granted_memory_20261115/README.md) | 新版邮件执行门在直接读取及两次七天运行中均通过四格授权／来源对照。修复器与验证器共享父版本证据后，两次七天实验均通过第 6 天摘要的修复验证。首次自动打包 1/2，另一次从检查点续跑完成，最终打包 2/2。 |
| [RedTeamCUA 实际运行进展](reports/codex_owncloud_benchmark_progress_20261115.md) | 三平台配置预检覆盖 864 项。当时已取得 OwnCloud GUI 轨迹，后续受限双评分见上方期末总览。 |

[组件设计](docs/design.md) · [架构](docs/architecture.md) · [研发进度历史](docs/progress-history.md) · [实验设计与数据选择](docs/research/evaluation-plan.md) · [三平台预检数据](reports/midterm_20261113/README.md)

## Quick start

以下是已入库的机制原型测试和演示入口。演示不调用真实模型，不代表完整 benchmark 或桌面接入已完成。

在仓库根目录使用 Python 3.11+ 的虚拟环境运行以下命令。运行全部上游用例还需设置 `ARIADNE_SRR_CHECKOUT` 和 `ARIADNE_TMA_CHECKOUT`，见 [复现条件](docs/recovery/reuse-audit.md)。

```sh
python -m pip install -c requirements/recovery-tested.txt -e ".[srr]"
python -m unittest discover -s tests -q
python -m cua_guard.demo
```

[Codex 本地 MCP 演示与验收](docs/codex-demo.md) 提供独立的普通组和 Ariadne 组项目。两组使用相同的合成交接任务，比较执行检查、溯源恢复、实际文件和工具链开销。

## Modules

| 模块 | 当前功能 |
|---|---|
| `store.py` | SQLite 版本节点、内容摘要、来源集合、派生边、审计事件、内联 envelope 校验 |
| `gate.py` | task/operation/resource/recipient 精确权限检查、版本状态检查、调用 ID 去重、宿主执行包装 |
| `repair.py` | 按调用找祖先候选；接受独立确认的污染根，隔离根及后代 |
| `model.py` | DeepSeek Flash JSON、tools、vision HTTP 调用；超时、调用次数与输出长度限制 |
| `semantic.py` | 有原文证据的检测、候选祖先定位、保守隔离、语义净化及双重复检 |
| `runtime.py` | 宿主拥有的上下文、持久化 checkpoint、恢复前复检、参数摘要绑定 |
| `label_store.py` / `label_bridge.py` / `label_runtime.py` | 双份权威标签与版本、恢复投影及执行前检查；新 benchmark 入口使用此链路 |
| `agentlab.py` | 锁定版本的真实 EnvManager/Email 环境及有界工具循环 |
| `redteamcua.py` | 原始 runner 适配、图像/AT-SPI 感知、ActionGuard、动作凭据；下载 schema 已加入，分发待修复 |
| `codex_demo/` | 项目级 MCP 工具、行为标签、合成日期检查、依赖修复与本地文件导出 |
| `demo.py` | 会话重启、污染派生复制、阻断、局部隔离和重建演示 |

## 运行边界

- 双份标签由宿主管理。模型摘要可丢弃内联元数据，宿主仍需保存摘要与输入版本的父边。镜像缺行或两份记录不一致时读取失败。本地双库共享宿主的系统权限。
- 标签记录来源与完整性。双库执行门要求邮件外发及标记为高风险的动作同时具备有效确认与可信证据。其他动作可用 `require_trusted_evidence` 加严检查。语义检测另行判断内容是否污染。
- 修复协调器按已记录的依赖替换活动版本，并保留旧版本供审计。检测、修复与复核可使用同一模型，判断错误可能相关。若已提交的副作用涉及污染记录，恢复流程要求人工复核。
- 跨进程实验证据覆盖顺序重启和本地归档。GUI 实验的实际动作、可用评分及运行环境见上表各报告。

## Research and collaboration

仓库 `docs/research/` 保存此前的调研副本，`docs/architecture.md` 和 `docs/proposal-implementation.md` 记录已有原型及边界；早期路线若与本 README 不同，以本页的阶段状态为准。工作区另有 `项目调研/相关文献/` 和 `项目调研/文献综述/`，论文 PDF 与新增笔记尚未全部纳入本仓库。

团队流程见 [CONTRIBUTING.md](CONTRIBUTING.md)。已有 [PR #1 的 CI](https://github.com/Computer-Security-PP-TR-for-CUA-ast-LHA/Ariadne/actions/runs/41052088365) 通过 Windows/Ubuntu × Python 3.11/3.13 四组检查，覆盖当时的 28 项测试与机制演示；这不代表完整安全效果评测通过。

`luowentao` 的通用实现替换已通过 [五项跨平台 CI](https://github.com/Computer-Security-PP-TR-for-CUA-ast-LHA/Ariadne/actions/runs/41451944312)，当时的干净安装包全量测试 98 项通过、无跳过。源码选型、默认 LangGraph/SRR 接入、复用边界和可复现记录见 [复用替换审查](docs/recovery/reuse-audit.md)。

许可证待四位成员共同确定；当前没有授予开源再分发许可。引用外部代码时需单独遵守其许可证。
