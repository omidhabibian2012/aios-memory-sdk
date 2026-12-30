import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from aios_memory import Memory, ConflictError, IntegrityError
from aios_memory.cli import main

class TestMemory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "memory.sqlite"
        self.m = Memory(self.path)
        self.addCleanup(self.m.close)

    def test_empty(self):
        self.assertIsNone(self.m.latest("demo"))
        self.assertEqual(self.m.verify(), 0)

    def test_resume_after_reopen(self):
        self.m.checkpoint("demo", {"next": "test", "text": "سلام"}, expected_revision=0)
        with Memory(self.path) as reopened:
            self.assertEqual(reopened.latest("demo")["payload"]["state"]["next"], "test")
            reopened.checkpoint("demo", {"next": "review"}, expected_revision=1)
        self.assertEqual([r["revision"] for r in self.m.history("demo")], [1, 2])

    def test_isolation(self):
        self.m.checkpoint("app", {"next": "a"}, expected_revision=0)
        self.m.checkpoint("web", {"next": "b"}, expected_revision=0)
        self.assertEqual(self.m.latest("web")["payload"]["state"], {"next": "b"})
        self.assertEqual(self.m.verify(), 2)

    def test_stale_write(self):
        self.m.checkpoint("demo", {}, expected_revision=0)
        with self.assertRaises(ConflictError):
            self.m.checkpoint("demo", {}, expected_revision=0)
        self.assertEqual(self.m.verify(), 1)

    def test_concurrent_writers(self):
        def write(i):
            with Memory(self.path) as m:
                try:
                    m.checkpoint("demo", {"writer": i}, expected_revision=0)
                    return True
                except ConflictError:
                    return False
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(write, range(4))), 1)

    def test_binary_backup_restore(self):
        b = bytes(range(256))
        self.m.checkpoint("demo", {"source": "example"}, expected_revision=0, attachments={"patch.bin": b})
        self.m.checkpoint("other", {}, expected_revision=0)
        with Memory(Path(self.tmp.name) / "restored.sqlite") as restored:
            self.assertEqual(restored.restore(self.m.export()), 2)
            self.assertEqual(restored.attachment("demo", 1, "patch.bin"), b)
            self.assertEqual(restored.export(), self.m.export())

    def test_restore_nonempty(self):
        self.m.checkpoint("demo", {}, expected_revision=0)
        with self.assertRaises(ConflictError):
            self.m.restore(self.m.export())
        self.assertEqual(self.m.verify(), 1)

    def test_corrupt_backup(self):
        self.m.checkpoint("demo", {}, expected_revision=0)
        raw = json.loads(self.m.export())
        raw["body"]["records"][0]["payload"]["state"] = {"changed": True}
        with Memory(":memory:") as restored:
            with self.assertRaises(IntegrityError):
                restored.restore(json.dumps(raw).encode())
            self.assertEqual(restored.verify(), 0)

    def test_corrupt_row(self):
        self.m.checkpoint("demo", {}, expected_revision=0)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE checkpoints SET digest='bad'")
        with self.assertRaises(IntegrityError):
            self.m.verify()
        with self.assertRaises(IntegrityError):
            self.m.checkpoint("demo", {}, expected_revision=1)

    def test_missing_middle(self):
        for rev in range(3):
            self.m.checkpoint("demo", {"n": rev}, expected_revision=rev)
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM checkpoints WHERE revision=2")
        with self.assertRaises(IntegrityError):
            self.m.verify()

    def test_invalid_input(self):
        for name in ("../demo", "", "a/b"):
            with self.assertRaises(ValueError):
                self.m.checkpoint(name, {}, expected_revision=0)
        with self.assertRaises(ValueError):
            self.m.checkpoint("demo", {"number": float("nan")}, expected_revision=0)
        with self.assertRaises(ValueError):
            self.m.checkpoint("demo", {}, expected_revision=0, attachments={"../x": b"bad"})
        with self.assertRaises(ValueError):
            self.m.checkpoint("demo", {}, expected_revision=0, attachments={"big": b"x"*(8*1024*1024+1)})
        self.assertEqual(self.m.verify(), 0)

    def test_cli(self):
        state = Path(self.tmp.name) / "state.json"
        state.write_text('{"next":"review"}')
        backup = Path(self.tmp.name) / "backup.json"
        prefix = ["--db", str(self.path)]
        self.assertEqual(main(prefix + ["checkpoint", "demo", "--expected", "0", "--state", str(state)]), 0)
        self.assertEqual(main(prefix + ["export", str(backup)]), 0)
        self.assertEqual(main(prefix + ["export", str(backup)]), 1)
        self.assertEqual(main(["--db", str(Path(self.tmp.name)/"new.db"), "restore", str(backup)]), 0)

if __name__ == "__main__":
    unittest.main()
