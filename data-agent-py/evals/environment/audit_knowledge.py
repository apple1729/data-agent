"""Read-only audit of BIRD glossary entries. Never execute text from the dataset."""
import argparse
import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from evals.datasets.loader import BIRD, DATASETS

IDENT = r'(?:"[^"]+"|`[^`]+`|\[[^\]]+\]|[A-Za-z_]\w*)'
EQ = re.compile(rf"""(?<![\w.])(?:({IDENT})\s*\.\s*)?({IDENT})\s*=\s*
    ('(?:''|[^'])*'|"(?:""|[^"])*"|[+-]?\d+(?:\.\d+)?(?![\w.]))""", re.X)
MAPPING = re.compile(r"^(.{1,75}?)\s+(?:refers to|means|stands for|is defined as)\s*$", re.I)


def predicates(text):
    for m in EQ.finditer(text):
        table, col, raw = m.groups()
        value = raw[1:-1].replace(raw[0]*2, raw[0]) if raw[0] in "'\"" else raw
        prefix = text[:m.start()].split(";")[-1].strip()
        label = MAPPING.match(prefix + " ")
        yield ((table or "").strip('`[]"'), col.strip('`[]"').casefold(), value,
               " ".join(label[1].casefold().split()) if label else "")


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def check_values(db, table, column, values):
    # One scan per field. Identifiers come only from SQLite metadata.
    field = quote(column)
    sql = f"SELECT DISTINCT {field} COLLATE BINARY FROM {quote(table)} WHERE {field} IN ({','.join('?' for _ in values)})"
    found = {str(row[0]) for row in db.execute(sql, sorted(values))}
    missing = values - found
    # SQLite applies the column's numeric affinity, e.g. REAL 5.0 matches '5'.
    for v in list(missing):
        if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", v) and db.execute(
            f"SELECT 1 FROM {quote(table)} WHERE {field} COLLATE BINARY = ? LIMIT 1", (v,)
        ).fetchone():
            missing.remove(v)
    variants = defaultdict(list)
    if missing:
        keys = {s.strip().casefold() for s in missing}
        for (v,) in db.execute(f"SELECT {field} FROM {quote(table)} WHERE {field} IS NOT NULL"):
            if isinstance(v, str) and v.strip().casefold() in keys:
                variants[v.strip().casefold()].append(v)
    return {v: sorted(set(variants[v.strip().casefold()])) for v in missing}


def inspect(db, rows):
    columns = defaultdict(list)
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        for col, in db.execute("SELECT name FROM pragma_table_info(?)", (table,)):
            columns[col.casefold()].append((table, col))
    groups = defaultdict(list)
    rules = defaultdict(lambda: defaultdict(set))
    checks = []
    for row in rows:
        gold = defaultdict(set)
        for _, col, value, _ in predicates(row["SQL"]):
            gold[col].add(value)
        for table, col, value, label in predicates(row["evidence"]):
            options = [pair for pair in columns[col] if not table or pair[0].casefold() == table.casefold()]
            item = dict(id=row["question_id"], db=row["db_id"], column=col, value=value,
                        candidates=[t for t, _ in options], reference_values=sorted(gold[col]))
            checks.append(item)
            if len(options) != 1:
                item["status"] = "ambiguous" if options else "unresolved"
                continue
            pair = options[0]
            item.update(table=pair[0], column=pair[1])
            groups[pair].append(item)
            if label:
                rules[pair, label][value].add(item["id"])
    for pair, items in groups.items():
        missing = check_values(db, *pair, {i["value"] for i in items})
        for item in items:
            v = item["value"]
            matches = item["near_matches"] = missing.get(v, [])
            item["status"] = ("exact" if v not in missing else
                              "case" if any(v.casefold()==m.casefold() for m in matches)
                              else "space" if matches else "absent")
    conflicts = [dict(db=rows[0]["db_id"], table=t, column=c, label=label,
                      values={v: sorted(ids) for v, ids in mapping.items()})
                 for ((t,c),label), mapping in rules.items() if len(mapping) > 1]
    return checks, conflicts


def glossary(rows):
    seen = set()
    for r in rows:
        text = r["evidence"].strip()
        if text and text not in seen:
            seen.add(text)
            yield r["db_id"], text


def read_pg():
    from evals.environment.knowledge_db import connect, settings, TARGET
    result = {}
    for tag, name in (("original", settings.PG_DATABASE), ("eval", TARGET)):
        with connect(name) as db:
            result[tag] = set(db.execute("SELECT database_id,description FROM glossary_knowledge").fetchall())
    return result


def audit(pg=False):
    source = (BIRD / "dev.json").read_bytes()
    rows = json.loads(source)
    original = set(glossary(rows))
    norm = lambda x: " ".join(x.split()).casefold()
    blocked = {norm(json.loads(line)["evidence"]) for split in ("dev","test")
               for line in (DATASETS / "bird" / f"{split}.jsonl").read_text(encoding="utf8").splitlines()}
    expected = {"original": original, "eval": {r for r in original if norm(r[1]) not in blocked}}
    libraries = read_pg() if pg else expected
    by_db = defaultdict(list)
    lookup = {}
    for r in rows:
        by_db[r["db_id"]].append(r)
        lookup[r["question_id"]] = (r["db_id"], r["evidence"].strip())
    checks, conflicts = [], []
    for name, group in by_db.items():
        path = BIRD / "dev_databases" / name / f"{name}.sqlite"
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            items, pairs = inspect(db, group)
            checks.extend(items)
            conflicts.extend(pairs)
    for i in checks:
        i["in_eval"] = lookup[i["id"]] in libraries["eval"]
        i["sql_diff"] = bool(i["reference_values"] and i["value"] not in i["reference_values"])
    covered = {lookup[i["id"]] for i in checks}
    counts = {}
    for tag, lib in libraries.items():
        selected = [i for i in checks if lookup[i["id"]] in lib]
        counts[tag] = dict(total=len(lib), covered=len(lib & covered),
                           missing=len(expected[tag]-lib), extra=len(lib-expected[tag]),
                           **{s: len({lookup[i["id"]] for i in selected if i["status"]==s})
                              for s in ("exact","case","space","absent","unresolved","ambiguous")},
                           sql_diff=len({lookup[i["id"]] for i in selected if i["sql_diff"]}))
    return dict(source_sha256=hashlib.sha256(source).hexdigest(), postgres=pg, rows=len(rows),
                databases=len(by_db), counts=counts, checks=checks, conflicts=conflicts,
                unchecked_ids=[qid for qid,key in lookup.items() if key[1] and key not in covered])


def markdown(result):
    mode = "已只读核对 PostgreSQL 术语表" if result["postgres"] else "按导入和留出规则推算，未连接 PostgreSQL"
    lines = ["# BIRD 业务知识体检", "",
             f"{mode}。扫描 {result['rows']} 道题、{result['databases']} 个 SQLite 库。",
             "只检查可提取的等值条件，按库和术语原文去重。同一条术语可以包含多个条件，各列不能相加。",
             "覆盖表示至少提取了一个条件，字段无法唯一定位时跳过取值判定。", "",
             "|范围|总数|覆盖|大小写|首尾空格或同时含大小写差异|未找到值|字段未定位|多表同名|参考 SQL 待核|",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for tag, name in (("original","原库"),("eval","评测库")):
        c = result["counts"][tag]
        lines.append(f"|{name}|"+"|".join(str(c[k]) for k in
            ("total","covered","case","space","absent","unresolved","ambiguous","sql_diff"))+"|")
    if result["postgres"]:
        for tag,c in result["counts"].items():
            lines.append(f"\n{tag} 对照导入规则，缺少 {c['missing']} 条，额外 {c['extra']} 条。额外条目未核值。")
    lines += ["", "优先复核评测库内同时有近似值且参考 SQL 使用该近似值的条件。"
              "参考 SQL 仅按同名列比较，未解析别名、子查询或逻辑关系。未命中也可能是合法空结果。",
              "大小写按二进制精确匹配失败后用 casefold 检查，实际查询还受排序规则影响。", ""]
    def show(x):
        return json.dumps(x,ensure_ascii=False).replace("|","&#124;")
    for status,title in (("case","大小写"),("space","空格"),("absent","未找到值"),
                         ("sql_diff","参考 SQL 同名字段值不同"),("unresolved","字段未定位"),("ambiguous","同名字段")):
        lines += [f"## {title}（按来源题号）","",
                  "|题号|评测库|库 / 表 / 列|知识值|实际近似值|参考 SQL 值|","|---|---|---|---|---|---|"]
        for i in result["checks"]:
            if not (i["sql_diff"] if status=="sql_diff" else i["status"]==status):
                continue
            path = ".".join([i["db"],i.get("table","?"),i["column"]])
            lines.append(f"|{i['id']}|{'是' if i['in_eval'] else '否'}|{path}|"
                         f"`{show(i['value'])}`|`{show(i.get('near_matches',[]))}`|`{show(i['reference_values'])}`|")
        lines.append("")
    lines += ["## 同一术语映射到多个值（待核）",""]
    for c in result["conflicts"]:
        lines.append(f"- {c['db']}.{c['table']}.{c['column']} · {c['label']} → 值与题号 `{show(c['values'])}`")
    return "\n".join(lines)+"\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--postgres", action="store_true")
    args = parser.parse_args()
    result = audit(args.postgres)
    out = Path(__file__).resolve().parents[1] / "runs" / "knowledge_audit"
    out.mkdir(exist_ok=True, parents=True)
    (out / "audit.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    (out / "audit.md").write_text(markdown(result), encoding="utf8")
    print(result["counts"])
