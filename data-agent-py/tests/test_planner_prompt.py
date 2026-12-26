"""规划提示词：初次规划和重规划用同一套规则，示例本身也要合格。"""
import re
import unittest
from unittest.mock import patch

from app.graph import nodes
from app.graph.node_names import GraphNode as N
from app.graph.plans import propose
from app.graph.state import StateKey as K
from app.llm import prompts
from app.llm.dto import Plan, ToolParameters


class PlanningPrompt(unittest.IsolatedAsyncioTestCase):
    async def prompt_of(self, node):
        plan = Plan()
        plan.append_step(N.SQL_GENERATION, ToolParameters(instruction="查询"))
        plan.append_step(N.REPORT_GENERATION, ToolParameters(summary_and_recommendations="汇总"))
        reply = plan.model_dump_json()
        state = {K.REWRITE_QUERY: "哪家店销售额最高", K.PLAN: reply, K.COMPLETED_STEPS: 0, K.REPLAN_REASON: "换个查法",
                 K.TABLE_RELATION: '{"databaseId":"demo","dbTables":[{"name":"SCHEMA_MARK"}]}'}
        with patch("app.llm.client.chat", return_value=reply) as chat:
            await node(state)
        return chat.call_args.args[0]

    async def test_both_planners_follow_the_same_rules(self):
        for node in (nodes.planner_node, nodes.replanner_node):
            prompt = await self.prompt_of(node)
            with self.subTest(node.__name__):
                self.assertIn(prompts.load("plan-rules"), prompt)
                self.assertIn("# Table: SCHEMA_MARK", prompt)   # 渲染过的文字，不是原始 JSON
                self.assertEqual(prompt.count("SCHEMA_MARK"), 1)   # 规划模板以前把整份表结构放了两遍
                self.assertNotRegex(prompt, r"\{\w+\}")   # 没有漏填的占位符

    async def test_examples_are_valid_plans(self):
        prompt = await self.prompt_of(nodes.planner_node)
        plans = [Plan.model_validate_json(text)
                 for text in re.findall(r"\*\*Your Output\*\*:\n(\{.*?\n\})", prompt, re.DOTALL)]
        self.assertEqual([len(plan.execution_plan) for plan in plans], [2, 4])   # 直接提问、开放分析
        for plan in plans:
            propose(plan, {})


if __name__ == "__main__":
    unittest.main()
