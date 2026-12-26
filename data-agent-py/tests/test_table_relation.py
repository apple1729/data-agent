"""选表节点：语义命中的表不会被模型删掉，候选表带全部列。不联网，不连数据库。"""
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.db.models import DbColumn, DbForeignKey, DbTable
from app.graph.nodes.table_relation import _select_threshold, table_relation_node
from app.graph.state import StateKey as K


NOTES = {"demo": {"constructorStandings": {"wins": dict(
    description="number of wins so far", values="", examples=[0, 7], complete=False, note="")}}}


def table(name, *columns):
    made = DbTable(id=uuid4(), name=name, description=name, database_id="demo")
    made.columns = [DbColumn(id=uuid4(), name=c, type="text", description=c, is_primary_key=False, table_id=made.id)
                    for c in columns]
    return made


def link(source, target):
    return DbForeignKey(id=uuid4(), source_column=source.columns[0], target_column=target.columns[0])


class ChooseTables(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # 两张积分表都命中，races 只是靠外键带进来的
        self.results = table("constructorResults", "raceId", "points")
        self.standings = table("constructorStandings", "raceId", "wins", "points")
        self.races = table("races", "raceId", "year")
        self.tables = [self.results, self.standings, self.races]
        self.fks = [link(self.results, self.races), link(self.standings, self.races)]

    async def choose(self, reply):
        """返回最终的表名。self.prompt 是发给模型的内容，self.ids 是查候选表用的 id。"""
        def by_ids(ids):
            self.ids = [str(i) for i in ids]
            return [t for t in self.tables if str(t.id) in self.ids]

        hit = [{"metadata": {"tableId": str(t.id)}, "score": 0.6} for t in (self.results, self.standings)]
        wins = {"metadata": {"tableId": str(self.standings.id), "columnId": str(self.standings.columns[1].id)}, "score": 0.5}
        with patch.multiple("app.db.schema_repo", find_foreign_keys_by_database=lambda _: self.fks,
                            find_tables_with_columns=by_ids,
                            find_tables_by_database_and_names=lambda _, names: [t for t in self.tables if t.name in names]), \
                patch("app.db.column_notes._load", return_value=NOTES), \
                patch("app.llm.client.chat", return_value=reply) as chat:
            update = await table_relation_node({K.DATABASE_ID: "demo", K.REWRITE_QUERY: "积分最高的车队",
                                                K.TABLE_SCHEME: hit, K.COLUMN_SCHEME: [wins]})
        self.prompt = chat.call_args.args[0]
        self.schema = update[K.TABLE_RELATION]
        return {t["name"] for t in json.loads(update[K.TABLE_RELATION])["dbTables"]}

    async def test_model_cannot_drop_a_recalled_table(self):
        self.assertEqual(await self.choose('["constructorResults"]'), {"constructorResults", "constructorStandings"})

    async def test_table_from_a_foreign_key_is_up_to_the_model(self):
        self.assertNotIn("races", await self.choose('["constructorResults"]'))
        self.assertIn("# Table: races", self.prompt)
        for reply in ('["races"]', '["RACES"]'):   # 大小写写错也认得
            self.assertIn("races", await self.choose(reply))

    async def test_unrelated_question_still_gets_an_empty_schema(self):
        self.assertEqual(await self.choose("[]"), set())

    async def test_model_sees_every_column_of_a_candidate(self):
        await self.choose("[]")
        # 召回只命中了 wins，以前 points 和 year 都不会给模型看
        self.assertEqual(self.prompt.count("(points: text"), 2)
        self.assertIn("(year: text", self.prompt)

    async def test_final_schema_carries_the_column_notes(self):
        await self.choose('["races"]')
        self.assertIn("number of wins so far", self.schema)
        self.assertNotIn("number of wins so far", self.prompt)   # 选表时不带，省 token

    async def test_each_candidate_is_fetched_once(self):
        await self.choose("[]")
        self.assertEqual(sorted(self.ids), sorted(str(t.id) for t in self.tables))

    def test_best_table_counts_once_when_nothing_reaches_the_threshold(self):
        scores = {"a": 0.66, "b": 0.60, **{f"other{i}": 0.41 for i in range(6)}}
        # 阈值高过 0.66 时，表和列的最高分都是 a，算成两张就会挤掉 b
        self.assertEqual(_select_threshold(scores, [("a", "a.x", 0.65)]).table_ids, ["a", "b"])


if __name__ == "__main__":
    unittest.main()
