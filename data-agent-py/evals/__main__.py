"""python -m evals check 默认只执行开发集的参考查询。"""
import argparse
import math
import sqlite3
from collections import defaultdict

from evals.datasets.loader import check_sources, load_tasks
from evals.environment.snapshot import snapshot, verify_reference
from evals.models import Task


def main() -> None:
    parser = argparse.ArgumentParser(description="DataAgent 评测，默认离线")
    parser.add_argument("command", choices=["check", "run", "estimate", "grade", "compare"])
    parser.add_argument("--base")
    parser.add_argument("--candidate")
    parser.add_argument("--dataset", choices=["curated", "bird"], default="curated")
    parser.add_argument("--run-id")
    parser.add_argument("--prices", nargs=3, type=float, metavar=("CHAT_IN","CHAT_OUT","EMBED_IN"),
                        help="每百万 Token 的聊天输入、聊天输出、嵌入输入单价（同一货币）")
    parser.add_argument("--chat-cost", type=float, help="预计每次聊天调用成本")
    parser.add_argument("--embedding-cost", type=float, help="预计每次嵌入调用成本")
    parser.add_argument("--mode", choices=["mock","live"], default="mock")
    parser.add_argument("--allow-paid", action="store_true")
    parser.add_argument("--clean-knowledge", action="store_true",
                        help="使用已验证的 data_agent_eval_clean 评测副本")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--workers", type=int, choices=range(1,5), default=1)
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument("--task", help="在指定分组中只核对一道题")
    args = parser.parse_args()
    if args.clean_knowledge and (args.command != "run" or args.mode != "live"):
        parser.error("--clean-knowledge requires run --mode live")
    if args.prices and any(not math.isfinite(p) or p < 0 for p in args.prices):
        parser.error("prices must be finite and non-negative")
    try:
        if args.command == "compare":
            from evals.reporting.compare import compare
            from evals.runner.runner import RUNS
            compare(RUNS, args.base, args.candidate)
            return
        if args.command == "grade":
            from evals.runner.runner import regrade
            regrade(args.run_id)
            return
        if args.dataset == "bird":
            from evals.datasets.bird_cases import load_bird
            tasks = load_bird(args.split)
        else:
            tasks = load_tasks(split=None if args.split == "all" else args.split)
        if args.task:
            tasks = [task for task in tasks if task.task_id == args.task]
            if not tasks:
                parser.error("指定分组中没有这个 task_id")
        check_sources(tasks)
        if min(args.timeout, args.repeat, args.limit if args.limit is not None else 1) <= 0:
            parser.error("timeout, repeat, limit must be positive")
        tasks = tasks[:args.limit]
        if args.command == "estimate":
            count = len(tasks)*args.repeat
            price = "unknown"
            if args.chat_cost is not None and args.embedding_cost is not None:
                price = f"{count*(7*args.chat_cost+4*args.embedding_cost):.4f}"
            print(f"{count} tasks, typical simple SQL path: {count*7} chat + {count*4} embedding calls; estimated cost {price}")
            return
        if args.command == "run":
            from evals.runner.runner import experiment
            rows = experiment(tasks, args)
            if any(r["execution"]["status"] != "completed" for r in rows):
                raise SystemExit(1)
            return
        by_db: dict[str, list[Task]] = defaultdict(list)
        for task in tasks:
            by_db[task.initial_state.databaseId].append(task)
        queries = 0
        for database_id, batch in by_db.items():
            with snapshot(database_id) as db:
                for task in batch:
                    if args.dataset == "bird":
                        from evals.graders.sql import query
                        from pathlib import Path
                        path = Path(db.execute("PRAGMA database_list").fetchone()[2])
                        query(path, task.reference_sql)
                        print(f"{task.task_id}: reference executable")
                        queries += 1
                        continue
                    verify_reference(task, db)
                    if task.reference_sql:
                        queries += 1
                        result = "reference verified"
                    else:
                        result = "rubric schema only"
                    print(f"[{task.split}] {task.task_id}: {result}")
        print(f"Tasks: {len(tasks)}, SQL references: {queries}, agent runs: 0")
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
