import sqlite3
from contextlib import closing

import pytest

from evals.graders.sql import equivalent, grade
from evals.models import QueryRules


@pytest.fixture()
def path(tmp_path):
    file = tmp_path / "demo.sqlite"
    with closing(sqlite3.connect(file)) as db:
        db.executescript("CREATE TABLE t(x); INSERT INTO t VALUES(NULL),(''),(2),(2),(3);")
    return file


@pytest.mark.parametrize("expected,actual,ordered,reason", [
    ("SELECT count(*) FROM t","SELECT sum(1) AS total FROM t", False, "match"),
    ("SELECT x FROM t","SELECT DISTINCT x FROM t",False,"result_mismatch"),
    ("SELECT NULL","SELECT ''",False,"result_mismatch"),
    ("SELECT 1","SELECT '1'",False,"result_mismatch"),
    ("SELECT 0.1+0.2","SELECT 0.3",False,"match"),
    ("SELECT 123456789","SELECT 123456790",False,"result_mismatch"),
    ("SELECT x FROM t ORDER BY x","SELECT x FROM t ORDER BY x DESC",True,"result_mismatch"),
    ("SELECT x FROM t ORDER BY x","SELECT x FROM t ORDER BY x DESC",False,"match"),
    ("SELECT x FROM t WHERE 0","SELECT 1,2 WHERE 0",False,"result_mismatch"),
    ("SELECT 1","DELETE FROM t RETURNING x",False,"execution_error"),
    ("SELECT 1","ATTACH ':memory:' AS other",False,"execution_error"),
    ("SELECT 1","select x from missing",False,"execution_error"),
    ("INVALID","select 1",False,"reference_error"),
    ("SELECT 1",None,False,"missing_sql"),
])
def test_sql(path, expected, actual, ordered, reason):
    before = path.read_bytes()
    result = grade(path, expected, actual, QueryRules(kind="query", ordered=ordered))
    assert result["reason"] == reason
    assert before == path.read_bytes()


def test_one_to_one_tolerance_matching():
    rules = QueryRules(kind="query", ordered=False, absolute_tolerance=0.11)
    assert equivalent([(0.1,), (0.0,)], [(0.0,), (0.2,)], rules)
    assert not equivalent([(0.0,), (0.0,)], [(0.0,), (0.2,)], rules)
