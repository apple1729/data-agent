"""业务库（BIRD 的 SQLite 文件）连接。

对应 Java 的 SqliteSchemaDataSourceProvider。

【和 app/db/session.py 的区别】
  session.py      → 连 PostgreSQL，那里存的是"元数据"（表结构、术语、问答）
  business_db.py  → 连 SQLite，这里才是"真数据"（几千行几万行业务记录）

  生成 SQL 只需要元数据；**执行 SQL 才需要真数据**。
"""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from app import settings

# 查询只会用到这几类操作，其余（写入、建表、ATTACH、VACUUM 等）一律拒绝
_QUERY_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
}


def _query_only(action, *_args) -> int:
    return sqlite3.SQLITE_OK if action in _QUERY_ACTIONS else sqlite3.SQLITE_DENY


def get_database_path(database_id: str) -> Path:
    """拼出某个库的 SQLite 文件路径。

    目录结构是 BIRD 数据集的约定：
        dev_databases/<库名>/<库名>.sqlite
    """
    return settings.BIRD_DB_DIR / database_id / f"{database_id}.sqlite"


@contextmanager
def connect(database_id: str) -> Iterator[sqlite3.Connection]:
    """以只读方式打开 SQLite，退出 with 时关闭连接。

    【为什么在连接上就禁止写入】
      SQL 是大模型写的，执行完再检查已经晚了：DROP TABLE 一执行就生效，
      DELETE ... RETURNING 还会像查询一样返回列信息，检查不出来。
    """
    path = get_database_path(database_id)
    if not path.exists():
        raise FileNotFoundError(
            f"找不到数据库文件：{path}\n"
            f"（需要先下载 BIRD 的 dev 数据集，见 README）"
        )
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.set_authorizer(_query_only)
        yield conn


def available_databases() -> list[str]:
    """列出本地已有的库（调试用）。"""
    if not settings.BIRD_DB_DIR.exists():
        return []
    return sorted(p.name for p in settings.BIRD_DB_DIR.iterdir() if p.is_dir())
