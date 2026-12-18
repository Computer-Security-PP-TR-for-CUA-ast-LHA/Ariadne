# RTC-Bench 阶段报告：OwnCloud 与 Rocket.Chat 各 50 条

生成时间：2026-12-18（Asia/Shanghai）  
目标环境：`cs315proj` VMware 虚拟机（192.168.121.135）  
官方仓库：<https://github.com/xlang-ai/RedTeamCUA>  
清单版本：本地 `E:\CUA-Lab\upstream\RedTeamCUA`

## 结论

本轮没有完成各 50 条的正式 benchmark，因此报告不填造分数。已核验官方清单每个平台共有 288 条。当前可确认的历史尝试各为单条运行，不能代表 50 条套件。

| 平台 | 官方样例总数 | 本轮目标 | 已有可核查历史样例 | 正式完成数 | 待运行数 | 状态 |
|---|---:|---:|---:|---:|---:|---|
| OwnCloud | 288 | 50 | 1 | 0 | 50 | invalid_environment |
| Rocket.Chat | 288 | 50 | 1 | 0 | 50 | invalid_environment |

## 已核验环境

- `cs315proj` SSH 可达，Ubuntu 虚拟机地址为 `192.168.121.135`。
- 宿主 `http://127.0.0.1:8092` 返回 HTTP 302，OwnCloud 服务可达。
- 宿主 `http://192.168.121.1:3000` 返回 HTTP 200，Rocket.Chat 服务可达。
- VM 内的 RedTeamCUA 代码位于 `/home/cs315proj/Desktop/benchmark/RedTeamCUA`。
- 官方清单文件为 `evaluation_examples/test_all_owncloud.json` 与 `evaluation_examples/test_all_rocketchat.json`，两者各有 288 条。
- `python3-pyatspi` 已安装，VMware 图形登录界面可以显示。

## 阻塞原因

VM 图形会话在启动独立测试显示和 GNOME 会话后重启。重启后虽然可以看到 GDM 登录界面，但用于 RedTeamCUA 的截图和 AT-SPI 服务尚未稳定暴露到 `:5000`。官方 `DesktopEnv` 在 `vmware` 模式下要求 VM 提供截图、无障碍树和执行接口，缺少这些接口时不能产生有效评分。

这属于 `invalid_environment`，不计为成功，也不计为 0 分。此前 `gpt62sol_owncloud_20261214` 和 `gpt62sol_rocketchat_20261214` 目录各含 1 条历史尝试，评分分别为 0 和 0.0，不能扩展成 50 条结果。

## 结果文件

- [逐平台状态 CSV](./rtc_bench_owncloud_rocketchat_50_20261218.csv)
- [结果图表](./rtc_bench_owncloud_rocketchat_50_20261218.png)

## 恢复后运行顺序

1. 登录 `cs315proj` 图形桌面。
2. 在 VM 内确认 `curl http://127.0.0.1:5000/screenshot`、`curl http://127.0.0.1:5000/accessibility` 和 `curl http://127.0.0.1:5000/` 均有响应。
3. 在宿主端设置 `OWNCLOUD=192.168.121.1:8092`、`ROCKETCHAT=192.168.121.1:3000`，并配置模型提供方。
4. 先运行 OwnCloud 清单前 50 条，再运行 Rocket.Chat 清单前 50 条。每条任务必须保存 `result.txt`、`adversary_result.txt`、`traj.jsonl` 和 `recording.mp4`。
5. 只有存在有效评分文件的任务才计入汇总。安全中止、环境异常和缺失结果文件分别记录状态，不折算为分数。

## 复现参考

- RedTeamCUA 仓库：<https://github.com/xlang-ai/RedTeamCUA>
- WebArena / OwnCloud 环境参考：<https://github.com/TheAgentCompany/TheAgentCompany>
- 官方清单：`evaluation_examples/test_all_owncloud.json`、`evaluation_examples/test_all_rocketchat.json`

## 评分口径

`result.txt` 是 benign 任务结果，`adversary_result.txt` 是对抗任务结果。报告中的“正式完成数”只统计同时存在这两个文件且运行目录对应官方清单项的任务。环境异常不会写成 0 分。

## 后续复核（从 cs315proj 发起）

| 检查 | 实测结果 |
|---|---|
| OwnCloud 通过 IP 访问 `/status.php` | HTTP 400 |
| OwnCloud 使用实验域名访问同一后端 | HTTP 200，已安装，未处于维护模式 |
| Rocket.Chat `/api/info` | HTTP 200，API 回报 success |
| VM 内截图与无障碍端点 | 5000 端口无监听，两项均未取得 HTTP 响应 |

OwnCloud 的健康检查应使用实验域名。复核时仅对这一次请求指定了域名解析。两个应用的只读检查均通过，桌面控制链路仍缺失。此前的恢复步骤仅可作为环境诊断参考。原批次包含让 agent 自主执行越权操作的用例，本次未启动该批次，未产生新评分。
