"""人工审核闭环的端到端测试（Human-in-the-Loop）。

流程：
  第 1 次请求  → 图跑到人工审核前停下 → 服务端回 input-required
  后续请求     → 带着同一个 taskId + 确认结果 → 从断点续跑

  【为什么会来回好几轮】
    每次"拒绝"都会让 Planner 重新做一份计划，而新计划**同样需要人确认**。
    所以一轮拒绝之后还会再停一次，直到用户点头（或返工满 3 次熔断）。

用法：
    python -m scripts.a2a_hitl_test                       # 直接批准
    python -m scripts.a2a_hitl_test --reject "改一下"      # 先拒绝一次，再批准
"""

import argparse
import json

import httpx

URL = "http://localhost:9933/a2a/jsonrpc"
QUESTION = "highest eligible free rate for K-12 students in Alameda County"
DB = "california_schools"


def send(message: dict, label: str) -> tuple[str | None, str | None, list[str], str | None]:
    """发一次请求，打印事件流，返回 (task_id, context_id, 状态列表)。

    【为什么两个 id 都要记住】
      续同一个任务时，A2A 要求同时带上 taskId 和 contextId。
      只带 taskId 的话，SDK 会给这次请求**新生成一个 contextId**，
      而任务里记的是旧的——SDK 检测到不一致会直接报错：
        "Context in event doesn't match TaskManager ..."
      前端的 @a2a-js/sdk 两个都传，所以没这个问题。
    """
    body = {
        "jsonrpc": "2.0",
        "id": "1",
        "method": "message/stream",
        "params": {"message": message},
    }
    print(f"\n{'=' * 60}")
    print(f"{label}")
    print("=" * 60)

    task_id: str | None = None
    context_id: str | None = None
    states: list[str] = []

    approval_id = None
    with httpx.stream("POST", URL, json=body, timeout=600) as response:
        for raw in response.iter_lines():
            if not raw.startswith("data:"):
                continue
            payload = raw[len("data:") :].strip()
            if not payload:
                continue
            try:
                obj = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if "error" in obj:
                print(f"  [ERROR] {obj['error']}")
                continue

            result = obj.get("result", {})
            kind = result.get("kind")

            # taskId / contextId 可能出现在多种事件里，见到就记住
            if isinstance(result.get("taskId"), str) and result["taskId"]:
                task_id = task_id or result["taskId"]
            if isinstance(result.get("contextId"), str) and result["contextId"]:
                context_id = context_id or result["contextId"]
            if isinstance(result.get("id"), str) and result["id"]:
                task_id = task_id or result["id"]

            if kind == "artifact-update":
                info = result["artifact"].get("metadata", {}).get("planning", {})
                approval_id = info.get("approvalId") or approval_id
                print(f"  artifact  {result['artifact'].get('name')}")
            elif kind == "status-update":
                state = result["status"]["state"]
                states.append(state)
                print(f"  status    {state}")
            else:
                print(f"  {kind}")

    return task_id, context_id, states, approval_id


def main() -> None:
    parser = argparse.ArgumentParser(description="人工审核闭环测试")
    parser.add_argument(
        "--reject", metavar="反馈", help="先拒绝一次并给出修改意见，之后自动批准"
    )
    parser.add_argument("--max-rounds", type=int, default=4, help="最多确认几轮，防死循环")
    args = parser.parse_args()

    # ---------- 第 1 次请求 ----------
    task_id, context_id, states, approval_id = send(
        {
            "messageId": "m1",
            "role": "user",
            "kind": "message",
            "metadata": {"databaseId": DB},
            "parts": [{"kind": "text", "text": QUESTION}],
        },
        "第 1 次请求（预期：跑到人工审核前停下）",
    )

    print()
    print(f"  taskId = {task_id}")
    print(f"  contextId = {context_id}")
    print(f"  判断：{'OK 正确停在等待确认' if 'input-required' in states else 'FAIL 没有停在 input-required'}")
    if not task_id:
        raise SystemExit("没拿到 taskId，没法续跑")

    # ---------- 后续请求：每收到一次 input-required 就发一次确认 ----------
    # 第一轮按 --reject 走（默认直接批准），之后一律批准，直到跑完
    pending_reject = args.reject

    for round_no in range(2, args.max_rounds + 2):
        approved = pending_reject is None
        feedback = "用户确认继续执行" if approved else pending_reject
        pending_reject = None  # 只在第一轮拒绝，后面都批准

        _, _, states, approval_id = send(
            {
                "messageId": f"m{round_no}",
                "role": "user",
                "kind": "message",
                "taskId": task_id,          # ★ 关键：每次都带同一个 taskId
                "contextId": context_id,    # ★ 关键：contextId 也要带（前端就是这么发的）
                "metadata": {
                    "databaseId": DB,
                    "confirmationApproved": approved,
                    "approvalId": approval_id,
                    "confirmationFeedback": feedback,
                },
                "parts": [{"kind": "text", "text": feedback}],
            },
            f"第 {round_no} 次请求（{'批准' if approved else '拒绝：' + feedback[:30]}）",
        )

        if "completed" in states:
            print()
            print(f"  判断：OK 跑完了（共 {round_no} 轮）")
            return
        if "input-required" not in states:
            print()
            print(f"  判断：FAIL 既没完成也没等待确认，状态={states}")
            return

    print()
    print(f"  判断：达到最大轮数 {args.max_rounds} 仍未完成")


if __name__ == "__main__":
    main()
