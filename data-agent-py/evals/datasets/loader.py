"""先检查整套题的边界，再选择本次要使用的分组。"""
import json
from pathlib import Path

from evals.models import Split, Task

DATASETS = Path(__file__).resolve().parent
BIRD = DATASETS.parents[1] / "data" / "bird"


def _normalize(value: str) -> str:
    return " ".join(value.casefold().split())


def load_tasks(directory: Path = DATASETS, *, split: Split | None = None) -> list[Task]:
    if split not in (None, "dev", "test"):
        raise ValueError(f"未知分组 {split}")
    tasks: list[Task] = []
    ids: set[str] = set()
    questions: set[tuple[str, str]] = set()
    bird_ids: set[int] = set()
    groups: dict[tuple[str, str], str] = {}
    for subset in ("dev", "test"):
        path = directory / f"{subset}.jsonl"
        for line_no, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            if not line.strip():
                continue
            try:
                task = Task.model_validate_json(line)
                if task.split != subset:
                    raise ValueError("split 与文件名不一致")
                if task.task_id in ids:
                    raise ValueError("task_id 重复")
                ids.add(task.task_id)
                if task.bird_question_id is not None:
                    if task.bird_question_id in bird_ids:
                        raise ValueError("BIRD 原题重复")
                    bird_ids.add(task.bird_question_id)
                db = task.initial_state.databaseId
                key = db, _normalize(task.question)
                if key in questions:
                    raise ValueError("同库问题重复")
                questions.add(key)
                keys = [("template", task.template_id)]
                if task.reference_sql:
                    keys.append((db, _normalize(task.reference_sql).rstrip(";")))
                for group in keys:
                    if groups.setdefault(group, subset) != subset:
                        raise ValueError("同一模板或同库参考 SQL 不能跨分组")
                tasks.append(task)
            except ValueError as exc:
                raise ValueError(f"{path.name}:{line_no}: {exc}") from exc
    selected = [task for task in tasks if split is None or task.split == split]
    if not selected:
        raise ValueError("当前分组没有可用样本")
    return selected


def check_sources(tasks: list[Task], bird_path: Path = BIRD / "dev.json") -> None:
    """BIRD 样本必须保留原题、原库和原 SQL，不能只复制一个来源编号。"""
    records = json.loads(bird_path.read_text(encoding="utf-8"))
    by_id = {row["question_id"]: row for row in records}
    for task in tasks:
        if task.bird_question_id is None:
            continue
        original = by_id.get(task.bird_question_id)
        if not original or (
            original["question"], original["db_id"], original["SQL"]
        ) != (task.question, task.initial_state.databaseId, task.reference_sql):
            raise ValueError(f"{task.task_id}: 与 BIRD 原题不一致")
