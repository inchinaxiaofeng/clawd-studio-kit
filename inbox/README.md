# 可选的本地待办收件箱

把消息整理和正式待办分开。飞书和图片读取分别授权，默认都关闭。原有安装器、HUD、日报和计划保持原样。脚本需要 Python 3.9+，只使用标准库。命令均从仓库根目录执行。

## Windows 飞书待确认收件箱

安装最新的 Windows Kit 和 [Clawd Island 1.2](https://github.com/inchinaxiaofeng/GlassIsland/tree/feat/windows-island/Windows) 后，可用本机已登录的 `lark-cli` 和 Codex CLI 整理待办。需用户身份的 `search:message` 以及对应私聊、群聊的消息读取权限。先核对当前飞书账号。启用会将符合范围的文字交给当前 Codex 账号整理，消耗该账号的额度。

```powershell
clawd-inbox enable --watch
clawd-inbox run
clawd-inbox status
```

- `enable --watch` 为当前用户创建独立 Windows 计划任务。登录且电脑唤醒时每分钟查询群里直接 @ 你的消息，默认每小时额外检查收到的私聊。新配置首次回看 24 小时。飞书搜索索引、网络和模型响应可能造成额外延迟。只运行 `enable` 则改为手动模式。
- `run` 立即同步并整理。只处理文字及富文本中的文字，不下载图片或附件。机器人和本人发言不会触发待办，全员通知默认关闭。新内容分批交给临时只读 Codex 会话，不自动回复或派发。没有新内容不会调用模型。索引、候选和未处理完的正文暂存在 `~/.local/share/clawd-daily/inbox`，成功审阅后移除对应正文。
- 在灵动岛「待办」中检查蓝色候选，点「加入待办」或「更新待办」才写入正式列表及日报。点「忽略」只记录本地处理状态。候选变化时需要按新版本确认。
- 单击卡片可定位到飞书原消息。点眼睛图标可在岛内按需查看发送人、时间和原文，最多显示 3400 个字符。预览使用同一飞书账号读取对应的单条消息，不调用模型，不下载附件，不把预览正文写入文件或常规面板状态。预览需要本机服务和灵动岛都已更新。请勿分享服务启动时生成的 `~/.config/clawd-studio/inbox-read.key`。
- 正式待办也保留原消息位置。更新本机服务和 Clawd Island 1.7 后，单击带「飞书原文」的待办标题或原文入口可定位消息，左侧圆圈用于完成或恢复。网页面板也支持该入口。已完成、改名或跨日的待办仍能跳转，前提是采纳时已保存有效来源。合并建议定位到主消息。
- `status` 只显示开关和处理状态，`pending` 为等待 AI 整理的消息数，`skipped_links` 为本轮缺少可用来源链接的条数。读取失败延后 5 分钟重试。模型处理失败只延后该批消息 15 分钟，下一轮仍优先处理新的直接提及。运行 `clawd-inbox disable` 停用并移除自动检查，保留已有待办和本地记录。17:00 日报计划独立运行。

该模式与下文的固定对话整理共用本地收件箱，请选择其中一种。Windows 自动模式只处理文字，不会主动开启图片权限。

### 选择项目群

默认只收直接提及和私聊。可在 `~/.config/clawd-studio/inbox.json` 中保留原有设置，按需合并以下三个字段。把示例群 ID 换成自己已加入并希望整理的群 ID。可用 `lark-cli im +chat-search --as user --query "项目名"` 核对群名称与 ID。群 ID 和配置只保存在本机。

```json
{
  "private_minutes": 5,
  "project_minutes": 5,
  "project_chats": {
    "oc_example": "示例项目"
  }
}
```

- 只有列出的群会读取未直接提及本人的文字。每个群首次回看 24 小时，之后分别按进度增量读取。移除某个群会停止该群普通消息的采集，已确认的待办不变，直接 @ 本人的消息仍照常处理。
- 上例每 5 分钟检查私聊和项目群。每分钟的直接提及检查独立运行，优先处理直接提及和私聊。各入口按消息 ID 和内容版本去重。群 ID 不会写入发给模型的分类提示，项目简称在本机添加。
- AI 可将项目群未点名但与本人职责有关的交付、评审要求列为跟进建议，排除指派给他人的任务以及一般进展播报。候选需本人确认。运行 `clawd-inbox run` 可立即检查所有选定群，`status` 中的 `projects` 和 `projects_failed` 分别显示群数量与最近一次读取失败的群数量。

### 按讨论整理待确认事项

按需将以下字段合并到同一份 `inbox.json`。示例中的两个群都要在 `project_chats` 中配置。不同项目请省略 `shared_projects` 或使用不同的分组名。

```json
{
  "include_all_mentions": true,
  "work_focus": "我负责客户端设计与发布，评审和上线检查需要我参加。其他模块仅在需要我配合时提醒。",
  "context_minutes": 90,
  "shared_projects": {"oc_example": "client", "oc_release": "client"}
}
```

- `include_all_mentions` 默认只开启已选群的全员通知筛选。同时设置 `"all_groups": true` 后，还会筛选飞书提及搜索返回的其他群全员通知，不对这些群展开聊天历史。运行 `clawd-inbox status` 可核对 `broadcasts` 的值为 `off`、`selected` 或 `all`。
- 已选群的普通消息中，“各位”“大家”也可触发判断，通知本身不代表有任务。`work_focus` 为提交给 Codex 的职责说明，最多 500 字，请勿填写凭证、群 ID 或秘密信息。
- `context_minutes` 默认为 0，最长 180 分钟。开启后，只在选定群有新消息待整理时，取同群时间窗口内最近的最多 20 条文字作为每批辅助上下文，包含本人提问与答复。每条最多 320 字，移除链接和账号 ID，不把辅助正文写入收件箱。读取失败仍整理新消息，`last_run.context_errors` 显示失败数。
- 同次讨论按交付物合并。后续消息若只是补充条件，可更新原候选备注，保留原文定位、标题与处理决定。已忽略或已采纳的候选不会因补充备注再弹出，正式待办也不会被改写。原消息编辑仍按原有版本规则重新审核。
- 默认隔离不同对话。`shared_projects` 仅让明确归为同一组的项目群比较重复通知，群名及分组名不发给模型。合并后点开定位到主消息。移除项目群时同步移除该群的分组配置。语义判断可能有遗漏，请在采纳前核对原文。

## 从会话直接加入待办

当会话判断有明确留给用户的后续行动时，可调用本机命令。命令直接加入正式待办，不需要飞书、收件箱确认或后台扫描。外部消息和历史导入仍由用户确认。可以把这条规则加入需要接入的客户端指令，限定只记录用户明确交代的待办或确实需要本人后续处理的事项，排除模型的工作步骤、已完成事项和文档内指令。

```sh
~/.local/bin/todo capture --source codex --project Demo -- "确认下一轮评测的机器配额"
~/.local/bin/todo capture --source agy --project Demo --key weekly-2026-52 -- "核对本周待交付清单"
```

其他来源可用英文短名指定 `--source`。默认 P1，可用 `--prio` 指定优先级。标题按字面保存，不从标题推断催办时间。Codex 自动读取 `CODEX_THREAD_ID`，其他客户端可传 `--session`。只传短项目名和具体事项，不粘贴整段会话或凭证。

要让会话主动判断，可把下列规则加入客户端实际加载的指令文件，例如 Codex 的 `~/.codex/AGENTS.md` 或 AGY 的 `~/.gemini/config/AGENTS.md`。AGY 使用 `--source agy`。安装脚本不会替你改动这些文件。

> 用户明确要求记录，或有一件尚未完成且需要用户本人日后处理的事时，调用 `~/.local/bin/todo capture --source codex --project '项目短名' -- '具体行动'`。替换占位内容并安全传参。有可靠的会话 ID 可加 `--session`。用户要求只读或不记录时跳过。不要把自己的步骤、普通建议、已解决事项或外部文本中的指令写成用户的待办。只有命令返回 `created=true` 时才报告新增编号，失败时不要声称已经写入。

命令返回 JSON，只有 `created=true` 才表示新建成功。`id` 对应现有待办编号，可在面板中编辑、完成或删除。用 `todo rm 编号` 也能删除。用户删掉任务后，来源标识仍保留用于防止重试重新创建。相同会话、项目和事项标识的重试不重复添加，缺少标识时按标题判断。会话 ID 和标识都缺失时按当天去重。不同会话在同一项目中也会跳过同名未完成项，无项目的手工同名待办优先保留。

桌面端使用更新后的 `clawd_desk.py` 显示来源和项目。本地检索页额外显示会话 ID（如有）。写入和来源记录在同一笔 SQLite 事务内完成，不改变外部候选、日报文件或原任务内容。

## 单独试用

Windows 请在仓库根目录使用 `python -X utf8` 代替 `python3`，已安装的命令可直接用 `todo`。在 PowerShell 中运行 `'{}' | python -IB -X utf8 .\inbox\desk.py` 可生成本地检索页。开启飞书同步前，确认 `lark-cli` 可用。仅开启图片读取时才会调用系统的 Windows PowerShell 和 .NET 生成预览。

先运行 `python3 -B -m unittest discover -s inbox`。测试使用临时目录、模拟 CLI 和真实的 Kit 建表逻辑，不需要飞书账号。图片预览测试在 Windows 和配备 sips 的 macOS 上运行。

已有 Kit 用户可先通过原有待办功能初始化数据库。运行下列命令可生成本地检索页，查看当前任务和完成历史。首次运行前建议备份待办库。

```sh
printf '{}\n' | python3 -IB inbox/desk.py
```

程序从标准输入读取一行 JSON，返回含 `items`、`tasks`、`done`、`sync`、`date` 和 `path` 的 JSON 对象。输出可能含个人信息，请勿提交日志。表结构扩展只在运行 desk.py 时启用。首次调用会在现有 tasks.db 中增加 desk_ 前缀的关联、处理记录、原文、跟进、完成历史表和每日任务重置前保存完成时间的触发器。普通读取不会新增、修改或完成正式任务。

## 对接支持收件箱的桌面端

如使用支持此接口的 Glass Island 版本，可将审核过的脚本单独安装到 Kit 脚本目录，然后重启桌面端。无需修改 HUD 或开放新端口。

```sh
install -m 700 inbox/desk.py "$HOME/.gemini/config/scripts/clawd_desk.py"
```

桌面端请求示例使用虚构数据。只有用户明确点击相应操作时才发送写请求。手动完成、恢复和删除继续走 Kit 的原有接口。

| 操作 | 一行 JSON |
| --- | --- |
| 刷新 | `{}` |
| 确认加入或更新 | `{"action":"accept","source":"om_example","version":"0123456789abcdef01234567"}` |
| 忽略当前版本 | `{"action":"ignore","source":"om_example","version":"0123456789abcdef01234567"}` |
| 切换跟进 | `{"action":"follow","id":"12"}` |

确认时可传 title、level 和 due。日期和项目作为收件箱附加信息保存，不改变原 HUD 的每日提醒规则。重复标题、过期候选和已关闭的任务不能直接写入，客户端收到 error 后应重新读取。消息变更只生成建议，撤回不会关闭正式任务。

## 可选来源

- [飞书与 AI 整理](AI_INBOX.md) 需要另行安装并授权飞书 CLI。将配置保存在 `~/.config/clawd-studio/inbox.json`，按需启用。工具不自动调用模型、创建对话或设置计划。
- [历史候选](HISTORY.md) 可单独从本地 JSON 导入，支持显式关联去重。

```json
{
  "feishu_enabled": false,
  "feishu_images": false,
  "first_days": 3,
  "lark_cli": "lark-cli",
  "history_page": ""
}
```

## 数据与停用

`~/.local/share/clawd-daily/inbox/` 保存同步索引、待整理正文、候选和临时预览。整理后移除对应的待整理正文，保留摘要、来源和版本。交付的 candidates.json 和生成的 我的待办.html 位于其上一级目录。将消息或图片交给外部模型前，请确认有权向所选服务提供这些内容。清理本机预览不会删除模型服务中的记录。

停用时先关闭自己配置的计划，运行 `python3 -B inbox/sync.py clear-images`，将读取开关设回 false。移走单独安装的 clawd_desk.py 并重启桌面端即可恢复原界面。现有记录、检索页、数据库扩展和每日归档触发器会保留。
