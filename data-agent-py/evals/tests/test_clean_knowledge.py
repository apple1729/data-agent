import json
from pathlib import Path

from evals.environment.agent import evaluation_database
from evals.datasets.loader import BIRD, DATASETS


def test_eval_database_allowlist(monkeypatch):
    monkeypatch.delenv("EVAL_CLEAN_KB", raising=False)
    assert evaluation_database() == "data_agent_eval"
    monkeypatch.setenv("EVAL_CLEAN_KB", "data_agent_clean")
    assert evaluation_database() == "data_agent_eval"
    monkeypatch.setenv("EVAL_CLEAN_KB", "1")
    assert evaluation_database() == "data_agent_eval_clean"


def test_glossary_patch_membership():
    patch = json.loads((Path(__file__).parents[1]/"environment/glossary_v2.json").read_text(encoding="utf8"))
    original = {r["question_id"]:r for r in json.loads((BIRD/"dev.json").read_text(encoding="utf8"))}
    def norm(s):
        return " ".join(s.split()).casefold()
    blocked = {norm(json.loads(line)["evidence"]) for split in ("dev","test")
               for line in (DATASETS/"bird"/f"{split}.jsonl").read_text(encoding="utf8").splitlines()}
    assert len(patch) == len({p["old"] for p in patch}) == len({p["new"] for p in patch}) == 50
    assert sum(p["evaluation"] for p in patch) == 40
    for p in patch:
        assert p["old"] != p["new"]
        assert p["evaluation"] == (norm(p["old"]) not in blocked)
        if p["evaluation"]:
            assert norm(p["new"]) not in blocked
        for n in p["ids"]:
            assert original[n]["db_id"] == p["db"]
            assert original[n]["evidence"].strip() == p["old"]
