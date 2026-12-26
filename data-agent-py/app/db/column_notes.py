"""字段说明和取值概况。

元数据里的列说明多半只是把列名重复一遍（availability 的说明就是 "availability"）。
模型不知道编码代表什么、文本怎么拼写、日期是什么格式，只能猜，筛选条件就容易写错。

这里读的说明由 scripts/build_column_notes.py 从 BIRD 官方文档和业务库整理而来，按 库 / 表 / 列 存放。

【为什么放在文件里，不写进 PostgreSQL】
  列说明会参与向量化。写进去就要重建知识库和评测库，召回结果也会跟着变。
  放在文件里，只在拼 prompt 时补上，召回不受影响。
"""

import json
import logging
from functools import lru_cache

from app import settings
from app.domain.schema import DbTableView

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _load() -> dict:
    if not settings.COLUMN_NOTES.exists():
        logger.warning("找不到字段说明 %s，模型只能看到列名和类型", settings.COLUMN_NOTES)
        return {}
    return json.loads(settings.COLUMN_NOTES.read_text(encoding="utf-8"))


def annotate(database_id: str, tables: list[DbTableView]) -> None:
    """给每一列补上官方说明、取值含义、示例值和提示。没有整理过的列保持原样。"""
    notes = _load().get(database_id, {})
    for table in tables:
        for column in table.columns:
            if note := notes.get(table.name, {}).get(column.name):
                column.description = note["description"] or column.description
                column.values = note["values"]
                column.examples = note["examples"]
                column.examplesComplete = note["complete"]
                column.note = note["note"]
