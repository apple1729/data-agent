"""Compare ranked candidates and final schema against explicit annotations."""
import json


def coverage(expected, candidates, k=None):
    if not expected or candidates is None:
        return None
    wanted = {x.casefold() for x in expected}
    ranked = candidates[:k]
    if any(not isinstance(x, str) or not x for x in ranked):
        return None
    actual = {x.casefold() for x in ranked}
    hits = len(wanted & actual)
    return dict(recall=hits/len(wanted), precision=hits/len(actual) if actual else None,
                missed=sorted(wanted - actual), extra=sorted(actual - wanted))


def retrieval(task, events):
    tables = getattr(task, "expected_tables", [])
    columns = getattr(task, "expected_columns", [])
    ranked, final = {}, {}
    for e in events:
        if e["kind"] == "retrieval":
            ranked = e
        if e["kind"] == "update" and e.get("node") == "TABLE_RELATION_NODE":
            schema = (e.get("output") or {}).get("TABLE_RELATION_OUTPUT")
            if schema:
                parsed = json.loads(schema) if isinstance(schema, str) else schema
                if "dbTables" in parsed:
                    final["tables"] = [t["name"] for t in parsed["dbTables"]]
                    final["columns"] = [t["name"]+"."+c["name"] for t in parsed["dbTables"]
                                        for c in t["columns"]]
    return {
        **{f"table@{k}": coverage(tables, ranked.get("tables"), k) for k in (1,3,10)},
        "column@30": coverage(columns, ranked.get("columns"), 30),
        "final_tables": coverage(tables, final.get("tables")),
        "final_columns": coverage(columns, final.get("columns")),
    }
