为用户生成待审批的修订计划。只输出尚未完成的步骤，系统会自动保留已完成的前缀。
问题：{question}
表结构：{schema}
当前执行计划：{plan}
前 {completed} 步已经完成，不得重复。仅调整剩余部分。
你输出的第一步是整个计划的第 {next_step} 步，指令里引用其他步骤的结果时按这个编号写。
执行摘要：{results}
调整原因：{reason}
被拒绝的候选计划：{previous}
用户反馈：{feedback}
保留用户需求，优先落实反馈。每步 tool_to_use 限定为 SQL_GENERATE_NODE、PYTHON_GENERATE_NODE、REPORT_GENERATOR_NODE。
SQL 和 Python 步骤必须写 tool_parameters.instruction，Python 需要已有 SQL 结果。
最后一步必须是 REPORT_GENERATOR_NODE，填写 tool_parameters.summary_and_recommendations。

安排剩余步骤时遵守以下规则：
{plan_rules}
只返回符合以下结构的 JSON：
{format}
