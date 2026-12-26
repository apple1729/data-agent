"""A2A 执行器：收到消息后干什么。

这是整个 A2A 层唯一有业务逻辑的地方，对应 Java 版的 GraphAgentExecutor。

【阶段 2 的变化】
  之前：一个写死的 for 循环，按顺序发假产物。
  现在：真跑 LangGraph 的图，把每个节点的输出转发出去。

  节点的内部逻辑目前还是假的（阶段 3 才填），但**图的执行是真的**——
  分支、循环、状态传递全都在真跑。
"""

import asyncio
from weakref import WeakValueDictionary

import json
import logging

from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from a2a.types import Part, Task, TaskState, TaskStatus
from a2a.utils.errors import UnsupportedOperationError
from google.protobuf import json_format

from app.graph.builder import compile_graph
from app.graph.node_names import END_ARTIFACT_NAME, GraphNode
from app.graph.state import StateKey

logger = logging.getLogger(__name__)


# 前端靠 metadata.outputType 区分卡片是「进行中」还是「已完成」：
#   GRAPH_NODE_STREAMING → 进行中（卡片会持续追加内容）
#   GRAPH_NODE_FINISHED  → 已完成
# 这两个取值不能改，前端 WorkspacePage.vue 里写死了。
OUTPUT_STREAMING = "GRAPH_NODE_STREAMING"
OUTPUT_FINISHED = "GRAPH_NODE_FINISHED"


class GraphAgentExecutor(AgentExecutor):

    def __init__(self) -> None:
        # 图编译一次就够，不用每个请求都编。
        # 阶段 5 加检查点后这里要改成带 checkpointer 的编译。
        self.graph = compile_graph()
        self._locks = WeakValueDictionary()

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        async with self._locks.setdefault(context.task_id, asyncio.Lock()):
            await self._execute(context, event_queue)

    async def _execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        # ---- 0) 先判断这是"新任务"还是"人工审核后续跑" ----
        # 判断依据：current_task 有没有值。
        #   没有 → 新请求，从零开始跑图
        #   有   → 用户点了同意/拒绝又发了一次，带着同一个 task_id 回来，
        #          这时要从上次的断点接着跑
        is_resume = context.current_task is not None

        # ---- 1) 新任务：先建 Task 并塞进事件队列 ----
        # 这个版本的框架规定：执行器必须先把 Task 事件放进队列，
        # 之后才允许发状态更新和产物，否则队列直接报错拒绝。
        if not is_resume:
            await event_queue.enqueue_event(
                Task(
                    id=context.task_id,
                    context_id=context.context_id,
                    status=TaskStatus(state=TaskState.TASK_STATE_SUBMITTED),
                    history=[context.message],
                )
            )

        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        await updater.submit()      # 告诉客户端：收到了
        await updater.start_work()  # 告诉客户端：开始干了

        # ---- 2) 取输入和元数据 ----
        user_input = context.get_user_input()
        # ★ 注意：要读 context.message.metadata（消息级），不是 context.metadata（请求级）。
        #   A2A 协议里 metadata 有两处：
        #     params.metadata          → 整个请求的元数据（这里是空的）
        #     params.message.metadata  → 这条消息自己的元数据（databaseId 在这里）
        #   前端把 databaseId 放在了 message 里，Java 版读的也是 message.getMetadata()。
        message = context.message
        metadata = _metadata_to_dict(message.metadata if message else None)
        database_id = metadata.get("databaseId", "")
        logger.info(
            "收到请求 input=%r databaseId=%r task_id=%s resume=%s",
            user_input,
            database_id,
            context.task_id,
            is_resume,
        )

        # 图的检查点用 task_id 当 thread_id——
        # 这样"同一个任务"的多次请求都能找到同一份状态。
        config = {"configurable": {"thread_id": context.task_id}}

        try:
            if is_resume:
                # ---- 续跑：先把用户的确认结果注入状态，再从断点继续 ----
                snapshot = await self.graph.aget_state(config)
                if snapshot.next != (GraphNode.HUMAN_FEEDBACK,):
                    raise ValueError("任务未处于计划审批阶段")
                approved = metadata.get("confirmationApproved")
                review_id = metadata.get("approvalId")
                if (type(approved) is not bool or not review_id
                        or review_id != snapshot.values.get(StateKey.APPROVAL_ID)):
                    # 旧审批请求不能替另一份计划做决定，重新展示最新候选。
                    await _publish(updater, snapshot.values)
                    await updater.requires_input()
                    return
                await self.graph.aupdate_state(config, {
                    StateKey.REVIEW_ID: review_id,
                    StateKey.CONFIRMATION_APPROVED: approved,
                    StateKey.CONFIRMATION_FEEDBACK: str(metadata.get("confirmationFeedback") or ""),
                    StateKey.TERMINATE: metadata.get("terminateTask") is True,
                })
                stream_input = None
            else:
                stream_input = {
                    StateKey.USER_INPUT: user_input,
                    StateKey.DATABASE_ID: database_id,
                    # 前端把最近几轮问答放在这里，"那华北呢？"这类追问靠它补全
                    StateKey.MULTI_TURN_CONTEXT: str(metadata.get("multiTurnContext") or "(无)"),
                }

            # ---- 3) 跑图，每跑完一个节点就往外发一条产物 ----
            # stream_mode="updates" 的返回形状：{节点名: 这个节点写入的字段}
            # 图被 interrupt_before 拦住时，这个循环会正常结束（不是异常）。
            values = dict(snapshot.values) if is_resume else {}
            async for chunk in self.graph.astream(
                stream_input, config=config, stream_mode="updates"
            ):
                for node_name, update in chunk.items():
                    # 图被中断时，流里会多出一个名叫 "__interrupt__" 的条目。
                    # 它不是真节点，前端也不认识这个名字——发出去只会在
                    # 卡片列表里塞一条垃圾。跳过它。
                    if node_name == "__interrupt__":
                        continue
                    values.update(update or {})
                    if node_name in (GraphNode.PLANNER, GraphNode.REPLANNER):
                        await _publish(updater, values)
                        continue
                    meta = {"outputType": OUTPUT_FINISHED}
                    if node_name == GraphNode.SUPERVISOR:
                        meta["planning"] = {key: values.get(key) for key in (
                            StateKey.PLAN, StateKey.PLAN_VERSION, StateKey.CURRENT_STEP,
                            StateKey.NEXT_NODE, StateKey.COMPLETED_STEPS, StateKey.RETRY_COUNT)}
                    if node_name == GraphNode.HUMAN_FEEDBACK:
                        update = {StateKey.HUMAN_NEXT_NODE: update[StateKey.HUMAN_NEXT_NODE],
                                  StateKey.CONFIRMATION_APPROVED: approved,
                                  StateKey.CONFIRMATION_FEEDBACK: metadata.get("confirmationFeedback", "")}
                        meta["planning"] = update
                    await updater.add_artifact(
                        parts=[Part(text=_node_output_text(node_name, update))],
                        name=node_name, metadata=meta,
                    )
        except Exception as exc:
            # 图里任何一个节点抛异常，都要让客户端知道（否则前端会一直转圈）
            logger.exception("图执行失败")
            # 注意方法名是 failed() 不是 fail()，SDK 里的命名不太常规
            await updater.failed(
                updater.new_agent_message([Part(text=_failure_reason(exc))])
            )
            return

        # ---- 4) 判断是"跑完了"还是"停下来等人" ----
        # snapshot.next 里是"下一步要执行的节点"：
        #   非空 → 图被中断了，正停在人工审核前面等人
        #   空   → 图真的跑完了
        snapshot = await self.graph.aget_state(config)
        if snapshot.next:
            print(f"  [executor] 图停在 {snapshot.next}，等待用户确认")
            # 发 input-required —— 前端收到这个就会弹出确认框
            await updater.requires_input()
            return

        # ---- 5) 真的跑完了：发结束信号 ----
        # 前端认这个约定：收到 name == "__END__" 的产物就把所有卡片收尾。
        await updater.add_artifact(
            parts=[Part(text="")],
            name=END_ARTIFACT_NAME,
        )
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        # Java 版这里也是空实现，阶段 0 先照旧
        logger.warning("cancel 尚未实现")
        raise UnsupportedOperationError()


def _failure_reason(exc: Exception) -> str:
    """给用户看的失败原因。

    ValueError / RuntimeError 是项目自己抛的，原话就能说明问题。
    其余异常（数据库、网络、SDK）的原文可能带连接信息，只给类型。
    """
    if isinstance(exc, (ValueError, RuntimeError)) and str(exc):
        return str(exc)[:300]
    return f"服务内部错误（{type(exc).__name__}），详见后端日志"


def _summarize(update: dict | None) -> str:
    """把节点写回状态的内容压成一段可读文本，作为卡片上显示的内容。

    阶段 3 各节点会有自己的展示格式，那时候这个方法基本就用不上了。
    """
    if not update:
        return "（无输出）"
    lines = []
    for key, value in update.items():
        # default=str 不能省：节点返回值里常有 UUID、datetime 这类
        # json 不认识的类型（比如向量检索结果里的 id 就是 UUID 对象），
        # 不加会直接抛 TypeError，而且报错信息不会告诉你是哪个字段。
        text = (
            value
            if isinstance(value, str)
            else json.dumps(value, ensure_ascii=False, default=str)
        )
        if len(text) > 200:
            text = text[:200] + "…"
        lines.append(f"{key}: {text}")
    return "\n".join(lines)


def _node_output_text(node_name: str, update: dict | None) -> str:
    """节点级 UI 文本；报告是最终交付物，不能截断。"""
    if node_name == GraphNode.REPORT_GENERATION and update:
        report = update.get(StateKey.REPORT_RESULT)
        if report:
            return str(report)
    return _summarize(update)


def _metadata_to_dict(metadata) -> dict:
    """把 A2A 消息的 metadata 转成普通 Python 字典。

    【为什么需要这个转换】
      它看起来像字典，其实**不是**——是 protobuf 的 Struct 对象，
      没有 `.get()` 方法。直接写 metadata.get("x") 会报
      `AttributeError: get`，报错信息只有两个字，很难看出原因。
      SDK 内部也是用 MessageToDict 转的，这里照做。
    """
    if not metadata:
        return {}
    if isinstance(metadata, dict):
        return metadata
    try:
        return json_format.MessageToDict(metadata)
    except Exception:  # noqa: BLE001
        logger.warning("无法解析消息的 metadata（类型 %s）", type(metadata).__name__)
        return {}

async def _publish(updater, values):
    """审批内容单独传输，避免普通节点摘要的 200 字截断。"""
    change = values[StateKey.APPROVAL_TYPE] == "change"
    plan = values[StateKey.PENDING_PLAN]
    data = {StateKey.PLAN: plan, "approvalId": values[StateKey.APPROVAL_ID],
            "version": values.get(StateKey.PLAN_VERSION, 0) + 1,
            "completed": values.get(StateKey.COMPLETED_STEPS, 0),
            "reason": values.get(StateKey.REPLAN_REASON, ""),
            "previous": values.get(StateKey.APPROVED_PLAN, "")}
    await updater.add_artifact(
        name=GraphNode.REPLANNER if change else GraphNode.PLANNER,
        parts=[Part(text=plan)], metadata={"outputType": OUTPUT_FINISHED, "planning": data},
    )
