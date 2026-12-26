"""字段说明：补进表结构、渲染成提示词，以及随代码提交的那份说明本身。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import settings
from app.db import column_notes
from app.domain.schema import DbColumnView, DbTableView, Schema

LOAN = {
    "status": dict(description="repayment status", values="'A' stands for contract finished", examples=["A", "B"],
                   complete=True, note=""),
    "date": dict(description="", values="", examples=["1994-01-05"], complete=False, note="日期存成文本，格式 YYYY-MM-DD"),
    "duration": dict(description="in months", values="", examples=[12, 24], complete=True, note=""),
}


class Notes(unittest.TestCase):
    def render(self, notes):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()), "notes.json")
        if notes is not None:
            folder.write_text(json.dumps(notes, ensure_ascii=False), encoding="utf-8")
        self.enterContext(patch.object(settings, "COLUMN_NOTES", folder))
        column_notes._load.cache_clear()
        self.addCleanup(column_notes._load.cache_clear)
        table = DbTableView(name="loan", columns=[
            DbColumnView(name="loan_id", type="integer", description="loan id", isPrimaryKey=True),
            *(DbColumnView(name=name, type="text", description=name) for name in LOAN)])
        column_notes.annotate("financial", [table])
        # 节点之间传的是 JSON，来回转一次，类型不能变
        return Schema.model_validate_json(Schema(databaseId="financial", dbTables=[table]).model_dump_json()).build_scheme_prompt()

    def test_model_sees_meaning_and_real_values(self):
        self.assertEqual(self.render({"financial": {"loan": LOAN}}).splitlines()[1:-1], [
            "# Table: loan",
            "[",
            "(loan_id: integer, loan id, primaryKey),",
            "(status: text, repayment status, Values: 'A' stands for contract finished, All values: ['A', 'B']),",
            "(date: text, date, Examples: ['1994-01-05'], Note: 日期存成文本，格式 YYYY-MM-DD),",
            "(duration: text, in months, All values: [12, 24]),",
            "]",
        ])

    def test_works_without_notes(self):
        for notes in ({}, {"financial": {}}, None):
            with self.subTest(notes):
                self.assertIn("(status: text, status),", self.render(notes))

    def test_quotes_are_escaped(self):
        table = DbTableView(name="cards", columns=[DbColumnView(name="name", type="text", examples=["Ancestor's Chosen"])])
        self.assertIn("['Ancestor''s Chosen']", Schema(dbTables=[table]).build_scheme_prompt())


class ShippedNotes(unittest.TestCase):
    def setUp(self):
        self.notes = json.loads(settings.COLUMN_NOTES.read_text(encoding="utf-8"))

    def test_values_survive_the_trip_between_nodes(self):
        for db, tables in self.notes.items():
            views = [DbTableView(name=name, columns=[DbColumnView(name=c) for c in columns]) for name, columns in tables.items()]
            column_notes.annotate(db, views)
            schema = Schema(databaseId=db, dbTables=views)
            with self.subTest(db):
                self.assertEqual(Schema.model_validate_json(schema.model_dump_json()), schema)

    def test_no_email_address_is_published(self):
        for name in ("column_notes.json", "column_notes_issues.csv", "column_notes_report.md"):
            with self.subTest(name):
                self.assertNotRegex((settings.DATA_DIR / name).read_text(encoding="utf-8"), r"[\w.+-]+@[\w-]+\.\w")

    def test_every_column_has_exactly_one_note(self):
        shipped = {(db, table, column) for db, tables in self.notes.items() for table, columns in tables.items() for column in columns}
        defined = {(db["db_id"], db["table_names_original"][owner], column)
                   for db in json.loads((settings.DATA_DIR / "dev_tables.json").read_text(encoding="utf-8"))
                   for owner, column in db["column_names_original"] if owner >= 0}
        self.assertEqual(shipped, defined)


if __name__ == "__main__":
    unittest.main()
