import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def executable(cli):
    if os.name == "nt":
        wrapper = cli.with_suffix(".cmd")
        wrapper.write_bytes(b'@echo off\r\n@"%MOCK_PYTHON%" -X utf8 "%~dp0mock-cli" %*\r\n')
        return wrapper
    cli.chmod(0o700)
    return cli


class InboxCLI(unittest.TestCase):
    def test_offline_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'.config/clawd-studio').mkdir(parents=True)
            cli = root / "mock-cli"
            cli.write_text('''#!/usr/bin/env python3
import json, sys
args=sys.argv[1:]
if args == ["auth","status","--json"]:
    print(json.dumps({"identities":{"user":{"openId":"ou_self"}}}))
else:
    assert args[:2] == ["im","+messages-search"]
    group = args[args.index("--chat-type")+1]=="group"
    assert group == ("--is-at-me" in args)
    print(json.dumps({"messages":[] if group else [dict(
        chat_type="p2p", message_id="om_demo", sender={"id":"ou_other"},
        create_time="2025-01-01 12:00", content="Confirm example",
        message_app_link="https://applink.feishu.cn/client/chat/open?openChatId=oc_demo&position=7")]}))
''')
            cli = executable(cli)

            def run(command, items=None, expected=0):
                p = subprocess.run([sys.executable, "-B", REPO/"inbox/sync.py",command],
                                   env=dict(os.environ, HOME=tmp, USERPROFILE=tmp, MOCK_PYTHON=sys.executable),
                                   input=json.dumps(items),encoding="utf-8",capture_output=True)
                self.assertEqual(p.returncode,expected,p.stderr)
                if not expected:
                    return json.loads(p.stdout)

            run("read",expected=2)
            self.assertFalse((root/".local/share/clawd-daily/inbox/state.json").exists())
            (root/".config/clawd-studio/inbox.json").write_text(json.dumps({"feishu_enabled":True,"lark_cli":str(cli)}))
            self.assertEqual(run("read")["pending"],1)
            msg, = run("batch")
            run("review",[dict(id=msg["id"],version=msg["version"],
                               tasks=[{"title":"Review draft","level":"P2"}])])
            run("deliver")
            data=root/".local/share/clawd-daily"
            self.assertEqual(len(json.loads((data/"candidates.json").read_text(encoding="utf-8"))["items"]),1)
            self.assertFalse((data/"tasks.db").exists())
            self.assertEqual(run("read")["pending"],0)
            self.assertNotIn("Confirm example",(root/".local/share/clawd-daily/inbox/state.json").read_text(encoding="utf-8"))

    @unittest.skipUnless(os.name == "nt" or Path("/usr/bin/sips").exists(), "Windows or macOS image preview")
    def test_image_previews(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'.config/clawd-studio').mkdir(parents=True)
            cli = root / "mock-cli"
            cli.write_text('''#!/usr/bin/env python3
import base64, json, sys
from pathlib import Path
args=sys.argv[1:]
root=Path(__file__).parent
msg=dict(message_id="om_demo", sender={"id":"ou_other"}, chat_type="p2p",
         create_time="2025-01-01 12:00", content="[Image: img_one] ![](img_two)",
         message_app_link="https://applink.feishu.cn/client/chat/open?openChatId=oc_demo&position=7")
if args==["auth","status","--json"]:
    print(json.dumps({"identities":{"user":{"openId":"ou_self"}}}))
elif args[1]=="+messages-search":
    print(json.dumps({"messages":[] if "--is-at-me" in args else [msg]}))
elif args[1]=="+messages-mget":
    assert args[args.index("--message-ids")+1]=="om_demo"
    print(json.dumps({"messages":[msg]}))
else:
    assert args[:2]==["im","+messages-resources-download"]
    assert args[args.index("--type")+1]=="image"
    assert args[args.index("--message-id")+1]=="om_demo"
    key=args[args.index("--file-key")+1]
    if key=="img_two" and (root/"fail").exists():
        sys.exit(1)
    # Tiny synthetic GIF fixture, converted by the OS.
    Path(args[args.index("--output")+1]).write_bytes(base64.b64decode(
        "R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=="))
''')
            cli = executable(cli)
            config = root / ".config/clawd-studio/inbox.json"
            prefs = {"feishu_enabled":True, "lark_cli":str(cli)}
            config.write_text(json.dumps(prefs))

            def run(*args, expected=0, body=None):
                proc = subprocess.run([sys.executable, "-B", REPO/"inbox/sync.py", *args],
                                      env=dict(os.environ, HOME=tmp, USERPROFILE=tmp, MOCK_PYTHON=sys.executable),
                                      encoding="utf-8",input=json.dumps(body),capture_output=True)
                self.assertEqual(proc.returncode,expected,proc.stderr+proc.stdout)
                if not expected and proc.stdout:
                    return json.loads(proc.stdout)

            run("read")
            msg, = run("batch")
            self.assertEqual(msg["image_count"],2)
            self.assertFalse(msg["images_enabled"])
            run("images",expected=2)
            config.write_text(json.dumps(dict(prefs,feishu_images=True)))
            (root/"fail").touch()
            run("images",expected=1)
            self.assertFalse(list((root/".local/share/clawd-daily/inbox").glob("preview-*.png")))
            self.assertEqual(run("status")["pending"],1)
            (root/"fail").unlink()
            previews = run("images","--count","20")
            self.assertEqual([p["id"] for p in previews],["om_demo","om_demo"])
            paths = {Path(p["path"]) for p in previews}
            self.assertEqual(len(paths),2)
            for path in paths:
                self.assertEqual(path.parent.resolve(),(root/".local/share/clawd-daily/inbox").resolve())
                if os.name != "nt":
                    self.assertEqual(path.stat().st_mode & 0o777,0o600)
                self.assertEqual(path.read_bytes()[:8],b"\x89PNG\r\n\x1a\n")
            run("review",body=[dict(id=msg["id"],version=msg["version"],tasks=[])])
            self.assertFalse(any(path.exists() for path in paths))
            self.assertEqual(run("images"),[])
            self.assertEqual(len(run("images","--ids","om_demo")),2)
            config.write_text("{}")
            run("clear-images")
            self.assertFalse(any(path.exists() for path in paths))
            self.assertFalse(list(root.rglob("image.bin")))
