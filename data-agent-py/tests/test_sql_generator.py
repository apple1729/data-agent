"""SQL 生成节点：发给模型的提示词，以及从回复里取出 SQL。不联网。"""
import unittest
from unittest.mock import patch

from app.domain.result_set import SqlResultSet
from app.graph.node_names import GraphNode as N
from app.graph.nodes.sql_generator import PREVIOUS_CHARS, PREVIOUS_ROWS, _extract_sql, sql_generator_node
from app.graph.state import StateKey as K
from app.llm.dto import Plan, ToolParameters


def result(*rows):
    return SqlResultSet(column=list(rows[0]), data=list(rows)).model_dump_json()


class Prompt(unittest.IsolatedAsyncioTestCase):
    async def prompt_for(self, step, output=None):
        """跑真实节点，返回它发给模型的提示词。"""
        plan = Plan()
        plan.append_step(N.SQL_GENERATION, ToolParameters(
            instruction="查 1993-07-05 获批贷款的账户", sql_query="SELECT account_id FROM loan"))
        plan.append_step(N.SQL_GENERATION, ToolParameters(instruction="用步骤1得到的 account_id 查余额"))
        plan.append_step(N.SQL_GENERATION, ToolParameters(instruction="用步骤1和步骤2的结果查明细"))
        with patch("app.llm.client.chat", autospec=True, return_value="SELECT 1") as chat:
            await sql_generator_node({K.CURRENT_STEP: step, K.PLAN: plan.model_dump_json(),
                                      K.TABLE_RELATION: '{"databaseId":"demo"}', K.EXECUTION_OUTPUT: output or {}})
        chat.assert_called_once()
        return chat.call_args.args[0]

    async def test_later_step_sees_every_earlier_result(self):
        output = {"step_1": result({"account_id": "1787"}), "step_2": result({"balance": "20100"})}
        second, third = await self.prompt_for(2, output), await self.prompt_for(3, output)
        self.assertIn('{"account_id": "1787"}', second)
        self.assertIn("SELECT account_id FROM loan", second)
        self.assertNotIn("20100", second)
        self.assertIn("1787", third)
        self.assertIn("20100", third)

    async def test_first_step_has_no_earlier_result(self):
        prompt = await self.prompt_for(1, {"step_1": result({"account_id": "1787"})})
        self.assertNotIn("1787", prompt)
        self.assertNotIn("{previous_results}", prompt)

    async def test_shortened_results_say_so(self):
        note = "没有列全：一共取回"
        self.assertNotIn(note, await self.prompt_for(2, {"step_1": result({"id": "1"})}))
        many = await self.prompt_for(2, {"step_1": result(*({"id": f"row{i}"} for i in range(PREVIOUS_ROWS + 5)))})
        self.assertIn(f"row{PREVIOUS_ROWS - 1}", many)
        self.assertNotIn(f"row{PREVIOUS_ROWS}", many)
        self.assertIn(f"{note} {PREVIOUS_ROWS + 5} 行", many)
        wide = await self.prompt_for(2, {"step_1": result({"body": "长" * 5000})})
        self.assertNotIn("长" * (PREVIOUS_CHARS + 1), wide)
        self.assertIn(note, wide)

    async def test_python_conclusion_is_passed_on(self):
        self.assertIn("华东最高", await self.prompt_for(2, {"step_1_analysis": "华东最高"}))

    async def test_dialect_matches_the_database(self):
        prompt = await self.prompt_for(1)
        self.assertIn("必须严格遵循 **SQLite** 的语法规范", prompt)
        self.assertIn("CAST(分子 AS REAL)", prompt)


class ExtractSql(unittest.TestCase):
    def test_removes_markers_and_leading_talk(self):
        query = "SELECT a\nFROM t"
        for raw in (query, f"```sql\n{query}\n```", f"{query}\n```", f"```sql\n{query}", f"好的：\n```sql\n{query}\n```",
                    f"注意：只输出 SQL。\n\n---\n\n{query}", f"用 SELECT 查询：\n```sql\n{query}\n```\n以上。"):
            with self.subTest(raw):
                self.assertEqual(_extract_sql(raw), query)

    def test_leaves_whole_statements_alone(self):
        for sql in ("WITH x AS (\n  SELECT 1\n)\nSELECT * FROM x", "(SELECT 1)\nUNION\nSELECT 2",
                    "/* 说明 */ SELECT 1 WHERE 1 IN (\nSELECT 1)", "INSERT INTO t\nSELECT 1", "没有查询"):
            with self.subTest(sql):
                self.assertEqual(_extract_sql(sql), sql)

    def test_never_runs_half_of_a_query(self):
        """切错了也可能跑得通，悄悄查出错误的结果。拿不准就整段交出去，让它报语法错误再重试。"""
        for raw in ("只输出 SQL。SELECT 1 UNION ALL\nSELECT 2", "最终SQLSELECT 1\nEXCEPT\nSELECT 2",
                    "SQL：SELECT name FROM t;\n\n核对行数：\nSELECT COUNT(*) FROM t",
                    "SELECT name FROM t;\n```\n核对行数：\nSELECT COUNT(*) FROM t"):
            with self.subTest(raw):
                self.assertEqual(_extract_sql(raw), raw.replace("```", ""))

    def test_long_blank_runs_are_fast(self):
        self.assertEqual(_extract_sql("x" + " " * 200_000 + "y"), "x" + " " * 200_000 + "y")


if __name__ == "__main__":
    unittest.main()
