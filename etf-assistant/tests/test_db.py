import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import db


class DbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(str(Path(self.tmp.name) / "t.db"))
        db.init_db(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_ledger_append_only(self):
        h1 = db.append_ledger(self.conn, "2026-12-02T15:35:00", None, "candidate", {"a": 1})
        h2 = db.append_ledger(self.conn, "2026-12-02T15:35:01", None, "executed", {"a": 2})
        self.assertNotEqual(h1, h2)
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE ledger SET action='void' WHERE seq=1")

    def test_revision_unique_key(self):
        self.conn.execute(
            "INSERT INTO etf_daily VALUES('510300','2026-12-02',0,4.0,4.1,3.9,4.0,100,400,1,'t',0)")
        self.conn.execute(
            "INSERT INTO etf_daily VALUES('510300','2026-12-02',1,4.0,4.1,3.9,4.0,100,400,1,'t',0)")
        self.conn.execute(
            "UPDATE etf_daily SET void=1 WHERE symbol='510300' AND revision=0")
        n = self.conn.execute("SELECT COUNT(*) FROM v_daily").fetchone()[0]
        self.assertEqual(n, 1)


if __name__ == "__main__":
    unittest.main()
