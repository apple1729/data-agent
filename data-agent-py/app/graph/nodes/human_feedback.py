"""初始计划及所有变更共用同一个、按候选编号校验的审批入口。"""
from app.graph.node_names import END_ARTIFACT_NAME, GraphNode
from app.graph.state import AgentState, StateKey as K
from app.llm.dto import Plan

MAX_REPAIR_COUNT = 3


async def human_feedback_node(state: AgentState) -> dict:
    pending = state.get(K.PENDING_PLAN)
    if not pending or not state.get(K.APPROVAL_ID) or state.get(K.REVIEW_ID) != state[K.APPROVAL_ID]:
        raise ValueError("审批已过期或没有待审计划")
    consumed = {K.REVIEW_ID: "", K.APPROVAL_ID: ""}
    if state.get(K.TERMINATE):
        return {**consumed, K.PENDING_PLAN: "", K.HUMAN_NEXT_NODE: END_ARTIFACT_NAME}
    if state.get(K.CONFIRMATION_APPROVED) is not True:
        count = state.get(K.REPAIR_COUNT, 0) + 1
        if count > MAX_REPAIR_COUNT:
            raise RuntimeError("已达到本次审批的返工上限")
        target = GraphNode.REPLANNER if state[K.APPROVAL_TYPE] == "change" else GraphNode.PLANNER
        return {**consumed, K.HUMAN_NEXT_NODE: target, K.REPAIR_COUNT: count}

    done = state.get(K.COMPLETED_STEPS, 0)
    if done:
        prefix = Plan.model_validate_json(state[K.PLAN]).execution_plan[:done]
        if Plan.model_validate_json(pending).execution_plan[:done] != prefix:
            raise ValueError("不允许修改已完成的步骤")
    return {
        **consumed, K.PLAN: pending, K.APPROVED_PLAN: pending, K.PENDING_PLAN: "",
        K.PLAN_HISTORY: [*state.get(K.PLAN_HISTORY, []), pending],
        K.PLAN_VERSION: state.get(K.PLAN_VERSION, 0) + 1,
        K.CURRENT_STEP: done, K.COMPLETED_STEPS: done,
        K.RETRY_COUNT: 0, K.REPAIR_COUNT: 0, K.CONFIRMATION_FEEDBACK: "",
        K.HUMAN_NEXT_NODE: GraphNode.SUPERVISOR,
    }
