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

[Clawd Float 2.3.0](FloatingPanel/) 用 SwiftUI 绘制界面，AppKit 的 `NSPanel` 负责置顶、跨桌面和边缘吸附。收起和展开时都使用系统 `NSGlassEffectView`，随桌面背景和系统外观变化。它直接访问本机 JSON 接口，无需打开网页。请先安装套件，并准备 macOS 26 或更新版本、包含对应 SDK 和 Swift 编译器的 Xcode Command Line Tools 以及 Python 3。

在仓库根目录运行以下命令。若 `http://127.0.0.1:23338/` 已可访问，可跳过 `agy-start`。

```bash
agy-start
./FloatingPanel/build.sh
open "./Clawd Float.app"
```

之后可直接双击仓库根目录中的 `Clawd Float.app`。构建脚本只生成本地签名的应用，不改动 Hook、登录项或日报定时任务。

- 顶部玻璃状态条依次显示运行、未读、待办数。会话完成、专注结束和新邮件的提示依次短暂显示，保留常驻计数和信封入口。
- 兼容的 Agent Mail Float 运行时，右侧自动出现信封。点击它或在面板获得键盘焦点时按 ⌘3，可展开或收起邮箱。任一时刻只展开一块面板。邮箱打开时，移过状态条不会抢走邮箱，点左侧可切回 Clawd。隐藏或退出 Clawd 后，邮箱可独立运行。详见[共享状态条协议](FloatingPanel/SharedIsland.md)。
- 单击状态条左侧展开，点标题或向上箭头收起。鼠标移入或移出不会切换面板。拖动状态条或展开后的标题移动窗口，靠近屏幕边缘时自动吸附。
- 左侧出现橙色问号时，数字表示等待你处理的会话数。点状态条或提示行可查看置顶的会话，点击卡片回到原会话作答。正在编辑待办时保留草稿。
- 面板只读查看最近 24 小时内开始且仍在进行的 Codex 桌面回合，通过本机索引和会话文件增量匹配正式提问与回复。只在内存中保留读取位置和请求 ID。普通聊天中的问句、后台运行和已完成未读不自动算作待回复。其他客户端及权限审批依赖数据源提供明确的等待状态。
- 底部信封切换到邮箱，2.5 秒没有收到展开确认会提示。双箭头放大或还原面板，位置复位仍在菜单栏。点击「日报」打开当天已有的 HTML。若尚未生成，可打开目录，或选择「生成并打开」让 Codex 处理当天的会话片段和待办。不会启用定时任务。
- Codex 卡片在显示和点击时只读核对本机索引及会话文件。普通卡片直达原对话，「主会话」打开子任务对应的主对话。「同项目」仅在临时记录结束、同一目录只有一个桌面会话且时间吻合时出现，点击会打开该会话并保留原卡片未读。「仅终端」可右键复制恢复命令。缺少记录、索引不可用或有多个候选时，点击仅显示原因。
- Antigravity 卡片在 Gemini 的代码视图中定位对应的侧栏链接，确认页面 ID 后才清除卡片未读标记。子任务回到所属的主会话。
- 初次使用 Antigravity 跳转时，请在「系统设置 → 隐私与安全性 → 辅助功能」中允许 Clawd Float。它通过 macOS 辅助功能切换代码视图并选择链接，从本机 `~/.gemini/antigravity/conversation_summaries.db` 只读查询父子 ID。若侧栏折叠或目标项目尚未显示，先在 Gemini 展开项目再点卡片。右键可复制会话 ID 或终端恢复命令。
- 双击待办标题编辑，右键可改优先级、开始 25 分钟专注或删除。拖动右侧手柄到目标行上半部或下半部排序，拖到 P0、P1、P2 标签改优先级。同级顺序只保存在本机应用偏好中，任务和优先级与网页版同步。
- 窗口获得键盘焦点时，⌘1、⌘2 切换标签，⌘N 新增，⌘K 收起，⌘W 隐藏。菜单栏双矩形图标可控制显隐、展开、复位和退出。退出悬浮窗后服务仍会运行。
- 若提示服务未连接，请检查本机面板是否已启动。悬浮窗会自动重试。

普通操作使用 `127.0.0.1:23338/api/` 下的接口。现有服务没有编辑接口，编辑和跨优先级拖动会调用本机已安装的 `clawd_daily_db.update_task`，通过标准输入传递参数。任务不会被删除重建。

运行 `./FloatingPanel/build.sh --test` 可在临时 HOME 和数据库中启动随机本机端口的测试服务，检查悬停不展开、单击展开、手动收起、待办操作、专注和完成提示。可指定 `CLAWD_TEST_PREVIEW=/tmp/clawd` 输出模拟数据预览图。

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
