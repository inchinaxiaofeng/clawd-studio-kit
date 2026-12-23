# 可选的本地待办收件箱

把消息整理和正式待办分开。飞书和图片读取分别授权，默认都关闭。原有安装器、HUD、日报和计划保持原样。脚本需要 Python 3.9+，只使用标准库。命令均从仓库根目录执行。

## 单独试用

先运行 `python3 -B -m unittest discover -s inbox`。测试使用临时目录、模拟 CLI 和真实的 Kit 建表逻辑，不需要飞书账号。图片预览测试在没有 macOS sips 的系统上跳过。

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
