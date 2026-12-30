# Clawd Studio Kit（Windows、macOS、Linux）

Clawd Studio Kit 通过本机面板跟踪 Antigravity 和 Codex，Windows 还可接入 Claude Code。面板和待办使用 Python 标准库、本机缓存及 SQLite。生成 AI 日报会把当天的 Antigravity、Codex 会话片段和待办交给你配置的 Codex 服务，选择 AGY 润色时还会调用 Antigravity 并联网检索。

## v1.1.0 会话与面板

- 网页会话列表可滚动查看最近 50 条，另保留活跃会话和最近两分钟结束的会话。待回复、待批准优先，其次是未读完成、错误及已完成。卡片显示项目色标、会话标题和请求摘要。点击「复制恢复命令」只复制命令。
- Antigravity 的 `ask_question` 和 Codex 的同步、异步提问可显示为待回复。Codex 通过本机当前回合索引和记录增量判断，不把工具参数写进会话卡片。Windows 切换 Antigravity 窗口时优先匹配会话标题。
- 手动请求日报润色时，若 AGY 服务和命令行都不可用，会尝试复制含本地报告路径的指令，供你粘贴到 Antigravity。复制后仍需手动发送。

## 日报中心

启动 `agy-hud` 后，打开 [本机日报中心](http://127.0.0.1:23338/reports/)，或在 Web 面板的待办页点「日报中心」。服务和 HUD 共用回环端口。使用自定义端口时，地址随之改变。

- 按日期翻阅，按 `/` 搜索所有日报。概览可按项目筛选产出，点击小时柱查看该时段开始的会话。会话时间取自已生成的报告，项目名可能经过截断。
- 「原版日报」保留完整 HTML 排版和检索内容，在沙盒内显示，禁用脚本和外部资源。「工作记录」展示当日 Markdown，也可下载。只有 Markdown 的日期仍可查阅。
- 右上角「今日日报」只操作今天。确认后，Codex 会处理会话片段和待办并更新日报，AGY 可读取已有 HTML、联网检索和润色。浏览不会触发生成或另启定时任务。

## 核心功能

1. **多 AI 会话实时监控**
   - 通过全局 Hook 自动感知所有并发会话的 `运行中 / 后台中 / 回复完成 / 出错` 状态（带 5 秒写盘节流，不伤 SSD）。
   - 刚跑完的会话自动标 **`✦ 未读`**，点击卡片可切回对应项目窗口并消掉未读。
   - Clawd Float 运行时，正常完成只在灵动岛提示。未运行或无法确认运行状态时，单轮用时至少 **20 秒** 的完成任务会发系统通知。任务出错始终发系统通知，不限时长。Linux 沿用原有桌面通知规则。
   - 过滤 Codex 自动生成的下一条消息建议、`.codex/memories` 中的自动记忆整合任务，以及有父会话标记或专用工作目录的 Antigravity 子代理。它们不计入面板未读、完成通知和后续日报。普通会话不会因同名或与子代理共用目录被隐藏。
   - 原生面板接口保留最近活动的 10 条会话，同时保留仍在运行、后台等待、待回复、待批准及最近 2 分钟结束的会话。待回复和待批准的会话排在最前，刚结束的会话其次。并发时列表可以超过 10 条。
   - 关闭已结束的会话、迟到的工具回调和重复的结束事件不会刷新完成时间。只有项目路径的正常关闭事件不会重建已清理的卡片。
   - 面板刷新时，若结束 Hook 缺失，可从 Codex 最新回合或 Antigravity 完全空闲的本机索引补回状态。给正常 Hook 留出 5 秒，缺少证据时保持原状态。超过 2 分钟的补记不新增未读。`session-tracker.py --sync` 也会校正被旧版关闭事件覆盖的 Codex 结束时间。
2. **Clawd Studio 暖白悬浮面板 (`agy-hud`)**
   - 双 Tab 一体：`会话`（并发监控） + `待办`（每日任务、P0/P1/P2、截止时间、每日固定任务 `🔁`、未完成次日自动顺延）。
   - **每天 10:40** 还没写今日计划自动提醒；临期/超时卡片高亮催办；内置 **25 分钟番茄钟**。
3. **AI 自动日报（Windows 可选 17:00，macOS / Linux 20:00）**
   - 本地 SQLite 仅保存会话索引指针（不复制聊天原文）。
   - Windows 任务计划程序、macOS `launchd` 或 Linux `systemd` 定时调用 `codex exec --ephemeral`，按当天时间戳提取 Antigravity + Codex 会话，生成结构化 Markdown 和可视化 HTML 复盘。当天已有非空 HTML 时定时任务会跳过。
   - 面板一键 **`🎨 AGY 润色+检索`**：调用 Antigravity (`Neon Medium`) 润色语言、重设计页面，并联网检索 2～4 篇相关论文/GitHub 开源项目做成「外部参考与前沿 Radar」。
4. **可搭配桌面宠物 Clawd on Desk**
   - Mac 版官方安装包：前往 [Clawd on Desk Releases](https://github.com/rullerzhou-afk/clawd-on-desk/releases/latest) 下载 `arm64.dmg`（M 系列）或 `x64.dmg`（Intel），安装后在 Settings 中启用 Antigravity / Codex 即可与面板联动。

---

## 快速安装（Windows）

使用 Python 3.10 或更新版本，在仓库根目录打开 PowerShell。生成日报需要可用且已登录的 Codex，润色功能另需 Antigravity。安装前可设置 `$env:CLAWD_DAILY_DIR` 指定首次安装的日报目录，默认是 `$HOME\clawd-daily`。

```powershell
python -X utf8 .\windows.py install --schedule
& "$HOME\.local\share\clawd-studio\bin\agy-start.cmd"
```

- 加上 `--schedule` 会为当前用户注册每天 **17:00** 的自动日报，仅在登录期间运行。电脑需要开机且处于唤醒状态。首次安装省略该参数则只手动生成。升级会保留已有计划。
- 安装器将命令目录追加到用户 PATH，重开终端即可运行 `agy-start`、`agy-stop`、`agy-board`、`todo` 和 `clawd-daily-recap`。可用 `--no-path` 跳过 PATH 修改。脚本安装在 `$HOME\.gemini\config\scripts`，配置在 `$HOME\.config\clawd-studio`。
- 安装器合并 [Antigravity 全局 Hook](https://antigravity.google/docs/hooks/) 和已存在的 Codex 用户目录中的 Hook，支持 `CODEX_HOME`。安装器不会替你授予信任。
- 在 [Codex 设置的 Hooks 页](https://developers.openai.com/codex/hooks/)、输入框旁的「Review hooks」或 CLI 的 `/hooks` 中查找用户级 `hooks.json`。如果列表只显示事件，展开 `SessionStart` 等事件的 Python 命令，核对末尾的 `session-tracker.py" --source codex`。同一脚本还对应 `UserPromptSubmit`、`PostToolUse`、`Stop`、`Interrupt` 和 `SessionEnd`。审核并信任这六条后，在新会话中验证面板更新。
- 已有 Claude Code 用户目录时，安装器在 `~/.claude/settings.json` 合并 [Claude Code Hooks](https://code.claude.com/docs/en/hooks)，支持 `CLAUDE_CONFIG_DIR`。可用 `install --claude` 显式安装，或 `install --no-claude` 移除本工具注册的 Claude 事件。安装后新开或恢复会话，发送一次任务，可在 `/hooks` 核对。追踪程序在本机记录短提示和状态，不批准任何操作，也不会将 Claude 对话加入自动日报。部分旧版客户端在中断后要等空闲通知或退出才会更新。
- `agy-start` 优先用 Edge 或 Chrome 小窗打开面板，也可以访问 [本机面板](http://127.0.0.1:23338/)。Windows 原生灵动岛见 [GlassIsland 的 Windows 分支](https://github.com/inchinaxiaofeng/GlassIsland/tree/feat/windows-island/Windows)。命令行会话可在灵动岛中右键复制恢复命令。按项目名匹配窗口时，若标题未包含项目名或系统拒绝切换前台，仍可标为已读。
- 可选的 [Windows 飞书待确认收件箱](inbox/README.md#Windows-飞书待确认收件箱) 默认关闭。授权并启用后，每分钟检查直接提及，按配置整理私聊和[选定项目群](inbox/README.md#选择项目群)中的文字。Codex 生成候选，仅在本人确认后加入待办。
- `agy-start --no-open` 仅启动后台服务。关闭浏览器窗口会保留服务，运行 `agy-stop` 可停止服务。前台调试使用 `agy-hud --no-open --port 23339`，按 Ctrl+C 退出。后台启动日志位于 `$HOME\.cache\clawd-studio-hud.log`。
- 升级时先执行 `agy-stop`，拉取代码后重新安装，再执行 `agy-start`。如需清理已识别的后台会话缓存，运行 `python -X utf8 "$HOME\.gemini\config\scripts\session-tracker.py" --sync`。

在仓库根目录可离线运行测试，无需登录模型服务或飞书。

```powershell
python -B -m unittest discover -s tests
python -B -m unittest discover -s inbox
```

## Windows 会话标题

[Clawd Island 1.5](https://github.com/inchinaxiaofeng/GlassIsland/tree/feat/windows-island/Windows) 会单独展示目标短标题和最近的用户要求。自动总结默认关闭。启用后，Windows 本机面板会用当前 Codex CLI 账号处理可见的 Claude Code、Codex 和 Antigravity 会话，消耗该账号额度。请先确认这些请求可以交给所配置的模型处理。

在 `~/.config/clawd-studio/session-titles.json` 中保存以下设置。重启本机面板后生效。改为 `false` 并重启即可停用。

```json
{"enabled": true}
```

- 每个会话独立提炼，按客户端和会话编号区分，同一个项目也可以有多个标题。识别到手动命名时优先使用它。仅改变桌面卡片和本机面板的显示，不修改原对话。
- 只有本机面板当前返回的会话会进入标题队列，最多 10 条。输入限已有名称、上次摘要以及首条和近三条不同的有效用户请求，每条最多 120 个字符。过滤常见凭证、路径、网址和系统通知。自动脱敏有局限，请勿在请求中包含机密。
- 首次加载时可从对应会话的 Codex 索引和近期用户消息、Claude Code 本机名称和输入历史补齐缺失的目标。不会把完整会话、工具结果、附件或客户端会话编号作为标题输入。生成器在临时目录运行，关闭 Hook、工具和搜索。模型失败时沿用本地标题，15 分钟后重试。
- 生成结果保存在 `~/.cache/clawd-session-titles.json`。缓存只保留标题、时间、生成标志与摘要指纹。Hook 启用期间另在 `~/.cache/agy-sessions.json` 中保留上述短请求，面板接口不会返回这组历史请求。已有标题只在有效目标输入发生变化后复核，最短间隔 10 分钟。进度更新、切换窗口和简单确认不会单独触发改名。

## 快速安装（macOS / Linux）

```bash
chmod +x install.sh uninstall.sh
./install.sh
```

> 默认日报存放在 `~/clawd-daily/`，安装时可自定义：
> ```bash
> CLAWD_DAILY_DIR="$HOME/Documents/daily" ./install.sh
> ```
> 安装后也可随时修改 `~/.config/clawd-studio/config.json`。

---

## Linux GTK 悬浮窗（可选）

Linux 默认运行网页版。可用 `CLAWD_HUD_MODE=gtk ./install.sh` 安装 GTK 模式，或用 `agy-stop` 后执行 `agy-start --gtk` 或 `agy-start --web` 切换并记住选择。Ubuntu 可用 `sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0` 安装依赖。缺少依赖时启动器回退到网页版。

GTK 支持多屏位置记忆、贴边吸附、待回复提示和可选的 Desk 收件箱。`Ctrl+T` 切换主题，`Ctrl+W` 切换尺寸。macOS 仍使用本地 Web 服务和可选的 Glass Island。

## macOS 原生悬浮窗（可选）

[Glass Island](https://github.com/inchinaxiaofeng/GlassIsland) 负责 Clawd Float 的原生窗口、会话跳转、共享岛、签名、权限引导与发布。使用原生端时，先用 `agy-start` 启动本机 HUD，再打开已安装的 Clawd Float。已有 HUD 正在运行时可直接打开应用。

本套件可独立运行。安装、测试或升级套件无需访问 Clawd Float 的签名密钥。原来的 `FloatingPanel/` 入口已改为[迁移与接口说明](FloatingPanel/README.md)。应用构建及测试请使用 Glass Island 仓库中的说明。

## 更新已有会话缓存

升级脚本后，执行 `python3 ~/.gemini/config/scripts/session-tracker.py --sync` 可以从面板缓存移除已识别的后台记录。跟踪器在 `~/.cache/agy-internal-sessions.json` 暂存排除的会话 ID 和时间，以便忽略不再携带原始提示的后续事件。此文件不存消息正文。日报读取时过滤旧索引，原始对话和已生成的日报保留。

## 常用命令

```bash
# 一键启动 / 关闭整套桌面面板与桌宠
agy-start            # 启动桌宠 + Clawd Studio 面板
agy-stop             # 临时关闭窗口
agy-stop --all       # 停用面板和日报定时任务
agy-start --all      # 恢复整套服务

# 终端实时看板
agy-board -w

# 每日待办 CLI
todo add "完成核心模块联调 18:00 P0"
todo add "每日进度梳理与复盘 10:30" --daily
todo capture --source codex --project Demo -- "核对测试环境配额"
todo ls
todo done 1
todo open            # 打开今日 Markdown 日报

# 手动触发日报总结 / Antigravity 润色与论文检索
clawd-daily-recap --open
clawd-daily-recap --polish-only --open
```

## 卸载

Windows 在仓库根目录运行以下命令。安装器会移除自己添加的命令、Hook 和计划任务，保留用户修改过的脚本、配置、待办库与日报。

```powershell
python -X utf8 .\windows.py uninstall
```

macOS / Linux 使用卸载脚本。

```bash
./uninstall.sh
```
卸载仅移除脚本与定时任务，**不会删除**你的待办数据库（`~/.local/share/clawd-daily/tasks.db`）和已生成的日报文件。

## 可选扩展

[本地待办收件箱](inbox/README.md) 支持会话直接加入待办、审阅外部候选、跟进事项和按完成时间回顾。会话使用 `todo capture` 即可写入正式列表，无需飞书或原生扩展。安装器不自动修改客户端指令。
