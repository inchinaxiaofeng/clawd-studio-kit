# Clawd Float 已移交 Glass Island

原生应用由 [Glass Island](https://github.com/inchinaxiaofeng/GlassIsland) 维护。请在该仓库查看构建、测试、签名和部署说明。本目录保留旧链接的迁移说明。Clawd Studio Kit 可以单独安装、运行和测试，无需 Xcode 或代码签名证书。

## 本机接口

- HUD 默认监听 `127.0.0.1:23338`。`GET /api/state` 返回 `sessions` 和 `todos`。会话至少包含字符串 `id` 和 `status`。保留来源前缀，避免不同客户端的会话混淆。
- `sessions` 按活动时间选出最近 10 条，额外包含全部运行中、后台等待、待回复、待批准及 120 秒内结束的卡片。客户端应按 ID 比对状态，不依赖固定行数。若缺失结束 Hook，服务只在本机索引确认后补记，`lastEvent` 为 `IndexConfirmed`，`statusSince` 采用索引时间。
- 网页使用 `GET /api/state?view=web` 扩展到最近 50 条并按会话 ID 返回 `sessionMeta`，提供项目色标、标题、摘要与恢复命令。原生端继续使用 `GET /api/state`。
- 卡片可选字段 `conversationTitle` 为本机会话标题，Codex 优先用重命名后的名称。无标题的命令行实验可用实验名和编号。仅在来源已确认时标注 `isCLI: true`。服务仅按可见会话的客户端和 ID 只读查询索引，标题不参与跳转。
- `requestPreview` 为去除附件说明后的请求摘要。空串表示没有可用的独立摘要，请勿回显原始附件头。旧服务缺少此字段时可用 `task`。Hook 在截断前提取摘要，旧缓存若只剩附件头则等下次请求自然更新。
- 原生端负责打开会话并判断是否确认。需要标记已读时，向 `POST /api/session/focus` 发送原始 `id` 和空字符串 `workspace`，只更新指定卡片。非空项目名保留给显式的项目窗口切换。
- 待办使用 `POST /api/todo/add`、`toggle`、`delete` 和 `pomo`。编辑和跨优先级移动仍依赖已安装的 `clawd_daily_db.update_task`。变更该函数签名时要兼顾现有客户端。
- 会话跟踪器通过 `local.clawdstudio.float` 判断宿主是否运行，避免重复的完成通知。宿主缺席时按套件原有规则通知。

在 Clawd Studio Kit 仓库根目录运行 `python3 -B -m unittest discover -s tests`，可在隔离环境检查接口。原生窗口交互、会话定位及共享岛协议在 Glass Island 测试。

## 日报中心

- 原生面板可探测 `GET /api/reports`，成功时返回 `today` 和按日期倒序的 `reports` 数组，空数组也表示可用。打开同源 `/reports/`，旧版 HUD 不支持时回退本地文件。
- `GET /api/reports?q=关键词` 检索本机日报。`GET /api/reports/YYYY-MM-DD` 读取某天的概览和工作记录。仅索引日报目录里的有效日期常规文件，HTML 和 Markdown 分别可选。
- 网页发起 `POST /api/recap` 或 `POST /api/polish` 时可传 `{"autoOpen":false}`，通过 `GET /api/report-status` 跟踪任务，避免自动打开第二个窗口。原有调用方的行为保持不变。
