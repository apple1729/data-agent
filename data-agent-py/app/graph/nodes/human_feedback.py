"""人工审核节点。

这是整张图的**中断点**。图跑到这里之前会停下来（靠 builder 里的
interrupt_before），把计划展示给用户，等回话。

【它读什么】
  用户的回话由执行器注入状态：
    confirmationApproved  → 是否批准（Boolean）
    confirmationFeedback  → 拒绝时的修改意见
  这两个字段来自 A2A 消息的 metadata，前端点"同意/拒绝"时带过来的。

【三种去向】
  批准     → SUPERVISOR（开始干活）
  拒绝     → PLANNER（带反馈重新做计划），返工次数 +1
  返工≥3次 → END（熔断，防止无限来回）

对应 Java 的 HumanFeedbackNode。
"""

from app.graph.node_names import END_ARTIFACT_NAME, GraphNode
from app.graph.state import AgentState, StateKey

# 返工几次就放弃（照抄 Java 的 3 次）
MAX_REPAIR_COUNT = 3


async def human_feedback_node(state: AgentState) -> dict:
    count = state.get(StateKey.REPAIR_COUNT, 1)

    # ---- 熔断：返工太多次就别再折腾了 ----
    if count >= MAX_REPAIR_COUNT:
        print(f"  [HUMAN_FEEDBACK] 返工次数已达上限（{count}），熔断结束")
        return {StateKey.HUMAN_NEXT_NODE: END_ARTIFACT_NAME}

    approved = state.get(StateKey.CONFIRMATION_APPROVED, False)

    # ---- 用户批准 → 去调度 ----
    if approved:
        print("  [HUMAN_FEEDBACK] 用户已批准计划 → 进入主管调度")
        return {StateKey.HUMAN_NEXT_NODE: GraphNode.SUPERVISOR}

    # ---- 用户拒绝 → 带着反馈退回 Planner 重新规划 ----
    feedback = state.get(StateKey.CONFIRMATION_FEEDBACK, "")
    print(f"  [HUMAN_FEEDBACK] 用户拒绝（第 {count} 次）→ 退回重新规划")
    if feedback:
        print(f"      反馈：{feedback[:80]}")
    return {
        StateKey.HUMAN_NEXT_NODE: GraphNode.PLANNER,
        StateKey.REPAIR_COUNT: count + 1,
        StateKey.CONFIRMATION_FEEDBACK: feedback or "Plan rejected by user",
    }
