import json
from collections import Counter, defaultdict
from math import ceil


def aggregate(rows):
    samples = defaultdict(list)
    for row in rows:
        for name, values in row.get("retrieval", {}).items():
            for metric in ("recall", "precision"):
                key = f"{name}.{metric}"
                samples.setdefault(key, [])
                if values and values[metric] is not None:
                    samples[key].append(values[metric])
        traj = row.get("trajectory") or {}
        for key in ("protocol_passed", "plan_adherence"):
            if traj.get(key) is not None:
                samples[key].append(traj[key])
    metrics = {k:dict(n=len(v), mean=sum(v)/len(v) if v else None) for k,v in samples.items()}
    totals = {}
    for key in ("chat_calls","embedding_calls","chat_input_tokens","chat_output_tokens",
                "embedding_input_tokens","cost"):
        vals = [(r["execution"] if key=="cost" else (r.get("usage") or {})).get(key) for r in rows]
        totals[key] = sum(vals) if all(x is not None for x in vals) else None
    return metrics, totals


def report(dest, meta, rows):
    valid = [r["sql_grade"]["passed"] for r in rows if r["sql_grade"]["passed"] is not None]
    reasons = Counter(r["sql_grade"]["reason"] for r in rows)
    times = sorted(r["execution"]["duration_ms"] for r in rows if "duration_ms" in r["execution"])
    nodes = defaultdict(list)
    failures = []
    for row in rows:
        path = dest / row["id"] / "trace.jsonl"
        if not path.exists() and "replay_from" in meta:
            path = dest.parent / row["id"] / "trace.jsonl"
        active, first = None, None
        if not path.exists():
            if row["execution"]["status"] != "completed":
                failures.append(dict(id=row["id"], reason=row["sql_grade"]["reason"], first_signal=None))
            continue
        for line in path.read_text(encoding="utf8", errors="replace").splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue  # A killed worker may leave a partial final line.
            if event.get("duration_ms") is not None:
                nodes[event["node"]].append(event["duration_ms"])
            if event["kind"] == "start":
                active = event["node"]
            output = event.get("output") or {}
            markers = output.get("PLAN_EXECUTE_NODE_OUTPUT") if isinstance(output, dict) else {}
            if first is None and (event.get("error") or event["kind"] == "exception" or
                                  any(k.endswith("_error") and v for k,v in (markers or {}).items())):
                first = dict(node=active, seq=event["seq"])
        issues = (row.get("trajectory") or {}).get("issues", [])
        if row.get("trace_error") or issues or row["sql_grade"]["passed"] is False or row["execution"]["status"] != "completed":
            reason = row.get("trace_error") or (issues[0]["reason"] if issues else row["sql_grade"]["reason"])
            failures.append(dict(id=row["id"], reason=reason, first_signal=first or (issues[0] if issues else None)))
    means = {k:round(sum(v)/len(v), 2) for k,v in sorted(nodes.items())}
    metrics, totals = aggregate(rows)
    summary = dict(mode=meta["mode"], total=len(rows), sql_scored=len(valid), metrics=metrics, usage=totals,
                   sql_matched=sum(valid), sql_accuracy=sum(valid)/len(valid) if valid else None,
                   reasons=reasons, node_mean_ms=means,
                   latency_ms={f"p{p}":times[ceil(len(times)*p/100)-1] if times else None for p in [50,95]})
    (dest/"report.json").write_text(json.dumps(dict(summary=summary, tasks=rows, failures=failures), indent=2,
                                               ensure_ascii=False), encoding="utf8")
    title = "Mock 流程测试（不代表模型能力）" if meta["mode"]=="mock" else "SQL 执行结果评测"
    lines = [f"# {title}", "", f"共 {len(rows)} 次，SQL 可判定 {len(valid)} 次，匹配 {sum(valid)} 次。",
             "轨迹分只检查审批与执行规则，最终报告和澄清内容仍须复核。", "",
             "| 任务 | 执行状态 | SQL 判定 | 图耗时 (ms) |", "|---|---|---|---:|"]
    for row in rows:
        e = row["execution"]
        lines.append(f"| {row['id']} | {e['status']} | {row['sql_grade']['reason']} | {e.get('duration_ms','—')} |")
    lines += ["", "## 检索与执行轨迹", "", "| 指标 | 均值 | 有效样本 |", "|---|---:|---:|"]
    for key, stat in metrics.items():
        value = f"{stat['mean']:.2%}" if stat["n"] else "—"
        lines.append(f"| {key} | {value} | {stat['n']} |")
    lines += ["", "## 任务明细", "", "| 任务 | 审批 | 重规划 | 重试 | SQL 调用 | Python 调用 | 规则检查 |",
              "|---|---:|---:|---:|---:|---:|---|"]
    for row in rows:
        t = row.get("trajectory")
        if t:
            calls = t["tool_attempts"]
            lines.append(f"| {row['id']} | {t['approvals']} | {t['replans']} | {t['retries']} | "
                         f"{calls['sql']} | {calls['python']} | {'通过' if t['protocol_passed'] else '异常'} |")
    lines += ["", "## 模型用量与估算成本", "", "任一任务缺失对应数据时，合计显示 —。", ""]
    lines += [f"- {key}  {value if value is not None else '—'}" for key,value in totals.items()]
    lines += ["", "## 节点平均耗时", ""] + [f"- {k}  {v} ms" for k,v in means.items()]
    if failures:
        lines += ["", "## 失败任务与首个异常信号", ""]
        for case in failures:
            signal = case["first_signal"]
            where = f"{signal['node']}（事件 {signal['seq']}）" if signal else "待分析"
            lines.append(f"- {case['id']} · {case['reason']} · {where}")
    (dest/"report.md").write_text("\n".join(lines)+"\n", encoding="utf8")
