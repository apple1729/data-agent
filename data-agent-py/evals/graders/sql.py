"""SQLite result comparison, independent of graph state and model clients."""
import math
import sqlite3
import time
from collections import Counter
from contextlib import closing, contextmanager

from evals.environment.snapshot import _select_only
from evals.models import QueryRules

MAX_ROWS = 10000


class LimitExceeded(Exception):
    pass


@contextmanager
def readonly(path, seconds=10):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 4_000_000)
        db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        db.set_authorizer(_select_only)
        deadline = time.monotonic() + seconds
        db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 5000)
        yield db


def query(path, sql):
    with readonly(path) as db:
        cursor = db.execute(sql)
        if not cursor.description:
            raise sqlite3.OperationalError("expected a query")
        rows = cursor.fetchmany(MAX_ROWS + 1)
        if len(rows) > MAX_ROWS:
            raise LimitExceeded("result row limit exceeded")
        return len(cursor.description), rows


def equivalent(expected, actual, rules: QueryRules):
    if len(expected) != len(actual):
        return False

    def matches(row, other):
        if len(row) != len(other):
            return False
        for x, y in zip(row, other):
            if x == y:
                continue
            if not (isinstance(x, (int, float)) and isinstance(y, (int, float))
                    and (isinstance(x, float) or isinstance(y, float))
                    and math.isclose(x, y, rel_tol=rules.relative_tolerance,
                                     abs_tol=rules.absolute_tolerance)):
                return False
        return True

    if rules.ordered:
        return all(matches(a, b) for a, b in zip(expected, actual))
    if Counter(expected) == Counter(actual):
        return True
    if not any(isinstance(x, float) for rows in (expected, actual) for row in rows for x in row):
        return False
    # Overlapping tolerance ranges require one-to-one matching, not greedy removal.
    if len(expected) > 400:
        raise LimitExceeded("unordered approximate matching exceeds 400 rows")
    candidates = [[j for j, b in enumerate(actual) if matches(a, b)] for a in expected]
    owner = {}

    def assign(i, visited):
        for j in candidates[i]:
            if j not in visited:
                visited.add(j)
                if j not in owner or assign(owner[j], visited):
                    owner[j] = i
                    return True
        return False

    return all(assign(i, set()) for i in range(len(expected)))


def grade(path, reference, predicted, rules):
    try:
        width, expected = query(path, reference)
    except (sqlite3.Error, LimitExceeded) as exc:
        return dict(passed=None, reason="reference_error", detail=str(exc))
    if not predicted:
        return dict(passed=False, reason="missing_sql")
    try:
        columns, actual = query(path, predicted)
        ok = width == columns and equivalent(expected, actual, rules)
        return dict(passed=ok, reason="match" if ok else "result_mismatch",
                    expected_rows=len(expected), actual_rows=len(actual))
    except LimitExceeded as exc:
        return dict(passed=None, reason="limit", detail=str(exc))
    except sqlite3.Error as exc:
        if getattr(exc, "sqlite_errorcode", None) in (
                sqlite3.SQLITE_INTERRUPT, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_IOERR):
            return dict(passed=None, reason="grader_error", detail=str(exc))
        return dict(passed=False, reason="execution_error", detail=str(exc))
