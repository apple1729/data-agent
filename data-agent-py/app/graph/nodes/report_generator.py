"""报告生成节点。

把前面所有步骤的结果汇总，生成一份面向用户的 Markdown 报告。**流水线终点。**

【两个要点】
  1. 数据来源是累加的 EXECUTION_OUTPUT——正因为它是"累加"而不是"覆盖"，
     这里才能看到所有轮次的结果（这就是那个 merge reducer 存在的意义）
  2. 只取每一步的结果和 Python 分析结论。`_error` / `_sqlgen_error` 这些
     是给 Supervisor 做决策用的，塞进报告里只会干扰用户

【和 Java 的一处差异】
  Java 版是流式输出（返回 Flux，前端能看到打字机效果）。
  Python 这边先做成非流式——一次性生成完整报告再存进状态。
  前端仍然正常显示，只是报告内容一次性出现，不是逐字蹦。
  要打字机效果的话后面可以用 LangGraph 的自定义流，属于锦上添花。

对应 Java 的 ReportGeneratorNode。
"""

import asyncio

from app.graph.state import AgentState, StateKey
from app.llm import client, prompts
from app.llm.dto import Plan

# 给大模型看的 ECharts 图表配置示例（照抄 Java 里的常量）
CLEAN_JSON_EXAMPLE = """{
    "title": { "text": "月度销售额" },
    "tooltip": { "trigger": "axis" },
    "xAxis": { "type": "category", "data": ["1月", "2月"] },
    "yAxis": { "type": "value" },
    "series": [
        { "type": "bar", "data": [120, 200] }
    ]
}"""


async def report_generator_node(state: AgentState) -> dict:
    rewrite_query = state.get(StateKey.REWRITE_QUERY, "")
    plan = Plan.model_validate_json(state.get(StateKey.PLAN, "{}"))
    execution_results = state.get(StateKey.EXECUTION_OUTPUT, {}) or {}
    current_step = state.get(StateKey.CURRENT_STEP, 1)

    # 报告的写作要求由 Supervisor 派单时给出（在 tool_parameters 里）
    try:
        summary = plan.get_step(current_step).tool_parameters.summary_and_recommendations or ""
    except IndexError:
        summary = ""

    prompt = prompts.render(
        "report-generator-plain",
        {
            "user_requirements_and_plan": _build_user_requirements_and_plan(
                rewrite_query, plan
            ),
            "analysis_steps_and_data": _build_analysis_steps_and_data(
                plan, execution_results
            ),
            "summary_and_recommendations": summary,
            "json_example": CLEAN_JSON_EXAMPLE,
            "optimization_section": "",
        },
    )

    try:
        report = (await asyncio.to_thread(client.chat, prompt)).strip()
    except client.ReplyTruncated as exc:
        # 前面的步骤都跑完了，不完整的报告也比没有强，但要让用户看得出来
        report = exc.text.strip()
        if report.count("```") % 2:
            report += "\n```"   # 正好断在代码块里，先补上结尾，下面的提示才显示得出来
        report += "\n\n> 注意：报告超过长度上限，后面的内容被截断了。"

    print(f"  [REPORT_GENERATOR] 汇总 {len(execution_results)} 份结果，报告 {len(report)} 字符")

    return {StateKey.REPORT_RESULT: report}


def _build_user_requirements_and_plan(user_input: str, plan: Plan) -> str:
    """拼"用户要什么 + 计划怎么做"这一段。"""
    parts = [
        "## 用户原始需求\n",
        f"{user_input}\n\n",
        "## 执行计划概述\n",
        f"**思考过程**: {plan.thought_process}\n\n",
        "## 详细执行步骤\n",
    ]
    for index, step in enumerate(plan.execution_plan):
        parts.append(f"### 步骤 {index + 1}: 步骤编号 {step.step}\n")
        parts.append(f"**工具**: {step.tool_to_use}\n")
        parts.append(f"**参数描述**: {step.tool_parameters.instruction}\n")
        parts.append("\n")
    return "".join(parts)


def _build_analysis_steps_and_data(plan: Plan, execution_results: dict) -> str:
    """拼"每步干了什么 + 拿到了什么数据"这一段。"""
    parts = ["## 数据执行结果\n"]

    if not execution_results:
        parts.append("暂无执行结果数据\n")
        return "".join(parts)

    for number, step in enumerate(plan.execution_plan, 1):
        # SQL 步骤的结果在 step_N 里；Python 步骤没有 step_N，结论在 step_N_analysis 里
        result = execution_results.get(f"step_{number}")
        analysis = execution_results.get(f"step_{number}_analysis")
        if not result and not analysis:
            continue

        params = step.tool_parameters
        parts.append(f"### step_{number}\n")
        parts.append(f"**步骤编号**: {step.step}\n")
        parts.append(f"**使用工具**: {step.tool_to_use}\n")
        parts.append(f"**参数描述**: {params.instruction}\n")
        if params.sql_query:
            parts.append(f"**执行SQL**: \n```sql\n{params.sql_query}\n```\n")
        if result:
            parts.append(f"**执行结果**: \n```json\n{result}\n```\n\n")
        if analysis:
            parts.append(f"**Python 分析结果**: {analysis}\n\n")

    return "".join(parts)
