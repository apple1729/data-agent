"""动态评估执行结果。调度器只能按批准顺序派单、原步重试或申请改计划。"""
import asyncio
import json

from app.graph.node_names import GraphNode
from app.graph.state import AgentState, StateKey as K
from app.llm import structured
from app.llm.dto import Plan, SupervisorDecision

MAX_ITERATIONS = 12
MAX_RETRIES = 2

_ERROR_SUFFIXES = (
    "_error",
    "_sqlgen_error",
    "_sqlexec_error",
    "_sqlexec_skipped",
    "_pygen_error",
    "_pyexec_error",
    "_pyexec_skipped",
    "_pyanalyze_error",
    "_pyanalyze_skipped",
)


async def supervisor_node(state: AgentState) -> dict:
    if state.get(K.PENDING_PLAN) or not state.get(K.APPROVED_PLAN):
        raise ValueError("未批准的计划不能派单")
    iteration = state.get(K.SUPERVISOR_ITERATION, 0)
    if iteration >= MAX_ITERATIONS:
        raise RuntimeError("主管调度轮次超限")
    approved = Plan.model_validate_json(state[K.APPROVED_PLAN])
    plan = Plan.model_validate_json(state[K.PLAN])
    current = state[K.CURRENT_STEP]
    done = state[K.COMPLETED_STEPS]
    output = state.get(K.EXECUTION_OUTPUT, {})
    # SQL 执行器会回填 sql_query，这是执行记录，不属于审批指令。
    exclude = {"execution_plan": {"__all__": {"tool_parameters": {"sql_query"}}}}
    if current not in (done, done + 1) or plan.model_dump(exclude=exclude) != approved.model_dump(exclude=exclude):
        raise ValueError("执行进度或未完成步骤与批准计划不一致")

    retries = state.get(K.RETRY_COUNT, 0)
    decision = SupervisorDecision(action="EXECUTE")
    if current > done:
        errors = _format_errors(output, current)
        if not errors:
            done = current
            retries = 0
        trace = _build_agent_trace(state, plan.execution_plan[:current])
        decision = await asyncio.to_thread(
            _decide_next_step, state[K.REWRITE_QUERY], state[K.APPROVED_PLAN], done, trace
        )
        if errors and (decision.action != "RETRY" or retries >= MAX_RETRIES):
            decision = SupervisorDecision(action="REPLAN", reason=decision.reason or errors)
        elif errors:
            retries += 1
        elif decision.action == "RETRY":
            decision = SupervisorDecision(action="REPLAN", reason="申请重做已完成的步骤")

    update = {K.SUPERVISOR_ITERATION: iteration + 1, K.COMPLETED_STEPS: done}
    if decision.action == "REPLAN":
        return {**update, K.NEXT_NODE: GraphNode.REPLANNER,
                K.REPLAN_REASON: decision.reason or "当前计划需要调整"}

    number = done + 1
    step = approved.get_step(number)
    if step.tool_to_use == GraphNode.PYTHON_GENERATION and not state.get(K.SQL_EXECUTION_RESULT):
        raise ValueError("缺少已完成的 SQL 结果")
    # 清理同一位置上次失败的标记，保留其他步骤的结果。
    stale = {k: None for k in output if k == f"step_{number}" or k.startswith(f"step_{number}_")}
    return {
        **update, K.NEXT_NODE: step.tool_to_use, K.CURRENT_STEP: number,
        K.EXECUTION_OUTPUT: stale, K.RETRY_COUNT: retries,
        K.RETRY_ERROR: _format_errors(output, number) if retries else "",
        **({K.PYTHON_EXECUTION_RESULT: None} if step.tool_to_use == GraphNode.PYTHON_GENERATION else {}),
    }


def _decide_next_step(question, plan, done, trace):
    prompt = f"""你是数据分析主管。只判断下一步动作，不得直接改写已批准的工具或指令。
用户问题：{question}
已批准计划：{plan}
已完成前 {done} 步。执行记录：{trace}
正常时 EXECUTE，按原计划执行下一步。空结果可以是正常结果。
只有当前步骤发生技术错误时才可 RETRY，保持原目标。
必须变更工具、参数、顺序或增删任务时选 REPLAN，并用 reason 简要说明需要调整的原因，等待用户批准。
{structured.format_hint(SupervisorDecision)}"""
    return structured.ask(prompt, lambda reply: structured.parse(reply, SupervisorDecision))


def _build_agent_trace(state: AgentState, history) -> str:
    if not history:
        return "（暂无历史，这是第一轮决策）"

    output = state.get(K.EXECUTION_OUTPUT, {}) or {}
    lines: list[str] = []

    for index, step in enumerate(history):
        step_no = index + 1
        line = f"第{step_no}步 -> 工具[{step.tool_to_use}]"
        instruction = step.tool_parameters.instruction
        if instruction:
            line += f" | 指令: {instruction}"
        line += _format_errors(output, step_no)
        lines.append(line + "\n")

    # 最后一步是否失败——失败了就不展示"最近产出"，
    # 免得把上一轮遗留的旧结果当成本轮的成果，误导大模型
    last_step_no = len(history)
    last_step = history[-1]
    last_failed = any(
        f"step_{last_step_no}{suffix}" in output for suffix in _ERROR_SUFFIXES
    )
    show_sql = not (last_failed and last_step.tool_to_use == GraphNode.SQL_GENERATION)
    show_python = not (
        last_failed and last_step.tool_to_use == GraphNode.PYTHON_GENERATION
    )

    if show_sql:
        sql = state.get(K.SQL_GENERATION_RESULT) or ""
        if sql.strip():
            lines.append(f"[最近 SQL 生成]: {_truncate(sql, 500)}\n")
        sql_result = state.get(K.SQL_EXECUTION_RESULT)
        if sql_result is not None:
            lines.append(
                f"[最近 SQL 执行结果]: {_truncate(_to_text(sql_result), 800)}\n"
            )

    if show_python:
        code = state.get(K.PYTHON_GENERATION_RESULT) or ""
        if code.strip():
            lines.append(f"[最近 Python 代码]: {_truncate(code, 400)}\n")
        py_result = state.get(K.PYTHON_EXECUTION_RESULT)
        if py_result is not None:
            lines.append(
                f"[最近 Python 执行结果]: {_truncate(_to_text(py_result), 800)}\n"
            )

    return "".join(lines)


def _format_errors(output: dict, step_no: int) -> str:
    """把某一步的各种失败标记拼成一句提示。

    优先展示"阶段化错误"（是生成失败了、还是执行失败了），
    最后才回退到通用的 step_N_error——因为通用那个容易被后续节点覆盖，
    大模型就看不到真正的根因了。
    """
    stage_errors = (
        ("_sqlgen_error", "❌ SQL 生成失败", 500),
        ("_sqlexec_error", "❌ SQL 执行失败", 500),
        ("_sqlexec_skipped", "⏭ SQL 执行跳过", 200),
        ("_pygen_error", "❌ Python 生成失败", 500),
        ("_pyexec_error", "❌ Python 执行失败", 600),
        ("_pyexec_skipped", "⏭ Python 执行跳过", 200),
        ("_pyanalyze_error", "❌ Python 分析失败", 500),
        ("_pyanalyze_skipped", "⏭ Python 分析跳过", 200),
    )
    text = ""
    found_stage_error = False
    for suffix, label, limit in stage_errors:
        value = output.get(f"step_{step_no}{suffix}")
        if value:
            text += f" | {label}: {_truncate(str(value), limit)}"
            found_stage_error = True

    if not found_stage_error:
        generic = output.get(f"step_{step_no}_error")
        if generic:
            text += f" | ❌ 失败: {_truncate(str(generic), 600)}"
    return text


def _to_text(value) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def _truncate(text: str, limit: int) -> str:
    if text is None:
        return ""
    return text if len(text) <= limit else text[:limit] + "...(truncated)"
