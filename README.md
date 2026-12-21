# Clawd Studio Kit (macOS & Linux)

一套专为 **多开 AI 编程会话（Antigravity + Codex）** 打造的轻量本地效率套件，零外部 Python 依赖、纯本地 SQLite 存储、无云端隐私泄露。

## 核心功能

1. **多 AI 会话实时监控（Antigravity + Codex）**
   - 通过全局 Hook 自动感知所有并发会话的 `运行中 / 后台中 / 回复完成 / 出错` 状态（带 5 秒写盘节流，不伤 SSD）。
   - 刚跑完的会话自动标 **`✦ 未读`**，点击卡片可切回对应项目窗口并消掉未读。
   - 单轮运行超过 **20 秒** 结束或出错时，自动弹出系统桌面通知（macOS 原生通知 / Linux `notify-send`）。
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

如果已安装套件，可用 [Clawd Float](FloatingPanel/) 将本机网页面板置顶。它使用 Swift、AppKit 的 `NSPanel` 和 `WKWebView`，与网页版共用本机服务和数据。需要 macOS 桌面环境、Xcode Command Line Tools（含 Swift 编译器）以及 Python 3。

在仓库根目录运行以下命令。若 `http://127.0.0.1:23338/` 已可访问，可跳过 `agy-start`。

```bash
agy-start
./FloatingPanel/build.sh
open "./Clawd Float.app"
```

之后可直接双击仓库根目录中的 `Clawd Float.app`。构建脚本只生成本地签名的应用，不改动 Hook、登录项或日报定时任务。

- 拖动左上角标题调整位置。右上角箭头可折叠和展开，点击标签可切换会话与待办。
- 菜单栏的双矩形图标提供显示、隐藏、移回主屏、打开网页版和退出操作。退出悬浮窗后，本机服务仍会运行。
- 悬浮窗的「打开日报」只打开当天已有的 HTML 文件。网页版保留原有的生成和润色入口。
- 若提示服务未连接，请检查本机面板是否已启动。悬浮窗会自动重试。

开发时可运行 `./FloatingPanel/build.sh --test`。测试直接从仓库的 `scripts/agy-hud-web` 提取页面并模拟接口，检查标签切换、折叠、展开和待办操作，无需连接真实服务。若修改网页结构，请同步检查 `FloatingPanel/panel.js` 中的选择器。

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
