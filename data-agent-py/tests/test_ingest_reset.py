"""重复导入时，旧向量必须和业务表一起清掉。不连接真实数据库。"""
from unittest import TestCase
from unittest.mock import MagicMock

from scripts.ingest_bird import TABLES_TO_RESET, reset_tables


class ResetTables(TestCase):
    def truncated(self, vector_table):
        session = MagicMock()
        session.scalar.return_value = vector_table
        reset_tables(session)
        session.commit.assert_called_once()
        return str(session.execute.call_args.args[0])

    def test_stale_vectors_are_cleared(self):
        sql = self.truncated("vector_store")
        for table in (*TABLES_TO_RESET, "vector_store"):
            self.assertIn(table, sql)

    def test_first_import_has_no_vector_table(self):
        self.assertNotIn("vector_store", self.truncated(None))
