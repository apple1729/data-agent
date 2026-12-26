"""Offline A2A + LangGraph approval regressions. No external services."""
import json
import unittest
import sqlite3
from contextlib import closing
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.main import build_app
from app.graph import builder
from app.graph.node_names import GraphNode as N
from app.graph.state import StateKey as K
from app.llm.dto import Plan, ToolParameters


def plan(instruction):
    candidate = Plan()
    candidate.append_step(N.SQL_GENERATION, ToolParameters(instruction=instruction))
    candidate.append_step(N.REPORT_GENERATION, ToolParameters(summary_and_recommendations="报告"))
    return candidate.model_dump_json()


class ApprovalFlow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ids = {}
        self.calls = []
        self.failures = 0

        async def recall(state):
            return {K.REWRITE_QUERY: "统计", K.TABLE_RELATION: '{"databaseId":"demo"}',
                    K.FEASIBILITY_RESULT: "【需求类型】：《数据分析》"}

        async def generate(state):
            step = Plan.model_validate_json(state[K.PLAN]).get_step(state[K.CURRENT_STEP])
            self.calls.append((state[K.PLAN_VERSION], step.tool_parameters.instruction))
            if self.failures:
                self.failures -= 1
                return {K.SQL_GENERATION_RESULT: "invalid syntax"}
            return {K.SQL_GENERATION_RESULT: "select 1"}

        self.enterContext(patch("app.db.business_db.connect", side_effect=lambda _: closing(sqlite3.connect(":memory:"))))

        async def report(state):
            self.calls.append(("report", len(state[K.PLAN_HISTORY])))
            return {K.REPORT_RESULT: "Done"}

        with patch.multiple(builder, evidence_recall_node=recall, scheme_recall_node=recall,
                            table_relation_node=recall, feasibility_node=recall,
                            sql_generator_node=generate,
                            report_generator_node=report):
            self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=build_app()),
                                          base_url="http://test")
        self.addAsyncCleanup(self.http.aclose)
        self.chat = self.enterContext(patch("app.llm.client.chat"))

    async def post(self, **metadata):
        """发一次请求，返回全部事件。"""
        message = {"messageId": uuid4().hex, "role": "user", "kind": "message", **self.ids,
                   "metadata": {"databaseId": "demo", **metadata},
                   "parts": [{"kind": "text", "text": "统计"}]}
        response = await self.http.post("/a2a/jsonrpc", json={
            "jsonrpc": "2.0", "id": "1", "method": "message/stream", "params": {"message": message}})
        response.raise_for_status()
        frames = [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]
        for frame in frames:
            self.assertNotIn("error", frame)
        return [frame["result"] for frame in frames]

    async def send(self, **metadata):
        review = None
        states = []
        for event in await self.post(**metadata):
            if event.get("taskId"):
                self.ids = {k: event[k] for k in ("taskId", "contextId")}
            if event.get("status"):
                states.append(event["status"]["state"])
            info = event.get("artifact", {}).get("metadata", {}).get("planning", {})
            if "approvalId" in info:
                review = info
        self.assertEqual(states[-1], "input-required" if review else "completed")
        return review

    async def test_replan_reject_replay_and_approve(self):
        self.chat.side_effect = [plan("first"), '{"action":"REPLAN","reason":"缺少明细"}',
                                 plan("second"), plan("revised"), '{"action":"EXECUTE"}']
        first = await self.send()
        self.assertFalse(self.calls)
        second = await self.send(approvalId=first["approvalId"], confirmationApproved=True)
        self.assertEqual(second["completed"], 1)
        self.assertEqual(second["reason"], "缺少明细")
        self.assertEqual(second["version"], 2)
        third = await self.send(approvalId=second["approvalId"], confirmationApproved=False,
                                confirmationFeedback="请改为按年统计")
        self.assertIn("请改为按年统计", self.chat.call_args.args[0])
        self.assertNotEqual(second["approvalId"], third["approvalId"])
        stale = await self.send(approvalId=second["approvalId"], confirmationApproved=True)
        self.assertEqual(stale, third)
        self.assertEqual(self.calls, [(1, "first")])
        await self.send(approvalId=third["approvalId"], confirmationApproved=True)
        self.assertEqual(self.calls, [(1, "first"), (2, "revised"), ("report", 2)])

    async def test_terminate_and_strict_boolean(self):
        self.chat.side_effect = [plan("draft"), plan("new")]
        first = await self.send()
        self.assertEqual(first, await self.send(approvalId=first["approvalId"], confirmationApproved="false"))
        second = await self.send(approvalId=first["approvalId"], confirmationApproved=False)
        await self.send(approvalId=second["approvalId"], confirmationApproved=False, terminateTask=True)
        self.assertFalse(self.calls)

    async def test_bad_replies_are_asked_again(self):
        """计划缺报告步骤、主管回复损坏，都重问一次再继续，不再让整个任务崩掉。"""
        no_report = Plan()
        no_report.append_step(N.SQL_GENERATION, ToolParameters(instruction="first"))
        self.chat.side_effect = [no_report.model_dump_json(), plan("first"),
                                 '{"action":"EXECUTE,"reason":""}', '{"action":"EXECUTE"}']
        with self.assertLogs("app.llm.structured", "WARNING"):
            first = await self.send()
            self.assertIn("最后一步的 tool_to_use 必须是 REPORT_GENERATOR_NODE", self.chat.call_args.args[0])
            await self.send(approvalId=first["approvalId"], confirmationApproved=True)
        self.assertEqual(self.calls, [(1, "first"), ("report", 1)])

    async def test_retry_clears_previous_error(self):
        self.failures = 1
        self.chat.side_effect = [plan("first"), '{"action":"RETRY"}', '{"action":"EXECUTE"}']
        first = await self.send()
        await self.send(approvalId=first["approvalId"], confirmationApproved=True)
        self.assertEqual(self.calls, [(1,"first"), (1,"first"), ("report",1)])

    async def test_retry_limit_requires_approval(self):
        self.failures = 3
        self.chat.side_effect = [plan("first"), *['{"action":"RETRY"}'] * 3, plan("alternative")]
        initial = await self.send()
        change = await self.send(approvalId=initial["approvalId"], confirmationApproved=True)
        self.assertEqual(change["version"], 2)
        self.assertEqual(change["completed"], 0)
        self.assertEqual(self.calls, [(1, "first")] * 3)
        await self.send(approvalId=change["approvalId"], confirmationApproved=False, terminateTask=True)
        self.assertEqual(len(self.calls), 3)

    async def test_follow_up_context_reaches_rewrite_prompt(self):
        async def stop(state):
            return {K.FEASIBILITY_RESULT: "【需求类型】：《需要澄清》"}

        # 这里用真实的证据召回节点，确认上下文一路传到了改写提示词
        with patch.multiple(builder, scheme_recall_node=stop, table_relation_node=stop, feasibility_node=stop):
            self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=build_app()), base_url="http://test")
        self.addAsyncCleanup(self.http.aclose)
        self.enterContext(patch("app.retrieval.vector_store.search_by_text", return_value=[]))
        for metadata, expected in (({"multiTurnContext": "用户: 各地区销售额"}, "用户: 各地区销售额"),
                                   ({}, "【多轮输入】\n(无)\n<最新>用户输入: 统计")):
            with self.subTest(expected):
                self.ids = {}
                self.chat.side_effect = ['{"standalone_query": "查询华北地区的销售额"}']
                await self.send(**metadata)
                self.assertIn(expected, self.chat.call_args.args[0])

    async def test_failure_reports_reason(self):
        for error, expected in ((RuntimeError("没有配置 CHAT_API_KEY" + "。" * 500), "没有配置 CHAT_API_KEY"),
                                (OSError("postgresql://user:secret@host"), "OSError")):
            with self.subTest(expected):
                self.chat.side_effect = error
                status = (await self.post())[-1]["status"]
                self.assertEqual(status["state"], "failed")
                text = status["message"]["parts"][0]["text"]
                self.assertIn(expected, text)
                self.assertNotIn("secret", text)
                self.assertLessEqual(len(text), 300)

    async def test_tampered_instruction_fails_closed(self):
        state = {K.PLAN: plan("different"), K.APPROVED_PLAN: plan("approved"),
                 K.CURRENT_STEP: 0, K.COMPLETED_STEPS: 0}
        with self.assertRaises(ValueError):
            await builder.supervisor_node(state)
        state[K.PLAN] = state[K.APPROVED_PLAN]
        state[K.PENDING_PLAN] = plan("unapproved")
        with self.assertRaises(ValueError):
            await builder.supervisor_node(state)
        self.chat.assert_not_called()
