# Clawd Studio Kit (macOS & Linux)

一套专为 **多开 AI 编程会话（Antigravity + Codex）** 打造的轻量本地效率套件，零外部 Python 依赖、纯本地 SQLite 存储、无云端隐私泄露。

## 日报中心

启动 `agy-hud` 后，打开 [本机日报中心](http://127.0.0.1:23338/reports/)，或在 Web 面板的待办页点「日报中心」。服务和 HUD 共用回环端口。使用自定义端口时，地址随之改变。

- 按日期翻阅，按 `/` 搜索所有日报。概览可按项目筛选产出，点击小时柱查看该时段开始的会话。会话时间取自已生成的报告，项目名可能经过截断。
- 「原版日报」保留完整 HTML 排版和检索内容，在沙盒内显示，禁用脚本和外部资源。「工作记录」展示当日 Markdown，也可下载。只有 Markdown 的日期仍可查阅。
- 右上角「今日日报」只操作今天。确认后，Codex 会处理会话片段和待办并更新日报，AGY 可读取已有 HTML、联网检索和润色。浏览不会触发生成或另启定时任务。

## 核心功能

1. **多 AI 会话实时监控（Antigravity + Codex）**
   - 通过全局 Hook 自动感知所有并发会话的 `运行中 / 后台中 / 回复完成 / 出错` 状态（带 5 秒写盘节流，不伤 SSD）。
   - 刚跑完的会话自动标 **`✦ 未读`**，点击卡片可切回对应项目窗口并消掉未读。
   - Clawd Float 运行时，正常完成只在灵动岛提示。未运行或无法确认运行状态时，单轮用时至少 **20 秒** 的完成任务会发系统通知。任务出错始终发系统通知，不限时长。Linux 沿用原有桌面通知规则。
   - 过滤 Codex 自动生成的下一条消息建议、`.codex/memories` 中的自动记忆整合任务，以及有父会话标记或专用工作目录的 Antigravity 子代理。它们不计入面板未读、完成通知和后续日报。普通会话不会因同名或与子代理共用目录被隐藏。
   - 仅收到 Codex 的正常结束事件，且没有项目、任务或历史回合时，面板会忽略这条空记录。已有会话仍会正常更新状态。
2. **Clawd Studio 暖白悬浮面板 (`agy-hud`)**
   - 双 Tab 一体：`会话`（并发监控） + `待办`（每日任务、P0/P1/P2、截止时间、每日固定任务 `🔁`、未完成次日自动顺延）。
   - **每天 10:40** 还没写今日计划自动提醒；临期/超时卡片高亮催办；内置 **25 分钟番茄钟**。
3. **零额外空间占用的 AI 自动日报（每天 20:00）**
   - 本地 SQLite 仅保存会话索引指针（不复制聊天原文）。
   - 每天 **20:00**（macOS `launchd` / Linux `systemd`）自动用 `codex exec --ephemeral` 按当天时间戳提取 Antigravity + Codex 会话，生成结构化 Markdown + 可视化 HTML 复盘（含产出指标、`If-Then` 踩坑方法论、跨工作互联图谱、反直觉洞察、顿悟追问与认知增量）；若当天已提前手动生成，20:00 自动跳过不重复跑。
   - 面板一键 **`🎨 AGY 润色+检索`**：调用 Antigravity (`Neon Medium`) 润色语言、重设计页面，并联网检索 2～4 篇相关论文/GitHub 开源项目做成「外部参考与前沿 Radar」。
4. **可搭配桌面宠物 Clawd on Desk**
   - Mac 版官方安装包：前往 [Clawd on Desk Releases](https://github.com/rullerzhou-afk/clawd-on-desk/releases/latest) 下载 `arm64.dmg`（M 系列）或 `x64.dmg`（Intel），安装后在 Settings 中启用 Antigravity / Codex 即可与面板联动。

---

## 快速安装（Mac / Linux 通用）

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
agy-stop --all       # 停用窗口 + 20:00 定时任务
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

```bash
./uninstall.sh
```
卸载仅移除脚本与定时任务，**不会删除**你的待办数据库（`~/.local/share/clawd-daily/tasks.db`）和已生成的日报文件。

## 可选扩展

[本地待办收件箱](inbox/README.md) 支持会话直接加入待办、审阅外部候选、跟进事项和按完成时间回顾。会话使用 `todo capture` 即可写入正式列表，无需飞书或原生扩展。安装器不自动修改客户端指令。
