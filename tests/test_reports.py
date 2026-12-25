"""Exercise the report browser through its loopback HTTP interface."""
import json
import os
import runpy
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'


class Archive(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.addCleanup(setattr, sys, 'path', sys.path[:])
        with patch.dict(os.environ, HOME=temp.name, USERPROFILE=temp.name, CLAWD_DAILY_DIR=temp.name), patch.dict(sys.modules):
            sys.modules.pop('clawd_daily_db', None)
            hud = runpy.run_path(str(SCRIPTS / 'agy-hud-web'))
        self.assertEqual(hud['db'].DAILY_DIR, self.root)
        self.archive = hud['clawd_reports']
        server = ThreadingHTTPServer(('127.0.0.1', 0), hud['Handler'])
        self.base = f'http://127.0.0.1:{server.server_port}'
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def get(self, path, status=200, **headers):
        try:
            response = urlopen(Request(self.base + path, headers=headers), timeout=4)
        except HTTPError as err:
            response = err
        with response:
            self.assertEqual(response.status, status)
            self.headers = response.headers
            return response.read().decode()

    def test_assets_and_empty_archive(self):
        self.assertIn('/reports/', self.get('/'))
        self.assertIn('日报中心', self.get('/reports/'))
        self.assertIn('/api/reports', self.get('/reports/app.js'))
        self.assertIn('.metric', self.get('/reports/style.css'))
        self.assertEqual(json.loads(self.get('/api/reports'))['reports'], [])

    def test_date_pairs_search_and_refresh(self):
        html = self.root / '2026-10-01.html'
        html.write_text("""<h1>A &amp; B</h1>
            <div class="out-card"><span class="ws-chip">Engine</span><div class="out-title">Ready</div></div>
            <svg><title>Codex | Engine | 12:01-13:00 (5 条记录)</title></svg>""", encoding='utf-8')
        (self.root / '2026-10-01.md').write_text('中文记录', encoding='utf-8')
        (self.root / '2026-09-30.md').write_text('手记', encoding='utf-8')
        rows = json.loads(self.get('/api/reports'))['reports']
        self.assertEqual([r['day'] for r in rows], ['2026-10-01', '2026-09-30'])
        self.assertEqual(rows[0]['title'], 'A & B')
        self.assertEqual(rows[0]['formats'], ['html', 'md'])
        detail = json.loads(self.get('/api/reports/2026-10-01'))
        self.assertEqual(detail['outputs'][0]['ws-chip'], 'Engine')
        self.assertEqual(detail['sessions'][0], ['Codex', 'Engine', '12:01', '13:00', '5'])
        self.assertEqual(detail['markdown'], '中文记录')
        for term in ['engine', '中文', '手记']:
            self.assertEqual(len(json.loads(self.get('/api/reports?q=' + quote(term)))['reports']), 1)
        fresh = self.root / 'new.tmp'
        fresh.write_text('<h1>Updated</h1>')
        fresh.replace(html)
        self.assertEqual(json.loads(self.get('/api/reports'))['reports'][0]['title'], 'Updated')

    def test_file_replaced_between_inspection_and_open(self):
        report = self.root / '2026-01-01.html'
        report.write_text('public')
        private = self.root / 'private.txt'
        private.write_text('private')
        before = report.lstat()
        private.replace(report)
        with patch.object(Path, 'lstat', return_value=before):
            with self.assertRaises(FileNotFoundError):
                self.archive.read(report)

    def test_symlink_not_in_archive(self):
        secret = self.root / 'private.txt'
        secret.write_text('private')
        try:
            (self.root / '2026-01-01.html').symlink_to(secret)
        except OSError as exc:
            if getattr(exc, 'winerror', None) != 1314:
                raise
            self.skipTest('Windows requires Developer Mode or the create symbolic links privilege')
        self.assertEqual(json.loads(self.get('/api/reports'))['reports'], [])
        self.get('/reports/2026-01-01.html', 404)

    def test_only_regular_dated_files_and_isolated_originals(self):
        (self.root / 'private.txt').write_text('private')
        (self.root / '2026-01-02.md').mkdir()
        (self.root / '2026-02-30.md').write_text('invalid')
        (self.root / '2026-02-20.html').touch()
        self.assertEqual(json.loads(self.get('/api/reports'))['reports'], [])
        for path in ['private.txt', '../private.txt', '%2e%2e/private.txt', '2026-01-01.html', '2026-02-30.md']:
            self.get('/reports/' + path, 404)
        self.get('/api/reports', 403, Host='example.org')
        self.get('/api/reports', 403, **{'Sec-Fetch-Site': 'cross-site'})
        (self.root / '2026-01-03.html').write_text('<script>alert(1)</script>')
        self.get('/reports/2026-01-03.html')
        self.assertIn('sandbox', self.headers['Content-Security-Policy'])
        self.assertIn("default-src 'none'", self.headers['Content-Security-Policy'])
        (self.root / '2026-01-03.md').write_text('note')
        self.assertEqual(self.get('/reports/2026-01-03.md'), 'note')
        self.assertIn('attachment', self.headers['Content-Disposition'])
