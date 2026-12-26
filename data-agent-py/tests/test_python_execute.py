"""Python 步骤：代码要能生成出来；失败后，重试时看到的必须是真正的报错。"""
import unittest
from unittest.mock import patch

from app.domain.python_result import PythonExecutionResult
from app.graph.nodes.python_execute import python_execute_node
from app.graph.nodes.python_generator import python_generator_node
from app.graph.nodes.supervisor import _format_errors
from app.graph.state import StateKey as K

IMAGE = "\n\nSandbox image: data-agent-python-sandbox:latest"
CAUSE = "KeyError: 'Enrollment (K-12)'"


class Generation(unittest.IsolatedAsyncioTestCase):
    async def test_code_comes_back_from_the_model(self):
        plan = '{"execution_plan":[{"tool_to_use":"PYTHON_GENERATE_NODE","tool_parameters":{"instruction":"求和"}}]}'
        state = {K.CURRENT_STEP: 1, K.PLAN: plan, K.TABLE_RELATION: '{"databaseId":"demo"}',
                 K.SQL_EXECUTION_RESULT: {"resultSet": {"data": [{"x": "1"}]}}}
        with patch("app.llm.client.chat", autospec=True, return_value="print(1)\n```") as chat:
            update = await python_generator_node(state)
        self.assertEqual(update, {K.PYTHON_GENERATION_RESULT: "print(1)"})
        self.assertIn("求和", chat.call_args.args[0])


class FailureDetail(unittest.IsolatedAsyncioTestCase):
    async def seen_by_supervisor(self, output, error):
        result = PythonExecutionResult(success=False, output=output, error=error)
        state = {K.CURRENT_STEP: 1, K.PYTHON_GENERATION_RESULT: "code",
                 K.SQL_EXECUTION_RESULT: {"resultSet": {"data": [{"x": "1"}]}}}
        with patch("app.sandbox.python_executor.execute", return_value=result):
            update = await python_execute_node(state)
        return _format_errors(update[K.EXECUTION_OUTPUT], 1)

    async def test_real_cause_is_kept(self):
        frames = '  File "/work/script.py", line 12, in run\n' * 60
        for name, output, error, cause in (
            ("printed something first", "loaded 100 rows", CAUSE + IMAGE, CAUSE),
            ("long traceback", "", frames + CAUSE + IMAGE, CAUSE),
            ("both are long", "row\n" * 900, frames + CAUSE + IMAGE, CAUSE),
            ("cause only on stdout", '{"error": "除数为零"}', IMAGE.strip(), "除数为零"),
        ):
            with self.subTest(name):
                text = await self.seen_by_supervisor(output, error)
                self.assertIn(cause, text)
                self.assertNotIn("(truncated)", text)
