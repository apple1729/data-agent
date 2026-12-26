"""仅提出剩余步骤，禁止在此节点提交计划或派发任务。"""
import asyncio

from app.domain.schema import Schema
from app.graph.plans import propose
from app.graph.state import AgentState, StateKey as K
from app.llm import prompts, structured
from app.llm.dto import Plan


async def replanner_node(state: AgentState) -> dict:
    count = state.get(K.REPLAN_COUNT, 0)
    if count >= 5:
        raise RuntimeError("已达到本任务的重规划上限")
    prompt = prompts.render("replanner", {
        "question": state[K.REWRITE_QUERY],
        "schema": Schema.model_validate_json(state[K.TABLE_RELATION]).build_scheme_prompt(),
        "plan": state[K.PLAN],
        "completed": state[K.COMPLETED_STEPS],
        "next_step": state[K.COMPLETED_STEPS] + 1,
        "reason": state[K.REPLAN_REASON],
        "plan_rules": prompts.load("plan-rules"),
        "previous": state.get(K.PENDING_PLAN) or "无",
        "feedback": state.get(K.CONFIRMATION_FEEDBACK, ""),
        "results": str(state.get(K.EXECUTION_OUTPUT, {}))[-3000:],
        "format": structured.format_hint(Plan),
    })
    candidate = await asyncio.to_thread(
        structured.ask, prompt,
        lambda reply: propose(structured.parse(reply, Plan), state, change=True),
    )
    return {**candidate, K.REPLAN_COUNT: count + 1}
