# 历史候选与外部看板

在 ~/.config/clawd-studio/inbox.json 中把 history_page 设为本地 HTML 看板的绝对路径。看板详情需支持 #task/编号 定位。

如需补录，先整理一份本机 JSON 数组，只选择仍需确认的条目，排除已完成和暂停项。把文件放在仓库外。示例使用虚构数据。

```json
[
  {
    "id": "demo-review",
    "title": "核对演示稿",
    "project": "Orchard",
    "level": "P2",
    "due": "",
    "note": "旧看板记录，当前状态待本人确认"
  }
]
```

编号使用 2 至 63 个小写英文字母、数字、下划线或连字符，以字母或数字开始。若确认与现有飞书候选重复，可以增加 match 字段，值为本机 ~/.local/share/clawd-daily/inbox/candidates.json 中对应的 source。合并时沿用飞书标题与处理记录，附上历史页链接，不会凭同名自动合并。若关联已忽略的候选，原忽略记录仍有效。

```sh
python3 -B inbox/history.py < ~/Documents/history-list.json
python3 -B inbox/history.py --apply < ~/Documents/history-list.json
```

第一条仅预览统计，第二条才发布候选。需要先配置可用的历史页。同一编号和内容可重复导入，内容冲突会停止。历史来源不会作为飞书消息 ID 查询。脚本不会改动正式待办库。
