"""Pair experiments by sample and repetition. Exclude changed inputs and snapshots."""
import json
import re
from collections import Counter
from datetime import datetime, timezone


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def compare(root, base, candidate):
    def load(name):
        if not name or not re.fullmatch(r"\d{8}T\d{6}Z-[a-f0-9]{8}", name):
            raise ValueError("expected --base and --candidate original run IDs")
        data = read(root/name/"report.json")
        return data["summary"]["mode"], {r["id"]: r for r in data["tasks"]}

    old_mode, old = load(base)
    mode, new = load(candidate)
    if old_mode != mode:
        raise ValueError("cannot compare mock and live")
    pairs, same = [], []
    for key in sorted(old.keys() | new.keys()):
        a, b = old.get(key), new.get(key)
        item = dict(id=key)
        if not a or not b:
            status = "not_paired"
        elif (not a.get("snapshot") or a["snapshot"] != b["snapshot"]
              or read(root/base/key/"task.json") != read(root/candidate/key/"task.json")):
            status = "inputs_changed"
        else:
            x,y = a["sql_grade"]["passed"],b["sql_grade"]["passed"]
            same.append((x,y))
            if x is None or y is None:
                status = "unscored"
            else:
                status = {(True,True):"stable_pass",(False,False):"stable_fail",
                          (True,False):"regression",(False,True):"improvement"}[x,y]
                item.update(before=x, after=y)
        pairs.append(dict(**item, status=status))
    counts = Counter(p["status"] for p in pairs)
    valid = [p for p in pairs if "before" in p]
    if not old.keys() & new.keys():
        raise ValueError("no overlapping tasks")
    rates = {k:sum(row[k] for row in valid)/len(valid) if valid else None for k in ("before","after")}
    # sql_accuracy skips ungraded tasks, so a fixed crash never shows up there.
    matched = dict(total=len(same), before=sum(x is True for x,_ in same), after=sum(y is True for _,y in same))
    result = dict(base=base, candidate=candidate, mode=mode, matched=matched, paired_sql=len(valid),
                  sql_accuracy=rates, counts=counts, cases=pairs)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    dest = root/candidate/f"compare-{stamp}"
    dest.mkdir()
    (dest/"comparison.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    lines = [f"# SQL 对照实验 · {mode}", "", f"{base} → {candidate}", "",
             f"输入一致的 {matched['total']} 次里，匹配 {matched['before']} → {matched['after']} 次，没能评分的算没匹配。",
             f"双方均可判定且输入一致的样本共 {len(valid)} 次。"]
    if valid:
        lines.append(f"匹配率 {rates['before']:.2%} → {rates['after']:.2%}。")
    lines += ["", "| 任务 | 变化 |", "|---|---|"]
    lines += [f"| {row['id']} | {row['status']} |" for row in pairs]
    (dest/"comparison.md").write_text("\n".join(lines)+"\n", encoding="utf8")
    print(dest)
    return result
