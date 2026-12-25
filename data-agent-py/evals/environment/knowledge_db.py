"""Read-only access to the original knowledge base, never run ingest_bird."""
import json
from pathlib import Path

import psycopg

from app import settings
from evals.datasets.loader import BIRD

TARGET = "data_agent_eval"
CACHE = Path(__file__).resolve().parents[1] / ".cache" / "cosine.json"


def connect(name, *, writable=False):
    if writable and name != TARGET:
        raise ValueError("Only the new evaluation database can be written")
    return psycopg.connect(
        host=settings.PG_HOST, port=settings.PG_PORT, dbname=name,
        user=settings.PG_USER, password=settings.PG_PASSWORD, connect_timeout=5,
        options="-c statement_timeout=120000" + ("" if writable else " -c default_transaction_read_only=on"),
    )


def key(q):
    return q["db_id"], q["question"], q["SQL"]


def mapped_ids(db, questions):
    lookup = {}
    for q in questions:
        lookup.setdefault(key(q), []).append(q["question_id"])
    rows = db.execute("""
        SELECT q.database_id, q.question, q.answer, q.id::text
        FROM question_knowledge q JOIN vector_store v
          ON v.metadata->>'knowledgeId'=q.id::text AND v.metadata->>'databaseId'=q.database_id
        WHERE v.metadata->>'vectorType'='questionKnowledge'
          AND v.content=q.question AND v.embedding IS NOT NULL
    """).fetchall()
    ids = {uid: lookup[(name, text, sql)].pop() for name, text, sql, uid in sorted(rows)}
    if len(rows) != len(questions) or len(set(ids.values())) != len(questions):
        raise ValueError("BIRD questions and vectors are not one-to-one")
    return ids


def similarities(db, questions):
    ids = mapped_ids(db, questions)
    rows = db.execute("""
        WITH docs AS MATERIALIZED (
            SELECT metadata->>'knowledgeId' AS id, metadata->>'databaseId' AS db, embedding
            FROM vector_store WHERE metadata->>'vectorType'='questionKnowledge'
        )
        SELECT a.id,b.id,1-(a.embedding <=> b.embedding)
        FROM docs a JOIN docs b ON a.db=b.db AND a.id<b.id
    """)
    return sorted([*sorted((ids[a], ids[b])), round(score, 7)] for a,b,score in rows)


def export_scores():
    if settings.USE_OPENROUTER and CACHE.exists():
        raise ValueError("Preserve the frozen split cache. Generate new splits in a separate dataset version.")
    questions = json.loads((BIRD / "dev.json").read_text(encoding="utf8"))
    with connect(settings.PG_DATABASE) as db:
        scores = similarities(db, questions)
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(scores), encoding="utf8")
    print("same database pairs", len(scores))


if __name__ == "__main__":
    export_scores()
