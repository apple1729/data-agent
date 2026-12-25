"""这些测试使用临时数据库，不需要 PostgreSQL、模型服务或本地 BIRD 大文件。"""
import json
import sqlite3
from contextlib import closing

import pytest
from pydantic import ValidationError

from evals.datasets.loader import check_sources, load_tasks
from evals.environment.snapshot import snapshot, verify_reference
from evals.models import Task


@pytest.fixture
def example():
    return load_tasks(split="dev")[0].model_dump()


def test_catalog_and_agent_boundary():
    tasks = load_tasks()
    check_sources(tasks)
    assert {task.split for task in tasks} == {"dev", "test"}
    for task in tasks:
        assert task.agent_input() == {
            "input": task.question,
            "databaseId": task.initial_state.databaseId,
        }
    assert any(t.expected_result == [] for t in tasks)
    assert any(t.expected_result is None and t.grading_rules.kind == "clarification" for t in tasks)


def test_forbid_hidden_fields_in_initial_state(example):
    example["initial_state"]["reference_sql"] = "SELECT 42"
    with pytest.raises(ValidationError, match="extra_forbidden"):
        Task.model_validate(example)


@pytest.mark.parametrize("invalid", [None, [[]], [[1], [1, 2]]])
def test_empty_rows_are_distinct_from_missing_or_invalid_rows(example, invalid):
    example["expected_result"] = invalid
    with pytest.raises(ValidationError):
        Task.model_validate(example)


@pytest.mark.parametrize("change, reason", [
    ({"task_id": "school_agg_001"}, "task_id 重复"),
    ({"question": "  " + load_tasks(split="dev")[0].question}, "同库问题重复"),
    ({"template_id": "county_count_ranking"}, "不能跨分组"),
    ({"reference_sql": load_tasks(split="dev")[0].reference_sql}, "不能跨分组"),
    ({"split": "dev"}, "split 与文件名不一致"),
])
def test_check_all_splits_before_filtering(tmp_path, example, change, reason):
    other = dict(example, split="test", task_id="other", template_id="different",
                 question="another question", reference_sql="SELECT 1")
    other.update(change)
    for name, task in [("dev", example), ("test", other)]:
        (tmp_path / f"{name}.jsonl").write_text(json.dumps(task), encoding="utf-8")
    with pytest.raises(ValueError, match=reason):
        load_tasks(tmp_path, split="dev")


def test_bird_source_mismatch():
    task = next(t for t in load_tasks(split="dev") if t.source == "bird")
    with pytest.raises(ValueError, match="原题不一致"):
        check_sources([task.model_copy(update={"reference_sql": "SELECT 1"})])


@pytest.fixture
def database(tmp_path):
    folder = tmp_path / "california_schools"
    folder.mkdir()
    original = folder / "california_schools.sqlite"
    with closing(sqlite3.connect(original)) as db:
        db.execute("CREATE TABLE schools (County TEXT)")
        db.executemany("INSERT INTO schools VALUES (?)", [("A",), ("A",), ("B",)])
        db.commit()
    before = original.read_bytes()
    with snapshot("california_schools", tmp_path) as db:
        yield db
    assert original.read_bytes() == before


def test_reference_and_wrong_answer(database, example):
    task = Task.model_validate(example)
    with pytest.raises(ValueError, match="不一致"):
        verify_reference(task, database)
    task.expected_result = [["A", 2], ["B", 1]]
    verify_reference(task, database)
    task.reference_sql = "SELECT County FROM schools WHERE County='C'"
    task.expected_result = []
    verify_reference(task, database)
    task.expected_columns = ["schools.unknown"]
    with pytest.raises(ValueError, match="目标列不存在"):
        verify_reference(task, database)


@pytest.mark.parametrize("sql", [
    "DELETE FROM schools RETURNING County",
    "ATTACH DATABASE ':memory:' AS another",
    "PRAGMA query_only=OFF",
])
def test_snapshot_and_select_only(database, example, sql):
    with pytest.raises(sqlite3.OperationalError):
        database.execute("INSERT INTO schools VALUES ('C')")
    example["reference_sql"] = sql
    with pytest.raises(ValueError, match="无法执行"):
        verify_reference(Task.model_validate(example), database)
    assert database.execute("SELECT COUNT(*) FROM schools").fetchone() == (3,)
