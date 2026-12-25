"""Group by SQL template, normalized wording and within-database cosine."""
import math
import re
from collections import defaultdict
from itertools import combinations

COSINE = 0.87
DICE = 0.80
TOKEN = re.compile(r"""'(?:''|[^'])*'|"(?:""|[^"])*"|\b\d+(?:\.\d+)?\b|[\w]+|[^\s]""")


def normalize(text):
    parts = TOKEN.findall(text.casefold())
    return tuple("?" if t[0] in "'\"" or t[0].isdigit() else t for t in parts if t != ";")


def group_questions(questions, scores):
    by_db = defaultdict(list)
    words, templates, parent = {}, {}, {}
    for q in questions:
        i = q["question_id"]
        by_db[q["db_id"]].append(i)
        words[i] = set(normalize(q["question"]))
        templates[i] = normalize(q["SQL"])
        parent[i] = i
    if len(parent) != len(questions):
        raise ValueError("duplicate question ID")

    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    edges, review = [], []
    for ids in by_db.values():
        for a, b in combinations(sorted(ids), 2):
            cos = scores[a, b]
            if not math.isfinite(cos) or abs(cos) > 1.00001:
                raise ValueError("bad cosine score")
            dice = 2 * len(words[a] & words[b]) / (len(words[a]) + len(words[b]))
            same = templates[a] == templates[b]
            pair = (a, b, cos, round(dice, 4), same)
            if same or dice >= DICE or cos >= COSINE or (dice >= .68 and cos >= .81):
                edges.append(pair)
                x, y = sorted((root(a), root(b)))
                parent[y] = x
            elif cos >= .84 or dice >= .75:
                review.append(pair)
                x, y = sorted((root(a), root(b)))
                parent[y] = x
    groups = defaultdict(list)
    for i in sorted(parent):
        groups[root(i)].append(i)
    return list(groups.values()), edges, review


def check_split(assignments, groups, pinned):
    if set(assignments) != {i for group in groups for i in group}:
        raise ValueError("missing or unexpected BIRD IDs")
    for group in groups:
        if len({assignments[i] for i in group}) != 1:
            raise ValueError(f"similar questions cross splits: {group}")
    if any(assignments[i] != split for i, split in pinned.items()):
        raise ValueError("existing evaluation task changed split")
