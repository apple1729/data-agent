"""Create a *new* isolated PostgreSQL database from allowlisted rows only."""
import json
from collections import Counter
from pathlib import Path

import psycopg
from psycopg import sql

from evals.datasets.loader import BIRD, load_tasks
from evals.datasets.leakage_checker import check_split, group_questions
from evals.datasets.splitter import OUT, sha
from evals.environment.knowledge_db import TARGET, connect, key, mapped_ids, settings, CACHE, similarities

SCHEMA = ("db_table", "db_column", "db_foreign_key")
TYPES = {"db_table": "table", "db_column": "column",
         "question_knowledge": "questionKnowledge", "glossary_knowledge": "glossaryKnowledge"}
VECTORS = """SELECT id,content,metadata::text,embedding::text FROM vector_store"""
DDL = """
CREATE TABLE vector_store(id UUID PRIMARY KEY, content TEXT NOT NULL,
    metadata JSONB NOT NULL, embedding VECTOR(1024) NOT NULL)
"""


if settings.USE_OPENROUTER:
    DDL += "; COMMENT ON COLUMN vector_store.embedding IS 'openrouter:baai/bge-m3:1024'"


def evidence(text):
    return " ".join(text.split()).casefold()


def validated_data(source):
    original = json.loads((BIRD / "dev.json").read_text(encoding="utf8"))
    manifest = json.loads((OUT / "manifest.json").read_text(encoding="utf8"))
    if sha(BIRD / "dev.json") != manifest["source_sha256"]:
        raise ValueError("source changed")
    index = {q["question_id"]: q for q in original}
    assigned = {}
    for name, size in (("dev", 200), ("test", 100), ("knowledge", 1234)):
        file = OUT / f"{name}.jsonl"
        rows = [json.loads(line) for line in file.read_text(encoding="utf8").splitlines()]
        if len(rows) != size or sha(file) != manifest["partitions"][name]["sha256"]:
            raise ValueError(f"invalid partition {name}")
        for row in rows:
            i = row["question_id"]
            if i in assigned or row != index[i]:
                raise ValueError(f"duplicate or modified record {i}")
            assigned[i] = name
    # The frozen split belongs to the original embedding model.
    if settings.USE_OPENROUTER:
        if sha(CACHE) != manifest["scores_sha256"]:
            raise ValueError("frozen split score cache changed")
        mapped_ids(source, original)
        pairs = json.loads(CACHE.read_text(encoding="utf8"))
    else:
        pairs = similarities(source, original)
    scores = {(a,b): score for a,b,score in pairs}
    groups, _, _ = group_questions(original, scores)
    check_split(assigned, groups, {t.bird_question_id:t.split for t in load_tasks() if t.source=="bird"})
    kept = [q for i,q in index.items() if assigned[i]=="knowledge"]
    blocked = {evidence(q["evidence"]) for i,q in index.items() if assigned[i]!="knowledge"}
    return kept, blocked


def collect(source):
    kept, blocked = validated_data(source)
    allowed = Counter(map(key, kept))
    rows = {}
    for table in (*SCHEMA, "question_knowledge", "glossary_knowledge"):
        rows[table] = source.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(table))).fetchall()
    rows["question_knowledge"] = [r for r in rows["question_knowledge"] if r[1:] in allowed]
    rows["glossary_knowledge"] = [r for r in rows["glossary_knowledge"] if evidence(r[3]) not in blocked]
    valid = {kind: {str(r[0]) for r in rows[table]} for table,kind in TYPES.items()}
    rows["vector_store"] = []
    fields = {"table":"tableId","column":"columnId","questionKnowledge":"knowledgeId",
              "glossaryKnowledge":"businessTermId"}
    for row in source.execute(VECTORS):
        meta = json.loads(row[2])
        kind = meta["vectorType"]
        if meta[fields[kind]] in valid[kind]:
            rows["vector_store"].append(row)
    return kept, rows


def verify(db, kept, rows):
    if db.execute("SELECT current_database()").fetchone()[0] != TARGET:
        raise ValueError("unexpected database")
    mapped_ids(db, kept)
    for table, expected in rows.items():
        statement = VECTORS if table=="vector_store" else sql.SQL("SELECT * FROM {}").format(sql.Identifier(table))
        if Counter(db.execute(statement).fetchall()) != Counter(expected):
            raise ValueError(f"database contents differ: {table}")
    print("Verified", {name:len(data) for name,data in rows.items()})


def create():
    # No IF NOT EXISTS, reset, or overwrite: PostgreSQL refuses an existing name.
    with psycopg.connect(host=settings.PG_HOST, port=settings.PG_PORT, dbname="postgres",
                         user=settings.PG_USER, password=settings.PG_PASSWORD,
                         connect_timeout=5, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(TARGET)))


def main(build=False):
    if settings.PG_DATABASE != "data_agent":
        raise ValueError("source must be data_agent")
    with connect(settings.PG_DATABASE) as source:
        source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        kept, rows = collect(source)
    if build:
        create()
        with connect(TARGET, writable=True) as db:
            ddl = Path(settings.PROJECT_ROOT, "app/db/database.sql").read_text(encoding="utf8")
            db.execute(ddl)
            db.execute(DDL)
            for table, data in rows.items():
                stmt = sql.SQL("INSERT INTO {} VALUES ({})").format(
                    sql.Identifier(table), sql.SQL(",").join([sql.Placeholder()]*len(data[0])))
                with db.cursor() as cursor:
                    cursor.executemany(stmt, data)
            db.execute("CREATE INDEX ON vector_store USING gin(metadata)")
            db.execute("CREATE INDEX ON vector_store USING hnsw(embedding vector_cosine_ops)")
            verify(db, kept, rows)
    with connect(TARGET) as db:
        verify(db, kept, rows)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--create", action="store_true", help="create a fresh data_agent_eval")
    main(parser.parse_args().create)
