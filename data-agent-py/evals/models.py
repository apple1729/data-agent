"""评测题的四元组。整个 Task 只供评测器使用。"""
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Name = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Split = Literal["dev", "test"]
Cell = int | float | str | None


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class InitialState(Record):
    databaseId: Name


class StoppingCriteria(Record):
    timeout_seconds: int = Field(gt=0)
    max_supervisor_iterations: int = Field(gt=0, le=12)
    approval_policy: Literal["auto_approve", "no_approval_expected"]


class QueryRules(Record):
    kind: Literal["query"]
    ordered: bool
    require_report: bool = True
    absolute_tolerance: float = Field(default=1e-8, ge=0)
    relative_tolerance: float = Field(default=1e-6, ge=0)


class ClarificationRules(Record):
    kind: Literal["clarification"]
    missing_information: Text
    forbidden_tools: list[Literal["sql", "python"]] = Field(min_length=1)


class Task(Record):
    task_id: Name
    split: Split
    template_id: Name
    category: Name
    difficulty: Literal["easy", "medium", "hard"]
    source: Literal["bird", "custom"]
    bird_question_id: int | None = Field(default=None, ge=0)
    question: Text
    initial_state: InitialState
    stopping_criteria: StoppingCriteria
    expected_tables: list[Text] = Field(default_factory=list)
    expected_columns: list[Text] = Field(default_factory=list)
    reference_sql: Text | None = None
    expected_result: list[list[Cell]] | None = None
    grading_rules: QueryRules | ClarificationRules = Field(discriminator="kind")

    @model_validator(mode="after")
    def validate_task(self) -> Self:
        if (self.source == "bird") != (self.bird_question_id is not None):
            raise ValueError("BIRD 样本必须且仅能由 bird_question_id 关联原题")
        if isinstance(self.grading_rules, QueryRules):
            if not self.reference_sql or self.expected_result is None or not self.expected_tables:
                raise ValueError("查询必须提供表、参考 SQL 和预期行，空结果用 []")
            if self.stopping_criteria.approval_policy != "auto_approve":
                raise ValueError("本批查询题需要自动批准")
            widths = {len(row) for row in self.expected_result}
            if 0 in widths or len(widths) > 1:
                raise ValueError("参考结果每行必须有相同的非零列数")
        else:
            if self.reference_sql is not None or self.expected_result is not None:
                raise ValueError("澄清题不应携带 SQL 答案")
            if self.stopping_criteria.approval_policy != "no_approval_expected":
                raise ValueError("澄清题应在审批之前停止")
        for column in self.expected_columns:
            table, _, name = column.partition(".")
            if table not in self.expected_tables or not name:
                raise ValueError(f"字段必须使用已标注的 表.字段 形式: {column}")
        return self

    def agent_input(self) -> dict[str, str]:
        """显式白名单，对齐 GraphAgentExecutor.execute 的首次请求。"""
        return {"input": self.question, "databaseId": self.initial_state.databaseId}
