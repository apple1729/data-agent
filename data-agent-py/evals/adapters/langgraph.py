"""Run one isolated graph thread. Only the question and database go into the graph."""
from contextlib import ExitStack
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from evals.graders.sql import readonly
from evals.tracing.recorder import Recorder


def offline_graph(stack, inputs):
    """Exercise real graph routing, approval and SQLite with scripted model replies."""
    from app.graph import builder
    from app.graph.state import StateKey as K
    from app.graph.node_names import GraphNode as N
    from app.llm.dto import Plan, ToolParameters

    db, question = inputs["databaseId"], inputs["input"]

    async def recall(state):
        return {K.REWRITE_QUERY: question, K.TABLE_RELATION: '{"databaseId":"' + db + '"}'}

    # Fixtures only, independent of the answer key. Deliberately wrong fallback.
    sql = "SELECT 1"
    if db == "student_club":
        sql = ("SELECT count(*) FROM member WHERE link_to_major IN "
               "(SELECT major_id FROM major WHERE college='College of Engineering')")
    elif db == "california_schools":
        sql = "SELECT County, count(CDSCode) FROM schools GROUP BY County ORDER BY 2 DESC,1 LIMIT 3"
    elif db == "formula_1" and "2018" in question:
        sql = "SELECT name FROM races WHERE year=2018 ORDER BY 1"
    plan = Plan()
    plan.append_step(N.SQL_GENERATION, ToolParameters(instruction=question))
    plan.append_step(N.REPORT_GENERATION, ToolParameters(summary_and_recommendations="汇总"))
    replies = ["【需求类型】：《数据分析》", plan.model_dump_json(), sql,
               '{"action":"EXECUTE"}', "Mock 报告，仅验证流程"]
    if "最好" in question:
        replies = ["【需求类型】：《需要澄清》 请指定评价指标。"]
    stack.enter_context(patch("app.llm.client.chat",
                              side_effect=[*replies, RuntimeError("no scripted replies left")]))
    stack.enter_context(patch("app.retrieval.embeddings.embed_texts",
                              side_effect=RuntimeError("offline embeddings disabled")))
    with patch.multiple(builder, evidence_recall_node=recall, scheme_recall_node=recall,
                        table_relation_node=recall):
        return builder.compile_graph()


async def execute(inputs, path, mode, policy, iterations, file):
    with ExitStack() as stack:
        if mode == "live":
            from evals.environment.agent import compile_eval_graph
            graph = compile_eval_graph()
        elif mode == "mock":
            graph = offline_graph(stack, inputs)
        else:
            raise ValueError(mode)
        from app.graph.node_names import GraphNode as N
        from app.graph.state import StateKey as K

        def connect(db):
            if db != inputs["databaseId"]:
                raise ValueError("unexpected database")
            return readonly(path)

        stack.enter_context(patch("app.db.business_db.connect", connect))
        config = {"configurable": {"thread_id": uuid4().hex}, "recursion_limit": 80}
        trace = Recorder(file)
        if mode == "live":
            from evals.tracing.usage import capture_names, observe
            observe(stack, trace)
        payload = inputs
        seen = set()
        status = "completed"
        try:
            while True:
                async for mode_name, chunk in graph.astream(
                        payload, config=config, stream_mode=["tasks", "updates"]):
                    trace.event(mode_name, chunk)
                    if mode_name == "updates" and N.SUPERVISOR in chunk:
                        if chunk[N.SUPERVISOR].get(K.SUPERVISOR_ITERATION, 0) > iterations:
                            raise RuntimeError("supervisor iteration limit")
                state = await graph.aget_state(config)
                values = state.values
                if not state.next:
                    break
                token = values.get(K.APPROVAL_ID)
                if state.next != (N.HUMAN_FEEDBACK,) or not token or token in seen or len(seen) >= 6:
                    raise RuntimeError("unexpected interrupt or duplicate review")
                if policy != "auto_approve":
                    status = "unexpected_approval"
                    break
                seen.add(token)
                trace.emit("simulated_approval", approval_id=token, version=values.get(K.PLAN_VERSION,0)+1)
                await graph.aupdate_state(config, {K.REVIEW_ID: token, K.CONFIRMATION_APPROVED: True,
                                                   K.CONFIRMATION_FEEDBACK: ""})
                payload = None
        except Exception as exc:
            trace.emit("exception", error_type=type(exc).__name__)
            raise
        elapsed = round((perf_counter()-trace.started)*1000, 2)
        if mode == "live":
            try:
                capture_names(values, inputs["databaseId"], trace)
            except Exception as exc:
                trace.emit("retrieval_capture_error", error_type=type(exc).__name__)
        return dict(status=status, thread_id=config["configurable"]["thread_id"],
                    duration_ms=elapsed,
                    sql_attempts=trace.attempts, approvals=len(seen),
                    report=values.get(K.REPORT_RESULT), feasibility=values.get(K.FEASIBILITY_RESULT),
                    input_tokens=None, output_tokens=None, cost=None)
