"""业务库只读的回归测试。SQL 是大模型写的，不能让它改数据或往磁盘写文件。"""
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import settings
from app.db import business_db
from app.graph.nodes.sql_execute import _run_sql


class ReadOnlyBusinessDb(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.path = self.root / "demo" / "demo.sqlite"
        self.path.parent.mkdir()
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("CREATE TABLE t(x); INSERT INTO t VALUES (1),(2),(3);")
        self.before = self.path.read_bytes()
        self.enterContext(patch.object(settings, "BIRD_DB_DIR", self.root))

    def test_queries_work(self):
        for sql, rows in (
            ("SELECT x FROM t WHERE x > 1 ORDER BY x", [{"x": "2"}, {"x": "3"}]),
            ("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 3) "
             "SELECT sum(i) AS s FROM n", [{"s": "6"}]),
            ("SELECT x, rank() OVER (ORDER BY x DESC) AS r FROM t LIMIT 1", [{"x": "3", "r": "1"}]),
        ):
            with self.subTest(sql):
                self.assertEqual(_run_sql("demo", sql)[0].data, rows)

    def test_writes_are_rejected(self):
        extra = self.root / "extra.sqlite"
        for sql in ("DROP TABLE t", "ALTER TABLE t RENAME TO u", "CREATE TABLE u(x)",
                    "DELETE FROM t", "DELETE FROM t RETURNING x", "UPDATE t SET x = 0",
                    "INSERT INTO t VALUES (4)", f"ATTACH '{extra}' AS extra", f"VACUUM INTO '{extra}'"):
            with self.subTest(sql):
                self.path.write_bytes(self.before)
                with self.assertRaisesRegex(ValueError, "只允许执行查询语句"):
                    _run_sql("demo", sql)
                self.assertEqual(self.path.read_bytes(), self.before)
                self.assertFalse(extra.exists())

    def test_other_errors_keep_their_message(self):
        with self.assertRaisesRegex(sqlite3.OperationalError, "no such column"):
            _run_sql("demo", "SELECT missing FROM t")

    def test_connection_is_closed_after_use(self):
        with business_db.connect("demo") as conn:
            conn.execute("SELECT 1")
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
        self.path.unlink()  # 文件还被占用的话，Windows 上这一步会报错
