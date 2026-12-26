"""生成并校验初始计划，等待用户批准后才允许调度。"""

import asyncio

from app.domain.schema import Schema
from app.graph.plans import propose
from app.graph.state import AgentState, StateKey
from app.llm import prompts, structured
from app.llm.dto import Plan


async def planner_node(state: AgentState) -> dict:
    rewrite_query = state.get(StateKey.REWRITE_QUERY, "")
    table_relation = state.get(StateKey.TABLE_RELATION, "")
    evidence = state.get(StateKey.EVIDENCE, "")
    feedback = state.get(StateKey.CONFIRMATION_FEEDBACK, "")

    if not table_relation or not table_relation.strip():
        raise ValueError("读不到 schema，上一个节点（table_relation）可能没跑")
    schema = Schema.model_validate_json(table_relation)

    # semantic_model 是"语义层模型"（指标口径之类），原项目留空没做
    prompt = prompts.render(
        "planner",
        {
            "user_question": rewrite_query,
            "plan_rules": prompts.load("plan-rules"),
            "schema": schema.build_scheme_prompt(),
            "evidence": evidence or "无",
            "semantic_model": "",
            "plan_validation_error": feedback,
            "format": structured.format_hint(Plan),
        },
    )

    return await asyncio.to_thread(
        structured.ask, prompt, lambda reply: propose(structured.parse(reply, Plan), state)
    )
