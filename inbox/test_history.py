import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import history
import sync
import desk


class History(unittest.TestCase):
    @patch("desk.local_page",return_value="file:///example.html")
    def test_merge(self, _):
        item = {"source":"om_demo", "origin":"demo","title":"Demo"}
        state = dict(items={"om_demo":item},pending={})
        rows = [{"id":"a1","title":"Demo","match":"om_demo"}, {"id":"b2","title":"Backup"}]
        history.merge(state, rows)
        history.merge(state, rows)
        self.assertEqual(len(sync.candidate_rows(state)),2)
        self.assertEqual(sync.candidate_rows(state)[0]["boardKey"],"a1")
        with self.assertRaises(ValueError):
            history.merge(state, [{"id":"b2","title":"overwrite"}])
        with self.assertRaises(ValueError):
            history.merge(state, [{"id":"c3","title":"same","match":"om_demo"}])

    def test_delivery(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            page = root/"board.html"
            page.touch()
            with patch.dict(os.environ,CLAWD_HISTORY_PAGE=str(page)), patch.object(sync,"ROOT",root), \
                 patch.object(sync,"DAILY",root/"view"):
                state = dict(items={},pending={},index={})
                history.merge(state,[{"id":"demo","title":"Check dates"}])
                sync.publish(state)
                sync.deliver()
                data = json.loads((root/"view/candidates.json").read_text(encoding="utf-8"))
                self.assertTrue(desk.source_url(data["items"][0]).endswith("#task/demo"))
                self.assertFalse((root/"view/tasks.db").exists())
