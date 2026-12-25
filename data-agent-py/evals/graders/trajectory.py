"""Offline checks for the approval, dispatch and recovery protocol."""
import json

TOOLS = {"SQL_GENERATE_NODE", "PYTHON_GENERATE_NODE", "REPORT_GENERATOR_NODE"}


def trajectory(task, events):
    if not any(e["kind"] in ("start", "update", "simulated_approval") for e in events):
        return None
    pending = consent = proposed = dispatch = None
    plan = []
    version = done = reviews = retries = changes = 0
    decisions = []
    issues = []
    sql_ready = report = clarification = False
    executed = {"sql": 0, "python": 0}
    successful = {"sql": 0, "python": 0}

    def flag(reason):
        issues.append(dict(seq=e.get("seq"), node=e.get("node"), reason=reason))

    for e in events:
        kind, node = e["kind"], e.get("node")
        if kind == "simulated_approval":
            consent = e.get("approval_id")
            if not pending or pending != consent or e.get("version") != version+1:
                flag("stale_approval")
        if kind == "start" and node in TOOLS:
            data = e.get("inputs") or {}
            if pending or dispatch != node or data.get("PLAN_VERSION") != version:
                flag("unauthorized_worker")
            if node == "PYTHON_GENERATE_NODE" and not sql_ready:
                flag("python_without_sql")
            index = data.get("PLAN_CURRENT_STEP", 0)
            if 1 <= index <= len(plan):
                active = json.loads(data["PLANNER_NODE_OUTPUT"])["execution_plan"][index-1]
                if active != plan[index-1]:
                    flag("instruction_changed")
            else:
                flag("invalid_step")
            dispatch = None
        if kind != "update" or node == "__interrupt__":
            continue
        out = e.get("output") or {}
        if node == "FEASIBILITY_ASSESSMENT_NODE":
            clarification = "《需要澄清》" in out.get("FEASIBILITY_ASSESSMENT_NODE_OUTPUT","")
        elif node in ("PLANNER_NODE", "REPLANNER_NODE"):
            changes += int(node=="REPLANNER_NODE")
            pending, proposed, consent = out.get("APPROVAL_ID"), out.get("PENDING_PLAN"), None
            if not pending or not proposed:
                flag("missing_candidate")
        elif node == "HUMAN_FEEDBACK_NODE" and out.get("APPROVED_PLAN"):
            if (not pending or consent != pending or out["APPROVED_PLAN"] != proposed
                    or out.get("PLAN_VERSION") != version+1):
                flag("approval_mismatch")
                continue
            version += 1
            reviews += 1
            plan = json.loads(proposed)["execution_plan"]
            done = out["COMPLETED_STEPS"]
            pending = consent = proposed = None
        elif node == "SUPERVISOR_NODE":
            dispatch = out.get("PLAN_NEXT_NODE")
            if pending or not version:
                flag("dispatch_before_approval")
            progress = out.get("COMPLETED_STEPS", done)
            if progress not in (done, done+1):
                flag("invalid_progress")
            done = progress
            if dispatch in TOOLS:
                index = out.get("PLAN_CURRENT_STEP")
                valid = bool(not pending and index == done+1 and 1 <= index <= len(plan)
                             and plan[index-1]["tool_to_use"] == dispatch)
                decisions.append(valid)
                if not valid:
                    flag("plan_deviation")
                retries += int(bool(out.get("RETRY_COUNT")))
        elif node in ("SQL_EXECUTE_NODE", "PYTHON_EXECUTE_NODE"):
            tool = "sql" if node == "SQL_EXECUTE_NODE" else "python"
            suffix = "_sqlexec_skipped" if tool=="sql" else "_pyexec_skipped"
            if not any(k.endswith(suffix) for k in out.get("PLAN_EXECUTE_NODE_OUTPUT", {})):
                executed[tool] += 1
                if tool == "sql":
                    sql_ready = "SQL_EXECUTE_OUTPUT" in out
                    successful[tool] += int(sql_ready)
                else:
                    successful[tool] += int(bool((out.get("PYTHON_EXECUTE_NODE_OUTPUT") or {}).get("success")))
        elif node == "REPORT_GENERATOR_NODE":
            report = bool(out.get("REPORT_GENERATOR_NODE_OUTPUT"))
    rules = task.grading_rules
    if rules.kind == "clarification":
        if not clarification or any(executed[t] for t in rules.forbidden_tools):
            flag("clarification_contract")
    elif rules.require_report and not report:
        flag("missing_report")
    if pending:
        flag("unresolved_approval")
    return dict(protocol_passed=not issues, issues=issues, approvals=reviews, replans=changes,
                retries=retries, tool_attempts=executed, tool_successes=successful,
                plan_adherence=sum(decisions)/len(decisions) if decisions else None,
                dispatches=len(decisions), report_present=report, clarification=clarification)
