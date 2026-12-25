"""只验证已标注的参考答案，不接入 Agent 或 PostgreSQL。"""
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterator

from evals.datasets.loader import BIRD
from evals.models import Task


@contextmanager
def snapshot(database_id: str, root: Path = BIRD / "dev_databases") -> Iterator[sqlite3.Connection]:
    """SQLite backup 生成一致副本，关闭所有连接后再清理，兼容 Windows。"""
    path = (root / database_id / f"{database_id}.sqlite").resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("数据库不在 BIRD 目录内")
    with TemporaryDirectory(prefix="dataagent_eval_") as folder:
        copy = Path(folder) / "snapshot.sqlite"
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(copy)) as destination:
                source.backup(destination)
        with closing(sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only = ON")
            db.execute("PRAGMA trusted_schema = OFF")
            yield db


def _select_only(action, arg1, arg2, schema, trigger):
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and arg2 not in {"load_extension", "writefile", "readfile"}:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def verify_reference(task: Task, db: sqlite3.Connection) -> None:
    """检查固定答案是否仍与快照一致。这里不会给模型生成的 SQL 打分。"""
    for table in task.expected_tables:
        fields = {row[0] for row in db.execute("SELECT name FROM pragma_table_info(?)", (table,))}
        if not fields:
            raise ValueError(f"{task.task_id}: 目标表不存在 {table}")
        for column in task.expected_columns:
            owner, _, name = column.partition(".")
            if owner == table and name not in fields:
                raise ValueError(f"{task.task_id}: 目标列不存在 {column}")
    if task.reference_sql is None:
        return
    deadline = time.monotonic() + task.stopping_criteria.timeout_seconds
    db.set_authorizer(_select_only)
    db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 10000)
    try:
        cursor = db.execute(task.reference_sql)
        if cursor.description is None:
            raise ValueError(f"{task.task_id}: 参考 SQL 必须返回结果集")
        expected = task.expected_result
        assert expected is not None
        actual = [list(row) for row in cursor.fetchmany(len(expected) + 1)]
        if actual != expected:
            raise ValueError(f"{task.task_id}: 实际查询与固定参考答案不一致")
    except sqlite3.Error as exc:
        raise ValueError(f"{task.task_id}: 参考 SQL 无法执行: {exc}") from exc
    finally:
        db.set_progress_handler(None, 0)
        db.set_authorizer(None)
