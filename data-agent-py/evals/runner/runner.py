import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from evals.datasets.loader import DATASETS
from evals.datasets.bird_cases import BirdCase
from evals.models import Task
from evals.environment.snapshot import snapshot, verify_reference
from evals.graders.sql import grade
from evals.graders.retrieval import retrieval
from evals.graders.trajectory import trajectory
from evals.tracing.usage import usage
from evals.reporting.report import report

ROOT = DATASETS.parent.parent
RUNS = ROOT / "evals/runs"


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def score(job, db_path, result):
    if result["status"] != "completed":
        return dict(passed=None, reason=result["status"])
    if job.reference_sql is None:
        return dict(passed=None, reason="manual_review")
    attempts = result["sql_attempts"]
    # The current query fixtures require a single final query, possibly after retries.
    if sum(a["executed"] is True for a in attempts) > 1:
        return dict(passed=None, reason="multiple_queries_review")
    last = attempts[-1] if attempts else {}
    mark = grade(db_path, job.reference_sql, last.get("sql"), job.grading_rules)
    if mark["passed"] and not last.get("executed"):
        return dict(passed=False, reason="not_executed")
    return mark


def trace_scores(path, task, result, prices):
    if not path.exists() or result["status"] not in ("completed", "unexpected_approval"):
        return {}
    try:
        with path.open(encoding="utf8") as stream:
            events = [json.loads(line) for line in stream]
        stats = usage(events)
        if stats:
            x, y, z = (stats[k] for k in ("chat_input_tokens","chat_output_tokens","embedding_input_tokens"))
            result.update(input_tokens=x, output_tokens=y)
            if prices and None not in (x,y,z):
                result["cost"] = sum(n*p for n,p in zip((x,y,z),prices))/1_000_000
        scores = dict(usage=stats)
        for name, grader in (("trajectory", trajectory), ("retrieval", retrieval)):
            try:
                scores[name] = grader(task, events)
            except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
                scores["trace_error"] = f"{name}: {type(exc).__name__}"
        return scores
    except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
        return dict(trace_error=type(exc).__name__)


def run_one(task, folder, mode, timeout, replay=None, prices=None, clean=False):
    folder.mkdir()
    write(folder / "task.json", task.model_dump())
    config = task.stopping_criteria
    result = {"status": "environment_error"}
    snapshot_id = None
    try:
        with snapshot(task.initial_state.databaseId) as db:
            if task.expected_result is not None:
                verify_reference(task, db)
            db_path = Path(db.execute("PRAGMA database_list").fetchone()[2])
            snapshot_id = digest(db_path)
            if replay:
                prior = json.loads((replay / "result.json").read_text(encoding="utf8"))
                if snapshot_id != prior["snapshot"]:
                    raise ValueError("snapshot changed")
                result = prior["execution"]
            else:
                job = dict(inputs=task.agent_input(), path=str(db_path), folder=str(folder),
                           mode=mode, approval=config.approval_policy,
                           iterations=config.max_supervisor_iterations)
                with (folder / "worker.log").open("wb") as log:
                    subprocess.run([sys.executable, "-B", "-m", "evals.runner.worker"],
                                   input=json.dumps(job).encode(), cwd=ROOT,
                                   env={**os.environ,"PYTHONUTF8":"1","EVAL_CLEAN_KB":str(int(clean))},
                                   stdout=log, stderr=subprocess.STDOUT, check=True,
                                   timeout=min(timeout, config.timeout_seconds))
                result = json.loads((folder / "execution.json").read_text(encoding="utf8"))
            mark = score(task, db_path, result)
    except subprocess.TimeoutExpired:
        result = dict(status="timeout")
        mark = dict(passed=None, reason="timeout")
    except Exception as exc:
        result = dict(status="harness_error", detail=str(exc))
        mark = dict(passed=None, reason="harness_error")
    row = dict(id=folder.name, task_id=task.task_id, category=task.category, snapshot=snapshot_id,
               execution=result, sql_grade=mark)
    row.update(trace_scores((replay or folder)/"trace.jsonl", task, result, prices))
    write(folder / "result.json", row)
    print(folder.name, result["status"], mark["reason"], flush=True)
    return row


def experiment(tasks, args):
    mode = args.mode
    clean = getattr(args, "clean_knowledge", False)
    if mode == "live":
        if not args.allow_paid:
            raise ValueError("live requires --allow-paid after budget review")
        # Verify isolation outside workers before any paid calls.
        subprocess.run([sys.executable, "-B", "-m", "evals.environment.build_eval_db"],
                       cwd=ROOT, check=True)
        if clean:
            subprocess.run([sys.executable, "-B", "-m", "evals.environment.clean_knowledge"],
                           cwd=ROOT, check=True)
    name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8]
    dest = RUNS / name
    dest.mkdir(parents=True)
    paths = [*sorted((ROOT/"app").rglob("*.py")), *sorted((ROOT/"app/prompts").glob("*.st")),
             ROOT/"data/bird/column_notes.json"]
    meta = dict(run=name, mode=mode, python=platform.python_version(), options=vars(args),
                source={str(p.relative_to(ROOT)):digest(p) for p in paths})
    if mode == "live":
        from app import settings
        meta.update(chat_model=settings.CHAT_MODEL, embedding_model=settings.EMBEDDING_MODEL)
        meta["knowledge_db"] = "data_agent_eval_clean" if clean else "data_agent_eval"
        if clean:
            meta["glossary_patch_sha256"] = digest(ROOT/"evals/environment/glossary_v2.json")
    write(dest/"manifest.json", meta)
    jobs = [(task, dest/f"{task.task_id}-{i+1}") for task in tasks for i in range(args.repeat)]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(run_one, task, folder, mode, args.timeout, prices=args.prices,
                               clean=clean) for task, folder in jobs]
        rows = [f.result() for f in futures]
    report(dest, meta, rows)
    print(dest)
    return rows


def regrade(run_id):
    """Use archived answers without importing the graph, model or PostgreSQL."""
    if not run_id or not re.fullmatch(r"\d{8}T\d{6}Z-[a-f0-9]{8}", run_id):
        raise ValueError("provide the original --run-id")
    original = RUNS / run_id
    meta = json.loads((original/"manifest.json").read_text(encoding="utf8"))
    meta["replay_from"] = run_id
    cases = sorted(original.glob("*/task.json"))
    if not cases:
        raise ValueError("no archived tasks")
    dest = original / ("regrade-" + uuid4().hex[:8])
    dest.mkdir()
    rows = []
    cls = BirdCase if meta["options"].get("dataset") == "bird" else Task
    for file in cases:
        task = cls.model_validate_json(file.read_text(encoding="utf8"))
        rows.append(run_one(task, dest/file.parent.name, meta["mode"], 0, replay=file.parent,
                            prices=meta["options"].get("prices")))
    report(dest, meta, rows)
    print(dest)
    if any(r["execution"]["status"] == "harness_error" for r in rows):
        raise ValueError("regrade failed, check result.json")
