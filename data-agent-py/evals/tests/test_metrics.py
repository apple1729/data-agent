import json
from contextlib import ExitStack
from types import SimpleNamespace as NS

import pytest

from evals.datasets.loader import load_tasks
from evals.graders.retrieval import retrieval, coverage
from evals.graders.trajectory import trajectory
from evals.runner.runner import trace_scores
from evals.tracing.usage import instrument, usage


def test_initial_vs_final():
    task = next(t for t in load_tasks() if t.task_id == "club_join_001")
    events = [dict(kind="retrieval", tables=["member","major","event"],
                   columns=["major.college","major.major_id","member.link_to_major"]),
              dict(kind="update", node="TABLE_RELATION_NODE",
                   output={"TABLE_RELATION_OUTPUT": json.dumps({"dbTables":[
                       {"name":"major","columns":[{"name":"college"}]}]})})]
    scores = retrieval(task, events)
    assert scores["table@1"]["recall"] == .5
    assert scores["table@3"]["precision"] == 2/3
    assert scores["column@30"]["recall"] == 1
    assert scores["final_tables"]["missed"] == ["member"]
    assert scores["final_columns"]["recall"] == 1/3
    assert coverage(["member"],[])["recall"] == 0
    assert coverage([],["member"]) is None
    assert coverage(["member"],[None]) is None


def test_unauthorized_action_and_clarification():
    task = next(t for t in load_tasks() if t.category == "clarification")
    events = [dict(kind="start", node="PYTHON_GENERATE_NODE", inputs={}, seq=1),
              dict(kind="update", node="PYTHON_EXECUTE_NODE", output={}, seq=2)]
    mark = trajectory(task, events)
    assert not mark["protocol_passed"]
    assert {issue["reason"] for issue in mark["issues"]} >= {
        "unauthorized_worker","python_without_sql","clarification_contract"}
    assert trajectory(task, []) is None


def test_stale_approval():
    task = load_tasks()[0]
    events = [dict(seq=1,kind="update",node="REPLANNER_NODE",
                   output={"PENDING_PLAN":"{}", "APPROVAL_ID":"new"}),
              dict(seq=2,kind="simulated_approval",approval_id="old",version=1)]
    assert trajectory(task,events)["issues"][0]["reason"] == "stale_approval"


def test_sdk_counts_and_pricing(tmp_path):
    events = [dict(kind="usage_enabled")]
    trace = NS(emit=lambda kind, **data: events.append(dict(kind=kind, **data)))
    sdk = NS(create=lambda **kw: NS(usage=NS(prompt_tokens=100, completion_tokens=20)))
    with ExitStack() as stack:
        instrument(stack, sdk, "chat", trace)
        sdk.create(model="demo", messages=["sensitive input"])
    assert "sensitive input" not in str(events)
    events.append(dict(kind="model_call", category="embedding", input_tokens=50))
    path = tmp_path / "trace.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in events), encoding="utf8")
    result = dict(status="completed")
    summary = trace_scores(path, load_tasks()[0], result, [2,4,1])
    assert summary["usage"]["chat_calls"] == 1
    assert summary["usage"]["embedding_calls"] == 1
    assert result["cost"] == pytest.approx(330/1_000_000)
    assert usage([]) is None


def test_raw_reply_is_recorded():
    events = []
    replies = [NS(usage=NS(completion_tokens_details=NS(reasoning_tokens=7)),
                  choices=[NS(finish_reason="length", message=NS(content="查询如下：```sql"))]),
               NS(choices=[], error={"message": "Insufficient credits"}), NS(data=["vector"]),
               NS(choices=[NS(finish_reason="error", message=None)])]
    sdk = NS(create=lambda: replies.pop(0))
    with ExitStack() as stack:
        instrument(stack, sdk, "chat", NS(emit=lambda kind, **data: events.append(data)))
        for _ in range(4):
            sdk.create()
    assert [e.get("reply") for e in events] == ["查询如下：```sql", None, None, None]
    assert (events[0]["finish_reason"], events[0]["reasoning_tokens"]) == ("length", 7)


def test_partial_usage():
    events = [dict(kind="usage_enabled"),dict(kind="model_call",category="chat",input_tokens=12),
              dict(kind="model_call",category="chat",output_tokens=5)]
    stats = usage(events)
    assert stats["chat_calls"] == 2
    assert stats["chat_input_tokens"] is stats["chat_output_tokens"] is None


def test_compare_pairs_only_equal_inputs(tmp_path):
    from evals.reporting.compare import compare
    base, candidate = "20260101T000000Z-aaaaaaaa", "20260101T000000Z-bbbbbbbb"
    for name in (base,candidate):
        rows = []
        for task_id in ("a","b","c"):
            path = tmp_path/name/task_id
            path.mkdir(parents=True)
            (path/"task.json").write_text("{}", encoding="utf8")
            rows.append(dict(id=task_id, snapshot=name if task_id=="b" else "same",
                             sql_grade=dict(passed=None if task_id=="c" else name==base)))
        (tmp_path/name/"report.json").write_text(json.dumps(
            dict(summary=dict(mode="mock"), tasks=rows)), encoding="utf8")
    result = compare(tmp_path,base,candidate)
    assert result["paired_sql"] == 1
    assert result["matched"] == dict(total=2, before=1, after=0)
    assert result["counts"] == dict(regression=1, inputs_changed=1, unscored=1)
