"""Import an explicitly reviewed JSON list into the inbox, without touching tasks."""
import argparse
import fcntl
import json
import os
import sys

import desk
import sync


def merge(state, rows):
    if not isinstance(rows, list):
        raise ValueError("输入必须是数组")
    history = dict(state.get("history_board", {}))
    matches = {v["match"] for v in history.values() if v.get("match")}
    for row in rows:
        if not isinstance(row, dict) or set(row) - {"id","title","level","due","project","note","match"}:
            raise ValueError("不支持的字段")
        key, match = row.get("id"), row.get("match")
        if not desk.board_url(key) or not isinstance(row.get("title"), str):
            raise ValueError("请检查历史页路径、编号和标题")
        item = dict(source="board_"+key, version=sync.digest(json.dumps(row,sort_keys=True)),
                    title=row["title"].strip(), level=row.get("level","P1"),
                    origin="历史看板", due=row.get("due",""), note=row.get("note",""),
                    project=row.get("project",""))
        if not desk.valid(item) or len(item["title"])>200:
            raise ValueError("候选内容、优先级或日期无效")
        if key in history:
            if history[key]["version"] == item["version"]:
                continue
            raise ValueError("同一编号已有不同快照，拒绝覆盖")
        if match is not None:
            if match in matches or match not in state["items"] or state["items"][match].get("withdrawn"):
                raise ValueError("关联必须指向未撤回且未重复关联的飞书来源")
            item["match"] = match
            matches.add(match)
        history[key] = item
    state["history_board"] = history


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="写入候选，默认仅预览数量")
    args = parser.parse_args()
    os.umask(0o077)
    os.environ["CLAWD_HISTORY_PAGE"] = sync.preferences(sync.PREFS)["history_page"]
    sync.ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (sync.ROOT/"lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = sync.ROOT/"state.json"
        state = json.loads(path.read_text()) if path.exists() else dict(items={},index={},pending={})
        before = len(sync.candidate_rows(state))
        merge(state, json.load(sys.stdin))
        print("新增候选",len(sync.candidate_rows(state))-before, "历史来源",len(state["history_board"]))
        if args.apply:
            sync.publish(state)
            sync.deliver()


if __name__ == "__main__":
    main()
