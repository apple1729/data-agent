import json
from collections import Counter

import pytest

from evals.datasets.loader import BIRD, DATASETS
from evals.datasets.leakage_checker import check_split, group_questions, normalize


def test_literals_and_identifiers():
    assert normalize("select a from t where b=2016;") == normalize("SELECT a FROM t WHERE b=2020")
    assert normalize("select a from t where b='abc'") == normalize("select a from t where b='XYZ'")
    assert normalize("select a from t") != normalize("select b from t")


def test_transitive_isolation():
    records = [dict(db_id="db", question_id=i, question=q, SQL=s) for i,(q,s) in enumerate([
        ("count races", "SELECT x WHERE y=2"), ("annual total", "SELECT x WHERE y=3"),
        ("different words", "SELECT z"), ("words different", "SELECT q")])]
    scores = {(i,j):0.1 for i in range(4) for j in range(i+1,4)}
    scores[1,2] = .95
    groups, _, _ = group_questions(records, scores)
    assert groups == [[0,1,2,3]]
    with pytest.raises(ValueError, match="cross splits"):
        check_split({0:"dev",1:"dev",2:"test",3:"test"}, groups, {})
    with pytest.raises(KeyError):
        group_questions(records, {})


def test_committed_partitions():
    source = json.loads((BIRD / "dev.json").read_text(encoding="utf8"))
    original = {q["question_id"]:q for q in source}
    seen, templates = {}, {}
    for split, size in (("dev",200), ("test",100), ("knowledge",1234)):
        path = DATASETS / "bird" / f"{split}.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
        assert len(rows)==size
        assert len(Counter(q["db_id"] for q in rows))==11
        for q in rows:
            i = q["question_id"]
            assert i not in seen and original[i]==q
            seen[i]=split
            for field in ("question","SQL"):
                k = q["db_id"],field,normalize(q[field])
                assert templates.setdefault(k,split)==split
    assert seen.keys()==original.keys()
    assert seen[1313]=="dev" and seen[919]=="test"


def test_manifest_checksums_ignore_line_endings(tmp_path):
    pytest.importorskip("psycopg")
    from evals.datasets.splitter import sha

    manifest = json.loads((DATASETS / "bird/manifest.json").read_text(encoding="utf8"))
    assert sha(BIRD / "dev.json") == manifest["source_sha256"]
    for name, part in manifest["partitions"].items():
        assert sha(DATASETS / "bird" / f"{name}.jsonl") == part["sha256"]
    lf, crlf = tmp_path / "lf", tmp_path / "crlf"
    lf.write_bytes(b"a\nb\n")
    crlf.write_bytes(b"a\r\nb\r\n")
    assert sha(lf) == sha(crlf)
