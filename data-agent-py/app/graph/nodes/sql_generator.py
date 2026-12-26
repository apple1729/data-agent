"""SQL 生成节点。

根据"当前计划步骤里的 instruction" + "表结构" + "证据" + "前面步骤的结果"，
让大模型写出 SQL。

【四个容易踩的点】
  1. instruction 要从 step.tool_parameters 里取，不是顶层的同名字段
     （原项目顶层那套字段是死代码，从来不读）
  2. prompt 要当 **user 消息**发。Java 版发的是 system，换个模型服务就可能
     变成顺着提示词往下续写，见 client.chat 的说明
  3. 模型爱把 SQL 包在 ```sql ... ``` 里，前面还可能先说几句话，要剥壳再存
  4. 计划里常写"使用步骤1得到的 account_id"，必须把真实结果一起带上。
     否则模型只能编一个值，查出来的数据看着正常，其实是别人的

【出错时不往上抛】
  出错就写进状态，让下一轮 Supervisor 读到、决定重试还是换路子。
  直接抛异常会让整张图崩掉，用户看到的就是一个失败的任务。

对应 Java 的 SqlGeneratorNode。
"""

import asyncio
import json
import logging
import re

from app.domain.result_set import SqlResultSet
from app.domain.schema import Schema
from app.graph.state import AgentState, StateKey
from app.llm import client, markdown, prompts
from app.llm.dto import Plan

logger = logging.getLogger(__name__)

# 业务库是 SQLite。Java 版这里写的是 "mysql"，模型就会用 YEAR() 这类 SQLite 没有的函数，
# 还会以为整数相除能得到小数，把比例直接算成 0。
DIALECT = "SQLite"

# 前面步骤的结果最多带多少行、每个值最多带多少字
PREVIOUS_ROWS = 20
PREVIOUS_CHARS = 200

# SQL 语句的第一个词。写入类语句也算，它们要原样交给执行节点去拒绝
_VERB = r"(?:select|with|values|explain|insert|update|delete|replace|create|drop|alter|pragma|attach)"
_ANY_VERB = re.compile(_VERB, re.IGNORECASE)
_LINE_STARTS_SQL = re.compile(
    rf"^[ \t]*(?:\([ \t]*)?(?:/\*|{_VERB}\b)", re.IGNORECASE | re.MULTILINE | re.ASCII
)
_FENCE = re.compile(r"`{3,}[ \t]*(?:sqlite|mysql|sql)?", re.IGNORECASE)


async def sql_generator_node(state: AgentState) -> dict:
    current_step = state.get(StateKey.CURRENT_STEP, 1)

    try:
        plan = Plan.model_validate_json(state.get(StateKey.PLAN, "{}"))
        step = plan.get_step(current_step)
        instruction = (step.tool_parameters.instruction or "").strip()
        if not instruction:
            raise ValueError("SQL 生成步骤的 instruction 为空")

        schema = Schema.model_validate_json(
            state.get(StateKey.TABLE_RELATION, "{}")
        )
        prompt = prompts.render(
            "new-sql-generate",
            {
                "dialect": DIALECT,
                "question": state.get(StateKey.REWRITE_QUERY, ""),
                "schema_info": schema.build_scheme_prompt(),
                "evidence": state.get(StateKey.EVIDENCE, ""),
                "execution_description": instruction,
                "previous_results": _previous_results(
                    plan, state.get(StateKey.EXECUTION_OUTPUT) or {}, current_step
                ),
            },
        )

        if error := state.get(StateKey.RETRY_ERROR):
            prompt += f"\n仅修复上次技术错误，保持已批准的目标与口径。错误记录：{error}"
        # 上次重试没改对的话，这次的提示词往往一字不差，温度为 0 只会得到同样的回复，所以最后一次放开温度
        temperature = 1 if state.get(StateKey.RETRY_COUNT, 0) > 1 else 0
        raw = await asyncio.to_thread(client.chat, prompt, temperature)
        sql = _extract_sql(raw)
        if not sql:
            raise ValueError("生成的 SQL 为空")

        print(f"  [SQL_GENERATE] 第 {current_step} 步生成 SQL：")
        for line in sql.splitlines()[:6]:
            print(f"      {line}")

        return {
            StateKey.SQL_GENERATION_RESULT: sql,
            StateKey.EXECUTION_OUTPUT: {f"step_{current_step}": f"[SQL 生成] {sql}"},
        }

    except Exception as exc:  # noqa: BLE001 - 故意兜住所有异常，不让图崩
        logger.exception("[SQL_GENERATE] 生成失败 step=%s", current_step)
        summary = f"SQL_GENERATION 失败: {type(exc).__name__} - {exc}"
        print(f"  [SQL_GENERATE] 失败（不中断流程）：{summary}")

        # 清空旧值，避免下游误用上一轮的 SQL；
        # 同时写两个错误 key（照抄 Java 的设计）：
        #   step_N_error        → Supervisor 做通用失败判定
        #   step_N_sqlgen_error → 单独保留根因，免得被执行阶段的错误覆盖
        return {
            StateKey.SQL_GENERATION_RESULT: "",#结构是空字符串
            StateKey.EXECUTION_OUTPUT: {
                f"step_{current_step}_error": summary,
                f"step_{current_step}_sqlgen_error": summary,
            },
        }


def _previous_results(plan: Plan, output: dict, current_step: int) -> str:
    """把前面各步的真实结果拼成文字，供当前步骤引用。"""
    parts: list[str] = []
    for number in range(1, current_step):
        if result := output.get(f"step_{number}"):
            step = plan.get_step(number).tool_parameters
            parts.append(
                f"第 {number} 步：{step.instruction}\n"
                f"执行的 SQL：{step.sql_query}\n结果：{_brief(result)}"
            )
        if analysis := output.get(f"step_{number}_analysis"):
            parts.append(f"第 {number} 步的分析结论：{analysis}")
    return "\n".join(parts) or "（无）"


def _brief(result: str) -> str:
    """结果集的开头部分。行太多、值太长都会把 prompt 撑爆，截短了就要写明没有列全。"""
    rows = SqlResultSet.model_validate_json(result).data
    shown = [
        {name: value[:PREVIOUS_CHARS] for name, value in row.items()}
        for row in rows[:PREVIOUS_ROWS]
    ]
    text = json.dumps(shown, ensure_ascii=False)
    if shown != rows:
        text += f"\n（没有列全：一共取回 {len(rows)} 行，这里只有前 {len(shown)} 行，过长的值只保留了开头）"
    return text


def _extract_sql(raw: str) -> str:
    """剥掉代码块标记，以及模型写在 SQL 前面的话。

    拿不准就原样返回。那样会报语法错误，然后带着原因重试；
    要是切错了，只剩半条 SQL 也可能跑得通，悄悄查出错误的结果。
    """
    if raw.count("```") > 1:
        text = markdown.extract_raw_text(raw).strip()
    else:
        text = _FENCE.sub("", raw).strip()   # 只有一个标记，分不清是开头还是结尾，去掉就好
    start = _LINE_STARTS_SQL.search(text)
    if start and not _ANY_VERB.search(text, 0, start.start()):
        return text[start.start():].strip()
    return text
