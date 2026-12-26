"""报告节点拿到的数据，以及报告被截断时的提示。不联网。"""
import unittest
from unittest.mock import patch

from app.graph.node_names import GraphNode as N
from app.graph.nodes.report_generator import report_generator_node
from app.graph.state import StateKey as K
from app.llm.client import ReplyTruncated
from app.llm.dto import Plan, ToolParameters


class Report(unittest.IsolatedAsyncioTestCase):
    async def run_node(self, **chat):
        plan = Plan()
        plan.append_step(N.SQL_GENERATION, ToolParameters(instruction="查余额", sql_query="SELECT balance FROM trans"))
        plan.append_step(N.PYTHON_GENERATION, ToolParameters(instruction="算增长率"))
        plan.append_step(N.REPORT_GENERATION, ToolParameters(summary_and_recommendations="汇总"))
        output = {"step_2_analysis": "增长率是 37.5%", "step_1": '{"data":[{"balance":"20100"}]}',
                  "step_1_sqlgen_error": "旧的报错"}
        with patch("app.llm.client.chat", **chat) as self.chat:
            update = await report_generator_node({K.PLAN: plan.model_dump_json(), K.CURRENT_STEP: 3,
                                                  K.EXECUTION_OUTPUT: output})
        return update[K.REPORT_RESULT]

    async def test_every_step_reaches_the_report(self):
        self.assertEqual(await self.run_node(return_value="完成"), "完成")
        prompt = self.chat.call_args.args[0]
        self.assertIn("SELECT balance FROM trans", prompt)
        self.assertIn("增长率是 37.5%", prompt)   # Python 步骤的结论，以前会被漏掉
        self.assertLess(prompt.index("20100"), prompt.index("增长率是 37.5%"))
        self.assertNotIn("旧的报错", prompt)

    async def test_truncated_report_is_delivered_with_a_visible_note(self):
        for text in ("# 报告\n正文写到一", "# 报告\n```echarts\n{"):
            with self.subTest(text):
                report = await self.run_node(side_effect=ReplyTruncated(text))
                self.assertTrue(report.startswith(text))
                self.assertEqual(report.count("```") % 2, 0)
                self.assertTrue(report.splitlines()[-1].startswith("> 注意：报告超过长度上限"))


if __name__ == "__main__":
    unittest.main()
