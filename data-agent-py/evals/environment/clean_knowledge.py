"""Build isolated V2 snapshots. Never edit a source or overwrite an existing DB."""
import argparse
import json
import math
from pathlib import Path
from types import SimpleNamespace

import psycopg
from psycopg import sql

from app import settings
from app.retrieval import embeddings, document_mapper
from evals.environment.build_eval_db import DDL, VECTORS, SCHEMA
from evals.environment.knowledge_db import connect

PATCH = Path(__file__).with_name("glossary_v2.json")
OUT = PATCH.parents[1] / "runs" / "knowledge_audit"
TARGETS = {"data_agent": "data_agent_clean", "data_agent_eval": "data_agent_eval_clean"}
TABLES = (*SCHEMA, "question_knowledge", "glossary_knowledge", "vector_store")


def local(name, admin=False):
    if name not in TARGETS.values() and not (admin and name == "postgres"):
        raise ValueError("unexpected target")
    return psycopg.connect(host=settings.PG_HOST, port=settings.PG_PORT, dbname=name,
                           user=settings.PG_USER, password=settings.PG_PASSWORD,
                           connect_timeout=5, autocommit=admin)


def snapshot(name):
    with connect(name) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        return {table: {uid: fields for uid, *fields in db.execute(
            VECTORS if table == "vector_store" else
            sql.SQL("SELECT * FROM {}").format(sql.Identifier(table)))}
            for table in TABLES}


def prepare(source, rows, patches):
    terms = rows["glossary_knowledge"]
    vectors = rows["vector_store"]
    by_key = {(v[0], v[2]): uid for uid, v in terms.items()}
    index = {}
    for vid, (_, metadata, _) in vectors.items():
        meta = json.loads(metadata)
        if meta["vectorType"] == "glossaryKnowledge":
            index.setdefault(meta["businessTermId"], []).append(vid)
    changes = {}
    for p in patches:
        uid = by_key.get((p["db"], p["old"]))
        if (uid is not None) != (source == "data_agent" or p["evaluation"]):
            raise ValueError(f"unexpected membership: {p['ids']}")
        if uid is None:
            continue
        vid, = index[str(uid)]
        database, term, old, synonyms = terms[uid]
        def render(desc):
            return document_mapper.from_glossary(SimpleNamespace(
                database_id=database, id=uid, term=term, description=desc, synonyms=synonyms)).text
        if vectors[vid][0] != render(old) or p["new"] == old:
            raise ValueError(f"stale document: {uid}")
        changes[vid] = (uid, p["new"], render(p["new"]))
    if len(changes) != (50 if source == "data_agent" else 40):
        raise ValueError("unexpected patch count")
    return changes


def embed(texts):
    if settings.EMBEDDING_MODEL != ("baai/bge-m3" if settings.USE_OPENROUTER else "text-embedding-v4") or settings.EMBEDDING_DIMENSIONS != 1024:
        raise ValueError("unexpected embedding model")
    vectors = {}
    for offset in range(0, len(texts), 10):
        batch = texts[offset:offset+10]
        for text, vec in zip(batch, embeddings.embed_texts(batch), strict=True):
            if len(vec) != 1024 or not all(map(math.isfinite, vec)) or not any(vec):
                raise ValueError("invalid embedding")
            vectors[text] = json.dumps(vec)
    return vectors


def create(name, rows):
    if name not in TARGETS.values():
        raise ValueError(name)
    with local("postgres", True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
    with local(name) as db:
        if db.execute("SELECT current_database()").fetchone()[0] != name:
            raise ValueError("unexpected target")
        db.execute(Path(settings.PROJECT_ROOT, "app/db/database.sql").read_text(encoding="utf8"))
        db.execute(DDL)
        for table, items in rows.items():
            count = 1 + len(next(iter(items.values())))
            stmt = sql.SQL("INSERT INTO {} VALUES ({})").format(
                sql.Identifier(table), sql.SQL(",").join([sql.Placeholder()]*count))
            with db.cursor() as cur:
                cur.executemany(stmt, [(uid, *v) for uid, v in items.items()])
        db.execute("CREATE INDEX ON vector_store USING gin(metadata)")
        db.execute("CREATE INDEX ON vector_store USING hnsw(embedding vector_cosine_ops)")


def main(build=False):
    patches = json.loads(PATCH.read_text(encoding="utf8"))
    originals = {name: snapshot(name) for name in TARGETS}
    plans = {name: prepare(name, rows, patches) for name, rows in originals.items()}
    texts = sorted({text for plan in plans.values() for _, _, text in plan.values()})
    if len(texts) != 50:
        raise ValueError("expected 50 unique texts")
    if build:
        with connect("postgres") as db:
            if db.execute("SELECT datname FROM pg_database WHERE datname = ANY(%s)",
                          (list(TARGETS.values()),)).fetchall():
                raise ValueError("destination already exists; use verification mode")
        vectors = embed(texts)
        with connect("data_agent") as db:
            vectors = {t: db.execute("SELECT %s::vector::text", (v,)).fetchone()[0]
                       for t,v in vectors.items()}
    else:
        vectors = {}
    report = {}
    for source, target in TARGETS.items():
        expected = originals[source]
        changes = plans[source]
        if not build:
            actual = snapshot(target)
        for vid, (uid, desc, text) in changes.items():
            expected["glossary_knowledge"][uid][2] = desc
            row = expected["vector_store"][vid]
            if not build:
                vectors.setdefault(text, actual["vector_store"][vid][2])
            if not vectors[text] or row[2] == vectors[text]:
                raise ValueError("missing or unchanged vector")
            row[0], row[2] = text, vectors[text]
        if build:
            create(target, expected)
            actual = snapshot(target)
        for table in TABLES:
            if actual[table] != expected[table]:
                raise ValueError(f"unexpected change: {target}.{table}")
        report[target] = dict(updated=len(changes), rows={k:len(v) for k,v in actual.items()})
        print(target, report[target], flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "verified_v2.json").write_text(json.dumps(report, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--create", action="store_true")
    main(parser.parse_args().create)
