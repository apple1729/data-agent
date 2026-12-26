"""聊天客户端：请求内容、坏回复的重试和重问。不联网。"""
import json
import unittest
from unittest.mock import patch

import httpx
from openai import OpenAI, Timeout

from app import settings
from app.graph import nodes
from app.graph.node_names import GraphNode as N
from app.graph.state import StateKey as K
from app.llm import client, structured
from app.llm.dto import Plan, SupervisorDecision, ToolParameters


def reply(text, finish="stop", thinking=0):
    return {"id": "1", "object": "chat.completion", "created": 1, "model": "m",
            "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2,
                      "completion_tokens_details": {"reasoning_tokens": thinking}}}


# 有的服务出错时也返回 200，只是没有 choices
SERVICE_ERROR = {"id": "1", "object": "chat.completion", "created": 1, "model": "m", "choices": [],
                 "error": {"code": 402, "message": "Insufficient credits"}}
NO_MESSAGE = {**reply(""), "choices": [{"index": 0, "finish_reason": "stop", "message": None}]}


class ChatRequest(unittest.TestCase):
    def serve(self, *replies, url="https://openrouter.ai/api/v1"):
        """用真实的 OpenAI SDK 发请求，只把网络层换掉。返回发出去的请求体列表。"""
        sent, queue = [], list(replies)

        def handle(request):
            sent.append(json.loads(request.content))
            return httpx.Response(200, json=queue.pop(0))

        fake = OpenAI(api_key="test", base_url=url, http_client=httpx.Client(transport=httpx.MockTransport(handle)))
        self.enterContext(patch.object(client, "_client", fake))
        self.enterContext(patch.object(settings, "CHAT_BASE_URL", url))
        return sent

    def test_request_body_for_each_provider(self):
        for url, thinking_off in (
            ("https://api.deepseek.com", {"thinking": {"type": "disabled"}}),
            ("https://api.deepseek.com/v1", {"thinking": {"type": "disabled"}}),
            ("https://openrouter.ai/api/v1", {"reasoning": {"effort": "none"}}),
            ("https://dashscope.aliyuncs.com/compatible-mode/v1", {"enable_thinking": False}),
        ):
            with self.subTest(url):
                sent = self.serve(reply("好"), url=url)
                self.assertEqual(client.chat("问题"), "好")
                self.assertEqual(sent, [{"model": settings.CHAT_MODEL, "max_tokens": settings.CHAT_MAX_TOKENS,
                                         "temperature": 0,
                                         "messages": [{"role": "user", "content": "问题"}], **thinking_off}])

    def test_waits_long_for_the_answer_but_not_for_the_connection(self):
        with patch.object(client, "_client", None), patch.object(settings, "CHAT_API_KEY", "test"):
            self.assertEqual(client._get_client().timeout, Timeout(settings.CHAT_TIMEOUT, connect=5.0))

    def test_unusable_reply_is_retried_once(self):
        for bad in (reply(""), reply(" \n"), reply("半句", finish="length"), SERVICE_ERROR, NO_MESSAGE):
            with self.subTest(bad), self.assertLogs("app.llm.client", "WARNING"):
                sent = self.serve(bad, reply("第二次"))
                self.assertEqual(client.chat("问题"), "第二次")
                self.assertEqual([body["temperature"] for body in sent], [0, 1])

    def test_second_failure_tells_the_real_reason(self):
        for bad, reason in ((reply(""), "空回复"), (SERVICE_ERROR, "Insufficient credits"),
                            (reply("半句", finish="length"), "被截断")):
            with self.subTest(reason), self.assertLogs("app.llm.client", "WARNING"):
                self.serve(bad, bad)
                with self.assertRaisesRegex(RuntimeError, reason):
                    client.chat("问题")

    def test_warns_when_thinking_was_not_turned_off(self):
        self.serve(reply("好", thinking=7))
        with self.assertLogs("app.llm.client", "WARNING") as logs:
            client.chat("问题")
        self.assertIn("思考模式没有关掉", logs.output[0])


class AskAgain(unittest.IsolatedAsyncioTestCase):
    def ask(self, *replies):
        self.chat = self.enterContext(patch("app.llm.client.chat", side_effect=replies))
        return structured.ask("请决策", lambda text: structured.parse(text, SupervisorDecision))

    def test_good_reply_costs_one_call(self):
        self.assertEqual(self.ask('{"action":"EXECUTE"}').action, "EXECUTE")
        self.assertEqual(self.chat.call_count, 1)

    def test_bad_reply_is_sent_back_with_the_reason(self):
        bad = '{"action":"EXECUTE,"reason":""}'   # 评测第 1340 题的真实回复，少一个引号
        with self.assertLogs("app.llm.structured", "WARNING"):
            self.assertEqual(self.ask(bad, '{"action":"EXECUTE"}').action, "EXECUTE")
        second = self.chat.call_args.args[0]
        self.assertTrue(second.startswith("请决策"))
        self.assertIn(bad, second)
        self.assertIn("Invalid JSON", second)

    def test_gives_up_after_the_second_bad_reply(self):
        with self.assertLogs("app.llm.structured", "WARNING"), self.assertRaises(ValueError):
            self.ask("不是 JSON", "还不是 JSON")
        self.assertEqual(self.chat.call_count, 2)

    async def test_every_node_that_parses_a_reply(self):
        def plan(*tools):
            made = Plan()
            for tool in tools:
                made.append_step(tool, ToolParameters(instruction="查询"))
            return made.model_dump_json()

        good, no_report = plan(N.SQL_GENERATION, N.REPORT_GENERATION), plan(N.SQL_GENERATION)
        state = {K.USER_INPUT: "统计", K.REWRITE_QUERY: "统计", K.TABLE_RELATION: '{"databaseId":"demo"}',
                 K.PLAN: good, K.APPROVED_PLAN: good, K.CURRENT_STEP: 1, K.COMPLETED_STEPS: 0,
                 K.REPLAN_REASON: "换个查法", K.EXECUTION_OUTPUT: {"step_1": "{}"}}
        self.enterContext(patch("app.retrieval.vector_store.search_by_text", return_value=[]))
        self.enterContext(patch("app.db.knowledge_repo.find_questions_by_ids", return_value=[]))
        self.enterContext(patch.multiple("app.db.schema_repo", find_foreign_keys_by_database=lambda *_: [],
                                         find_tables_with_columns=lambda *_: [],
                                         find_tables_by_database_and_names=lambda *_: []))
        for node, bad, fine in ((nodes.evidence_recall_node, '{"standalone_query":" "}', '{"standalone_query":"统计"}'),
                                (nodes.table_relation_node, "null", '["loan"]'),
                                (nodes.table_relation_node, '[{"name":"loan"}]', "[]"),
                                (nodes.planner_node, no_report, good),
                                (nodes.replanner_node, no_report, good),
                                (nodes.supervisor_node, "没有 JSON", '{"action":"EXECUTE"}')):
            with self.subTest(node.__name__, bad=bad), self.assertLogs("app.llm.structured", "WARNING"), \
                    patch("app.llm.client.chat", side_effect=[bad, fine]) as chat:
                await node(state)
                self.assertEqual(chat.call_count, 2)

    async def test_last_retry_raises_the_temperature(self):
        state = {K.CURRENT_STEP: 1, K.PLAN: '{"execution_plan":[{"tool_parameters":{"instruction":"求和"}}]}',
                 K.TABLE_RELATION: '{"databaseId":"demo"}', K.RETRY_ERROR: "no such column: x",
                 K.SQL_EXECUTION_RESULT: {"resultSet": {"data": [{"x": "1"}]}}}
        for node in (nodes.sql_generator_node, nodes.python_generator_node):
            with self.subTest(node.__name__), patch("app.llm.client.chat", autospec=True, return_value="1") as chat:
                for retries in range(3):
                    await node({**state, K.RETRY_COUNT: retries})
                self.assertEqual([call.args[1] for call in chat.call_args_list], [0, 0, 1])


if __name__ == "__main__":
    unittest.main()
