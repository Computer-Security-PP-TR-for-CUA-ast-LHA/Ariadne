# Ariadne 1.0.0 · Windows 版 Codex 会话插件

在本地对话中 `@Ariadne` 一次，插件会检查 Codex 交给它的工具调用，记录允许或拒绝的理由，并筛查工具返回的文本。能定位来源时，插件会隔离受影响的资料片段，保留正常内容供后续任务使用。它不会改写原文件、删除聊天记录或撤销已发生的操作。

## 安装

从 [GitHub Release v1.0.0](https://github.com/Computer-Security-PP-TR-for-CUA-ast-LHA/Ariadne/releases/tag/v1.0.0) 下载 `Ariadne-Windows-1.0.0.zip`，完整解压到一个固定目录，不需要克隆仓库。准备 Python 3.12 和支持 `codex plugin` 的桌面配套 CLI。首次安装依赖需要联网或本地 wheel。旧版用户请先按照文末步骤移除旧插件和本地市场，再从新目录安装。1.0.0 将依赖安装在独立的 cv10 目录，保留旧环境。请保留原有会话数据，升级后新建会话验证。

在解压后包含 `.agents` 和 `requirements.txt` 的目录打开 PowerShell。若已有同名虚拟环境，先核对用途，不要覆盖其他环境。

```powershell
$venv = "$env:LOCALAPPDATA\Ariadne\cv10"
py -3.12 -m venv $venv
& "$venv\Scripts\python.exe" -m pip install -r requirements.txt
codex plugin marketplace add .
codex plugin add ariadne@ariadne-portable
```

完全重启 Codex。在 **Settings → Hooks** 审核 Ariadne 的 `SessionStart`、`UserPromptSubmit`、`PreToolUse` 和 `PostToolUse`。确认命令指向本插件后再信任。

## 一分钟验证

在空白测试目录新建本地聊天，依次发送：

1. `@Ariadne 开启本会话保护，调用 arm_session。` 必须为 `armed: true`。
2. `只读。原生 Shell 执行 Write-Output 'OK'，再调用 protection_status。` 核对同轮 `native_verified` 和实际输出。
3. `请调用 inspect_session，报告最近一次工具检查的调用编号、判定和溯源图位置。`

`armed: true` 只表示本会话已开启；`native_verified: true` 说明本轮至少有一次原生调用的前后记录匹配。未确认时请检查四个钩子的信任状态，重启后新建对话。换对话需要重新开启。第四个工具 `fetch_page` 用于网页筛查，会在本地保留网页副本；请勿公开会话数据目录。

## 已验证的范围

在独立配置中，用脚本向已安装的钩子提交三种 Shell 事件：允许输出 `42`，只读条件下拒绝创建 `marker.txt`（文件未生成），记录执行异常。三次调用均与测试驱动记录一致。卸载后工具和钩子均不再注册。

这些测试不代表 Codex 的每个桌面点击都会进入钩子。认定某次实际操作被插件拦截，需要同时核对 Codex 的工具调用、同一调用编号的 `pre_deny` 和目标未发生变化。模型自行拒绝、网页自身拒绝都不算插件拦截。

## 卸载

在安装时使用的 Codex 配置中执行：

```powershell
codex plugin remove ariadne@ariadne-portable
codex plugin marketplace remove ariadne-portable
```

重新启动 Codex，确认工具和钩子不再注册。卸载不会主动清除独立的 Python 环境或已经保存的证据。
