import tempfile
import unittest
from pathlib import Path

from timeplanner.models import empty_state, parse_state
from timeplanner.storage import Storage


class StorageTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "state.json"

    def test_missing_file_returns_skeleton(self):
        data = Storage(self.path).load()
        self.assertEqual(data, empty_state())
        parse_state(data)  # 空骨架本身必须能通过校验

    def test_roundtrip(self):
        data = empty_state()
        data["tasks"].append({
            "id": "t1",
            "title": "实验报告",
            "deadline": "2026-12-20 23:55",
            "duration_min": 120,
            "importance": 4,
            "splittable": True,
            "min_chunk_min": 30,
        })
        store = Storage(self.path)
        store.save(data)
        self.assertTrue(self.path.exists())
        self.assertEqual(store.load(), data)

    def test_corrupt_file_backs_up_and_falls_back(self):
        garbage = "{ 这不是合法的 JSON !!!"
        self.path.write_text(garbage, encoding="utf-8")
        data = Storage(self.path).load()
        self.assertEqual(data, empty_state())
        backup = Path(str(self.path) + ".bak")
        self.assertTrue(backup.exists())
        self.assertEqual(backup.read_text(encoding="utf-8"), garbage)
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
