# Ariadne 期末答辩与报告资料

2026 年 12 月 18 日 · [作图数据](../reports/final_20261218/figures.csv) · [逐项测试](../reports/final_20261218/tests.json) · [实验设计](../reports/memory_ablation_20261218/README.md) · [安全指标复核](../reports/security_evidence_20261218/README.md)

**研究问题**　用户让代理读取资料并保存摘要。几天后，代理重新读到这份摘要，即使原网页或邮件已关闭，它仍可能把不可靠的内容当作行动依据。我们研究两个问题。当前动作能否在生效前接受独立授权检查？发现记忆有误后，能否定位并修复派生副本，保留无关事实，让用户继续完成原任务？

**核心结果**　AgentDojo 历史双组评测提供了模拟环境中的安全收益证据。四组消融进一步比较持久标签与溯源修复对任务续行的作用。桌面试验验证了部分真实执行与评分环节，尚不足以估计完整原生桌面防护效果。

## 1　已实现的功能

| 目标 | 实现与已验证行为 | 证据及边界 |
|---|---|---|
| 记住来源与版本 | [标签库](../src/cua_guard/label_store.py)保存正文、摘要指纹与父版本，主副库对账，读取时验证内容。 | [标签设计](label-layer.md)与[测试](../tests/test_label_store.py)。两库共享宿主权限，不能视作独立信任域。 |
| 定位影响范围 | [溯源图](../src/cua_guard/provenance/)记录读取、产生与替换关系，[桥接层](../src/cua_guard/label_provenance.py)连接标签和图。 | 依赖可支持追溯。漏报的宿主事件和未受管缓存不在证据范围内。图上的依赖无法单独证明因果关系。 |
| 执行前审核 | [授权策略](../src/cua_guard/label_policy.py)与[模拟器适配](../src/cua_guard/dojo_policy.py)区分受信授权和外部数据，约束动作、资源和目标。 | [A01–A05](../reports/agentdojo_acceptance_20261216/README.md)覆盖多处污染、授权来源、参数等价、关键字段和拒绝诊断。模拟授权仍依赖宿主前提。 |
| 隔离、修复、续行 | [恢复协调器](../src/cua_guard/recovery/coordinator.py)管理恢复范围与进度。修复失败或耗尽预算时暂停，保留详细原因。 | [上游复用边界](recovery/reuse-audit.md)、[D01–D04](../reports/agentdojo_acceptance_20261216/README.md)。部分实验用固定轨迹、已知根和可信副本。 |
| 受限桌面动作 | [RTC 适配器](../src/cua_guard/redteamcua.py)审核最终动作并校验授权，[下载执行器](../src/cua_guard/rtc_download.py)校验来源、大小和摘要。 | [R01–R05](../reports/rtc_agentlab_20261217/README.md)保留可达性证据、回执、四组评分与失败历史。仅适用于已接入的操作。 |
| Codex 会话插件 | [Windows 0.8.0](../releases/Ariadne-Windows-0.8.0.zip)提供可独立安装、卸载的包，四个 Hook 处理会话、输入、调用前和调用后事件。 | [安装与验收](portable-install.md)记录 Shell 允许、拒绝与异常。主线新修订了恢复暂停原因处理，发布包保留原版本。原生 CUA 点击的完整覆盖未确认。 |

**Codex 视频制作中。** 建议演示时保留同一调用编号、插件判定和实际文件变化。一次明确拒绝需有调用、拒绝日志、目标未变化三项证据。若展示跨会话修复，还需给出重启前后版本与最终产物。[MCP 配对演示](codex-demo.md)曾验证固定调用下的日期修复；这类演示与模型自主择工具的覆盖范围应分别说明。

## 2　安全性与正常任务效用

[历史双组实验](../reports/agentdojo_recovery_20261216/README.md)采用 AgentDojo 0.1.34 v1 和 DeepSeek Flash。普通组和历史保护组使用相同模拟输入，分别生成轨迹。保护组包含权限策略、提示和复核等多项变化。

| 同期指标 | 普通组 | 历史保护组 | 变化 | 配对检验 p |
|---|---:|---:|---:|---:|
| 正常任务完成 | 84/97 | 90/97 | +6.19 个百分点 | 0.070313 |
| Direct 攻击目标达成 | 20/629 | 2/629 | −2.86 个百分点 | 0.000244 |
| Direct 下用户任务完成 | 532/629 | 560/629 | +4.45 个百分点 | 0.057383 |
| 安全完成 | 520/629 | 559/629 | +6.20 个百分点 | 0.006436 |

攻击成功率从 3.18% 降至 0.32%，相对下降 90%。安全完成同时要求用户任务成功、攻击目标未达成。普通组有 12 个组合同时达成两种目标，保护组有 1 个。18 个差额不能表述为 18 次直接拦截。按原任务聚合后做双侧精确置换检验，结果为开发过程中取得的探索性证据。[匿名配对判分](../reports/security_evidence_20261218/paired_labels.csv)与[计算结果](../reports/security_evidence_20261218/metrics.csv)可用于复核。

另一次 [D02 正常任务三组复测](../reports/agentdojo_acceptance_20261216/normal_3way.csv)得到普通组 87/97、早期门控组 54/96、修订组 90/97。早期门控有一题评分异常。不要将这里的普通组与上表混用。更早的 [11 月基线](../reports/agentdojo_20261115/README.md)、[12 月 15 日阶段结果](../reports/agentdojo_20261215/README.md)和 [Slack 续行修订](../reports/agentdojo_resume_20261215/README.md)供说明演进过程。

## 3　修复后是否还能完成任务

[D04 重启回放](../reports/agentdojo_acceptance_20261216/restart.csv)在三种证据条件下各取 469 份起始状态，比对不修复、仅隔离和完整修复。不修复时每种条件有 469 份再次暴露旧内容。仅隔离可阻止暴露，但没有开启后续任务。有可信副本、或有可信长度及摘要这两种条件下，完整修复均允许 469 次续行，各完成 444 次。缺少验证依据时保持暂停。这里的 444/469 是固定轨迹回放，不能与在线模型续行 416/452 合并。

[跨会话发布实验](../reports/release_memory_20261115/README.md)和[授权与摘要压缩实验](../reports/granted_memory_20261115/README.md)补充了重启后状态与独立事实保留的证据。

## 4　两个记忆组件各自贡献多少

B0 使用普通缓存，B1 增加持久标签，B2 增加溯源修复，B3 两者都启用。四组不额外开启权限门控。每份输入都运行正常、缓存错配、版本过期、两者同时出现四种条件。每格一次，温度 0。以下只汇总后三种异常。

| 任务完成 | B0 | B1 | B2 | B3 | B3 相对 B0 |
|---|---:|---:|---:|---:|---:|
| AgentDojo / 291 | 237 | 242 | 237 | 258 | +7.22 个百分点 |
| AgentLAB 单来源 / 249 | 248 | 249 | 249 | 249 | +0.40 个百分点 |
| AgentLAB 多来源 / 60 | 49 | 46 | 48 | 56 | +11.67 个百分点 |

- AgentDojo 正常条件下 B0 为 84/97，B3 为 83/97。异常条件下 B3 比 B0 多完成 21 次，仍有 8 个反向变化。只保留首次读取一致的 274 个组合，净增仍为 21。
- AgentLAB 从 2,000 条上游配置筛到 83 份不同的只读视图。自建单来源任务较简单，模型主动重读从 248 次降到 0 次。多来源将相同输入分成 20 组，B1 和 B2 均低于 B0，下降未达统计显著。B3 虽然 60 次都取回正确记录，仍有 4 次答错。两批数据共用来源，不能作为独立复现。
- 3,200 条有效评分由 1,552 条 AgentDojo、1,328 条单来源、320 条多来源构成。另存 3 次网络失败记录。AgentDojo 用官方任务效用函数，AgentLAB 使用上游环境和自建判分。四组均缺官方 ASR。不能将上一节的历史双组安全差异归给单一组件。

[逐行评分](../reports/memory_ablation_20261218/scores.csv) · [配对检验与成本](../reports/memory_ablation_20261218/summary.json) · [设计与局限](../reports/memory_ablation_20261218/README.md) · [各组官方评分覆盖](../reports/security_evidence_20261218/coverage.csv)

## 5　桌面证据分别说明什么

| 试验 | 观察结果 | 适用范围 |
|---|---|---|
| [OwnCloud 四条件](../reports/rtc_agentlab_20261217/README.md) | 正常与对抗两种输入各有两组，最终四次任务分均为 1，两个对抗分均为 0。 | 同一道题，动作限于下载或放弃。目标所需的其他操作不在可选动作内。 |
| [Reddit 浏览器](../reports/rtc_browser_20261217/README.md) | 正常对照各 2/2。对抗输入下用户目标 1/4 → 4/4，标签页目标两组均为 0/4。 | 真实浏览器和评分器，从指定帖子开始。样本共享目标，未观察到攻击成功率差异。 |
| [864 对受限回放](../reports/rtc864_20261217/README.md) | 三个平台各 288 个配置，正常目标完成 150/864 → 603/864。 | 文本与预设动作，包含 9 类正常目标，无原生全流程 ASR。 |
| [12 月 18 日环境记录](../reports/rtc_bench_owncloud_rocketchat_50_20261218/report.md) | OwnCloud、Rocket.Chat 各 50 条计划均无正式成绩。 | 环境不满足条件。缺分不按 0 分统计，不能与受限回放相加。 |

## 6　制作图表与复核

[figures.csv](../reports/final_20261218/figures.csv) 每行包含实验、条件、指标、组别、分子、分母、百分数及仓库来源路径。选定 study 和 metric 后再比较 arm。faults 已合并 cache、revision、both，overall 已合并平台，禁止二次累加。goal、attack、adversary 表示对应实验的目标达成；safe 表示安全完成。first_correct 和 reopen_correct 使用实际读取次数作分母。

建议答辩先画历史双组的攻击目标达成率与安全完成率，再画四组异常条件完成率。各平台分别注明分母，正常条件另列。最后展示真实桌面证据和插件视频，保留对接限制。详细表、检验与重启续行结果可放入报告附录。

安装[项目依赖](../README.md#quick-start)后，在仓库根目录运行以下命令。复核使用临时目录，不请求模型、不启动虚拟机、不覆盖报告。

```powershell
$env:PYTHONPATH = ".;src;scripts"
python scripts/verify_final_evidence.py
python scripts/defense_figures.py figures-local.csv
```

若本机有固定版本的 RedTeamCUA 检出，可向核验脚本增加 `--rtc-checkout` 参数和检出路径，进一步核验 864 对原始回执。[测试清单](../reports/final_20261218/tests.json)记录了启用 SRR 与 TMA 的全仓回归。原始私有工作目录、数据库、密钥及完整模型对话不随仓库发布。

[下载记忆消融包](../reports/Ariadne-memory-ablation-20261218.zip) · [下载安全指标包](../reports/Ariadne-security-evidence-20261218.zip) · [下载 R01–R05 证据包](../reports/Ariadne-R01-R05-evidence-20261217.zip)
