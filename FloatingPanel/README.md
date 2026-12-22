# Clawd Float 已移交 Glass Island

原生应用由 [Glass Island](https://github.com/inchinaxiaofeng/GlassIsland) 维护。请在该仓库查看构建、测试、签名和部署说明。本目录保留旧链接的迁移说明。Clawd Studio Kit 可以单独安装、运行和测试，无需 Xcode 或代码签名证书。

## 本机接口

- HUD 默认监听 `127.0.0.1:23338`。`GET /api/state` 返回 `sessions` 和 `todos`。会话至少包含字符串 `id` 和 `status`。保留来源前缀，避免不同客户端的会话混淆。
- 原生端负责打开会话并判断是否确认。需要标记已读时，向 `POST /api/session/focus` 发送原始 `id` 和空字符串 `workspace`，只更新指定卡片。非空项目名保留给显式的项目窗口切换。
- 待办使用 `POST /api/todo/add`、`toggle`、`delete` 和 `pomo`。编辑和跨优先级移动仍依赖已安装的 `clawd_daily_db.update_task`。变更该函数签名时要兼顾现有客户端。
- 会话跟踪器通过 `local.clawdstudio.float` 判断宿主是否运行，避免重复的完成通知。宿主缺席时按套件原有规则通知。

在 Clawd Studio Kit 仓库根目录运行 `python3 -B -m unittest discover -s tests`，可在隔离环境检查接口。原生窗口交互、会话定位及共享岛协议在 Glass Island 测试。
