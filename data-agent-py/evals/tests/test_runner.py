import json
import subprocess

import pytest

from evals.datasets.loader import load_tasks
from evals.datasets.bird_cases import load_bird
from evals.runner import runner


def test_split():
    assert len(load_bird("dev")) == 200
    assert len(load_bird("test")) == 100
    with pytest.raises(ValueError):
        load_bird("knowledge")


def test_timeout_and_boundary(monkeypatch, tmp_path):
    task = load_tasks(split="dev")[0]

    def timeout(*cmd, **kwargs):
        data = json.loads(kwargs["input"])
        assert data["inputs"] == task.agent_input()
        assert task.reference_sql not in str(data)
        assert data["iterations"] == 12
        assert kwargs["timeout"] == 5
        raise subprocess.TimeoutExpired(cmd, 5)

    monkeypatch.setattr(subprocess, "run", timeout)
    row = runner.run_one(task, tmp_path/"timeout", "mock", 5)
    assert row["sql_grade"] == {"passed": None, "reason":"timeout"}


def test_offline_flow_and_replay(tmp_path, monkeypatch):
    pytest.importorskip("langgraph")
    python = runner.ROOT/".venv/Scripts/python.exe"
    if python.exists():
        monkeypatch.setattr(runner.sys, "executable", str(python))
    else:
        pytest.importorskip("psycopg")
    task = next(t for t in load_tasks(split="dev") if t.task_id=="club_join_001")
    dest = tmp_path/"sample"
    row = runner.run_one(task, dest, "mock", 90)
    assert row["sql_grade"]["passed"], row
    events = [json.loads(line) for line in (dest/"trace.jsonl").read_text(encoding="utf8").splitlines()]
    assert events[0]["inputs"]["input"] == task.question
    assert sum(e["kind"]=="simulated_approval" for e in events) == 1
    assert any(e["kind"]=="end" and e.get("duration_ms") is not None for e in events)
    assert row["execution"]["sql_attempts"][0]["executed"]
    replay = runner.run_one(task, tmp_path/"replay", "mock", 0, replay=dest)
    assert replay == {**row, "id":"replay"}


def test_paid_default_denied():
    from argparse import Namespace
    with pytest.raises(ValueError, match="allow-paid"):
        runner.experiment([], Namespace(mode="live", allow_paid=False))
