"""Generate a reproducible BIRD partition. Never use this as a model prompt."""
import hashlib
import json
import random
from collections import Counter

from evals.datasets.leakage_checker import COSINE, DICE, check_split, group_questions
from evals.datasets.loader import BIRD, DATASETS, load_tasks
from evals.environment.knowledge_db import CACHE

OUT = DATASETS / "bird"
SEED = 329
TARGETS = {"dev": (121, 60, 19), "test": (60, 31, 9)}
LEVELS = ["simple", "moderate", "challenging"]


def sha(path):
    # 统一按 LF 计算。Windows 上 git 可能把换行换成 CRLF，内容没变，校验值却会变。
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def partition(questions, groups, pins):
    """Respect whole groups. Sample candidate splits, minimize database imbalance."""
    q = {r["question_id"]: r for r in questions}
    counts = Counter(r["db_id"] for r in questions)
    rng = random.Random(SEED)
    fixed, free = {}, []
    for group in groups:
        destinations = {pins[i] for i in group if i in pins}
        if len(destinations) > 1:
            raise ValueError(f"conflicting existing tasks: {group}")
        if destinations:
            fixed.update(dict.fromkeys(group, destinations.pop()))
        else:
            free.append(group)
    best, lowest = None, float("inf")
    for _ in range(80):
        split = fixed.copy()
        loss = 0
        for name, quotas in TARGETS.items():
            remaining = Counter(dict(zip(LEVELS, quotas)))
            used = Counter()
            size = sum(quotas)
            for i, s in fixed.items():
                if name == s:
                    remaining[q[i]["difficulty"]] -= 1
                    used[q[i]["db_id"]] += 1
            rng.shuffle(free)
            for group in free:
                if not remaining.total():
                    break
                db = q[group[0]]["db_id"]
                if group[0] in split or used[db]+len(group) > counts[db]*size/len(q)+1:
                    continue
                needs = Counter(q[i]["difficulty"] for i in group)
                if needs <= remaining:
                    remaining.subtract(needs)
                    used[db] += len(group)
                    split.update(dict.fromkeys(group, name))
            if any(remaining.values()) or len(used) != len(counts):
                break
            loss += sum((used[d]-n*size/len(q))**2 for d,n in counts.items())
        else:
            if loss < lowest:
                lowest, best = loss, split
    if best is None:
        raise ValueError("no feasible allocation found, inspect groups before changing quotas")
    return {i: best.get(i, "knowledge") for i in q}


def generate():
    questions = json.loads((BIRD / "dev.json").read_text(encoding="utf8"))
    scores = {(a,b): s for a,b,s in json.loads(CACHE.read_text(encoding="utf8"))}
    groups, edges, review = group_questions(questions, scores)
    pins = {t.bird_question_id: t.split for t in load_tasks() if t.source == "bird"}
    assignment = partition(questions, groups, pins)
    check_split(assignment, groups, pins)
    OUT.mkdir(exist_ok=True)
    manifest = dict(seed=SEED, source_sha256=sha(BIRD / "dev.json"), scores_sha256=sha(CACHE),
                    cosine=COSINE, dice=DICE, groups=len(groups), strong_pairs=len(edges),
                    conservative_pairs=len(review), partitions={})
    for name in ["knowledge", *TARGETS]:
        records = [q for q in questions if assignment[q["question_id"]] == name]
        path = OUT / f"{name}.jsonl"
        path.write_text("".join(json.dumps(q, ensure_ascii=False)+"\n" for q in records),
                        encoding="utf8", newline="\n")
        manifest["partitions"][name] = dict(count=len(records), sha256=sha(path),
            databases=Counter(q["db_id"] for q in records),
            difficulty=Counter(q["difficulty"] for q in records))
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2)+"\n", encoding="utf8", newline="\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    generate()
