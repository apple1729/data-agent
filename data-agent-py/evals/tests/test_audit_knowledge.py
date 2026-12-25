import sqlite3
from contextlib import closing

from evals.environment.audit_knowledge import inspect, glossary


def test_detect_case_space_numeric_and_conflicts():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE schools (FundingType TEXT, amount REAL)")
        db.execute("INSERT INTO schools VALUES ('Directly funded', 5.0)")
        db.execute("PRAGMA query_only=ON")
        rows = [dict(question_id=n, db_id="db", evidence=f"funded means FundingType = '{v}'; amount = 5",
                     SQL="SELECT * FROM schools AS s WHERE s.FundingType='Directly funded'")
                for n,v in enumerate(["Directly Funded", "Directly funded", " Directly funded", "missing"])]
        checks, conflicts = inspect(db, rows)
        assert [i["status"] for i in checks[::2]] == ["case", "exact", "space", "absent"]
        assert {i["status"] for i in checks[1::2]} == {"exact"}
        assert checks[0]["near_matches"] == checks[0]["reference_values"] == ["Directly funded"]
        assert conflicts[0]["values"]["Directly Funded"] == [0]


def test_ambiguous_identifiers_and_escaped_strings():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE a (name TEXT)")
        db.execute("CREATE TABLE b (name TEXT)")
        db.execute("INSERT INTO a VALUES (?)", ("O'Hara",))
        checks, _ = inspect(db, [dict(question_id=7, db_id="db", SQL="",
            evidence="name = 'x'; unknown = 2; a.`name` = 'O''Hara'")])
        assert [i["status"] for i in checks] == ["ambiguous", "unresolved", "exact"]


def test_glossary_matches_global_trim_and_dedup():
    rows = [dict(evidence=v, db_id=str(n)) for n,v in enumerate([" x ", "x", "", "X"])]
    assert list(glossary(rows)) == [("0","x"), ("3","X")]
