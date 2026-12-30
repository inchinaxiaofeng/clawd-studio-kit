"""Isolated tests for Linux gtk/web dual HUD mode installation and agy-hud-gtk helpers."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class LinuxDualHudModeTests(unittest.TestCase):
    def _run_install(self, home: Path, extra_env: dict = None) -> subprocess.CompletedProcess:
        fake_bin = home / ".fake-bin"
        fake_bin.mkdir(parents=True, exist_ok=True)
        # Stub systemctl/launchctl so isolated install tests never touch real user services
        for name in ("systemctl", "launchctl"):
            stub = fake_bin / name
            stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            stub.chmod(0o755)
        env = os.environ.copy()
        env["HOME"] = str(home)
        env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
        env.pop("CLAWD_HUD_MODE", None)
        env.pop("CLAWD_DAILY_DIR", None)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["bash", str(ROOT / "install.sh")],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )

    @unittest.skipIf(sys.platform == "darwin", "Linux dual-mode installer test")
    def test_install_preserves_and_switches_hud_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            # 1. Fresh install defaults to web
            r1 = self._run_install(home)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            cfg = json.loads((home / ".config/clawd-studio/config.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["hud_mode"], "web")
            self.assertEqual((home / ".local/bin/agy-hud").resolve().name, "agy-hud-web")
            self.assertTrue((home / ".gemini/config/scripts/clawd_hud_core.py").is_file())

            # 2. Explicit CLAWD_HUD_MODE=gtk switches symlink and config
            r2 = self._run_install(home, {"CLAWD_HUD_MODE": "gtk"})
            self.assertEqual(r2.returncode, 0, r2.stderr)
            cfg = json.loads((home / ".config/clawd-studio/config.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["hud_mode"], "gtk")
            self.assertEqual((home / ".local/bin/agy-hud").resolve().name, "agy-hud-gtk")
            self.assertTrue((home / ".local/bin/agy-hud-web").is_symlink())
            self.assertTrue((home / ".local/bin/agy-hud-gtk").is_symlink())

            # 3. Re-install without CLAWD_HUD_MODE preserves existing gtk mode
            r3 = self._run_install(home)
            self.assertEqual(r3.returncode, 0, r3.stderr)
            cfg = json.loads((home / ".config/clawd-studio/config.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["hud_mode"], "gtk")
            self.assertEqual((home / ".local/bin/agy-hud").resolve().name, "agy-hud-gtk")

    def test_gtk_script_has_no_personal_paths_and_supports_waiting(self):
        src = (ROOT / "scripts/agy-hud-gtk").read_text(encoding="utf-8")
        self.assertNotIn("/home/", src)
        self.assertIn("WAITING_FOR_INPUT", src)
        self.assertIn("confirmed_finishes", src)
        self.assertIn('v.get("status") != "DONE"', src)


if __name__ == "__main__":
    unittest.main()
