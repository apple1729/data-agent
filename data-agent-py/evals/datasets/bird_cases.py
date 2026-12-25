"""SQL-only cases, kept separate from manually annotated tasks."""
import json
import re

from evals.datasets.loader import DATASETS, check_sources
from evals.models import InitialState, QueryRules, Record, StoppingCriteria


class BirdCase(Record):
    task_id: str
    bird_question_id: int
    initial_state: InitialState
    question: str
    reference_sql: str
    grading_rules: QueryRules
    source: str = "bird"
    category: str = "bird_sql"
    expected_result: None = None
    stopping_criteria: StoppingCriteria = StoppingCriteria(
        timeout_seconds=180, max_supervisor_iterations=12, approval_policy="auto_approve")

    def agent_input(self):
        return {"input": self.question, "databaseId": self.initial_state.databaseId}


def load_bird(split):
    if split not in ("dev", "test"):
        raise ValueError("select dev or test separately")
    cases = []
    for line in (DATASETS / "bird" / f"{split}.jsonl").read_text(encoding="utf8").splitlines():
        q = json.loads(line)
        cases.append(BirdCase(task_id=f"bird_{q['question_id']}", bird_question_id=q["question_id"],
                              initial_state=InitialState(databaseId=q["db_id"]), question=q["question"],
                              reference_sql=q["SQL"], grading_rules=QueryRules(kind="query",
                                  ordered=bool(re.search(r"\border\s+by\b", q["SQL"], re.I)))))
    check_sources(cases)
    return cases
