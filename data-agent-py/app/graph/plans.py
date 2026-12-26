"""候选计划只在人工审核通过后提交。已完成的前缀由代码保留。"""
from uuid import uuid4

from app.graph.node_names import GraphNode as N
from app.graph.state import AgentState, StateKey as K
from app.llm.dto import Plan


def propose(plan: Plan, state: AgentState, *, change=False) -> dict:
    if not plan.execution_plan:
        raise ValueError("候选计划为空")
    if change:
        current = Plan.model_validate_json(state[K.PLAN])
        plan.execution_plan[:0] = current.execution_plan[:state[K.COMPLETED_STEPS]]
    has_sql = False
    for i, step in enumerate(plan.execution_plan, 1):
        step.step = i
        params = step.tool_parameters
        params.instruction = params.instruction or step.instruction
        params.summary_and_recommendations = params.summary_and_recommendations or step.summary_and_recommendations
        if i > state.get(K.COMPLETED_STEPS, 0):
            params.sql_query = ""
            step.sql_query = ""
        if step.tool_to_use == "REPORT_GENERATE_NODE":
            step.tool_to_use = N.REPORT_GENERATION
        if i == len(plan.execution_plan):
            if step.tool_to_use != N.REPORT_GENERATION:
                raise ValueError(f"最后一步的 tool_to_use 必须是 {N.REPORT_GENERATION}")
            break
        if step.tool_to_use not in (N.SQL_GENERATION, N.PYTHON_GENERATION) or not params.instruction.strip():
            raise ValueError(f"第 {i} 步的 tool_to_use 只能是 {N.SQL_GENERATION} 或 {N.PYTHON_GENERATION}，"
                             "并且必须写 tool_parameters.instruction")
        if step.tool_to_use == N.PYTHON_GENERATION and not has_sql:
            raise ValueError("Python 分析需要前置 SQL")
        has_sql = True
    return {
        K.PENDING_PLAN: plan.model_dump_json(),
        K.APPROVAL_ID: uuid4().hex,
        K.APPROVAL_TYPE: "change" if change else "initial",
        K.CONFIRMATION_APPROVED: False,
        K.REVIEW_ID: "",
        K.TERMINATE: False,
    }
