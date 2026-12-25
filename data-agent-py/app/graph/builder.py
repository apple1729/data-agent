"""图的装配：把 14 个节点和条件边连成一张图。

对应 Java 版的 GraphConfiguration#dataAgentMainGraph。

【整体形状】
    召回段（一条直线，走完不回头）：
      START → 证据召回 → 表结构召回 → 表关系推理 → 可行性评估
                                                        ↓ 条件边
                                            【不能分析】→ END
                                                        ↓
    规划段（一条直线）：
      做计划 → 人工审核 ──条件边──【拒绝】→ 回到做计划
                        └─【批准/熔断】→ 主管调度 或 END

    执行段（围着主管转圈）：
      主管调度 ──条件边──┬→ 生成SQL → 执行SQL ──────────┐
                        ├→ 生成Python → 执行 → 解读 ──┤ 每轮干完
                        ├→ 生成报告 → END              │ 都回到主管
                        └→ END                         │
                        ↑______________________________|
"""

from langgraph.graph import END, START, StateGraph
from langgraph.checkpoint.memory import MemorySaver

from app.graph.edges import feasibility_edge, human_feedback_edge, supervisor_edge
from app.graph.node_names import END_ARTIFACT_NAME, GraphNode
from app.graph.nodes import (
    evidence_recall_node,
    feasibility_node,
    human_feedback_node,
    planner_node,
    replanner_node,
    python_analyze_node,
    python_execute_node,
    python_generator_node,
    report_generator_node,
    scheme_recall_node,
    sql_execute_node,
    sql_generator_node,
    supervisor_node,
    table_relation_node,
)
from app.graph.state import AgentState


def build_graph() -> StateGraph:
    """装配图（还没编译）。"""
    graph = StateGraph(AgentState)

    # ---------- 1) 注册 14 个节点 ----------
    graph.add_node(GraphNode.EVIDENCE_RECALL, evidence_recall_node)
    graph.add_node(GraphNode.SCHEMA_RECALL, scheme_recall_node)
    graph.add_node(GraphNode.TABLE_RELATION, table_relation_node)
    graph.add_node(GraphNode.FEASIBILITY_ASSESSMENT, feasibility_node)
    graph.add_node(GraphNode.REPLANNER, replanner_node)
    graph.add_node(GraphNode.PLANNER, planner_node)

    graph.add_node(GraphNode.HUMAN_FEEDBACK, human_feedback_node)
    graph.add_node(GraphNode.SUPERVISOR, supervisor_node)
    graph.add_node(GraphNode.SQL_GENERATION, sql_generator_node)
    graph.add_node(GraphNode.SQL_EXECUTION, sql_execute_node)
    graph.add_node(GraphNode.PYTHON_GENERATION, python_generator_node)
    
    graph.add_node(GraphNode.PYTHON_EXECUTION, python_execute_node)
    graph.add_node(GraphNode.PYTHON_ANALYSIS, python_analyze_node)
    graph.add_node(GraphNode.REPORT_GENERATION, report_generator_node)

    # ---------- 2) 召回段：一条直线 ----------
    graph.add_edge(START, GraphNode.EVIDENCE_RECALL)
    graph.add_edge(GraphNode.EVIDENCE_RECALL, GraphNode.SCHEMA_RECALL)
    graph.add_edge(GraphNode.SCHEMA_RECALL, GraphNode.TABLE_RELATION)
    graph.add_edge(GraphNode.TABLE_RELATION, GraphNode.FEASIBILITY_ASSESSMENT)

    # ---------- 3) 条件边一：能做数据分析吗 ----------
    graph.add_conditional_edges(
        GraphNode.FEASIBILITY_ASSESSMENT,
        feasibility_edge,
        {
            GraphNode.PLANNER: GraphNode.PLANNER,   # 能做 → 去做计划
            END_ARTIFACT_NAME: END,                 # 做不了 → 收工
        },
    )

    # ---------- 4) 规划段 ----------
    graph.add_edge(GraphNode.REPLANNER, GraphNode.HUMAN_FEEDBACK)
    graph.add_edge(GraphNode.PLANNER, GraphNode.HUMAN_FEEDBACK)

    # ---------- 5) 条件边二：人工审核后去哪 ----------
    graph.add_conditional_edges(
        GraphNode.HUMAN_FEEDBACK,
        human_feedback_edge,
        {
            GraphNode.REPLANNER: GraphNode.REPLANNER,
            GraphNode.SUPERVISOR: GraphNode.SUPERVISOR,   # 批准 → 去干活
            GraphNode.PLANNER: GraphNode.PLANNER,         # 拒绝 → 重新做计划
            END_ARTIFACT_NAME: END,                       # 返工超限 → 收工
        },
    )

    # ---------- 6) 条件边三：主管派活 ----------
    graph.add_conditional_edges(
        GraphNode.SUPERVISOR,
        supervisor_edge,
        {
            GraphNode.REPLANNER: GraphNode.REPLANNER,
            GraphNode.SQL_GENERATION: GraphNode.SQL_GENERATION,
            GraphNode.PYTHON_GENERATION: GraphNode.PYTHON_GENERATION,
            GraphNode.REPORT_GENERATION: GraphNode.REPORT_GENERATION,
            END_ARTIFACT_NAME: END,
        },
    )

    # ---------- 7) 执行段的固定连线 ----------
    graph.add_edge(GraphNode.SQL_GENERATION, GraphNode.SQL_EXECUTION)
    graph.add_edge(GraphNode.SQL_EXECUTION, GraphNode.SUPERVISOR)     # 干完回主管
    graph.add_edge(GraphNode.PYTHON_GENERATION, GraphNode.PYTHON_EXECUTION)
    graph.add_edge(GraphNode.PYTHON_EXECUTION, GraphNode.PYTHON_ANALYSIS)
    graph.add_edge(GraphNode.PYTHON_ANALYSIS, GraphNode.SUPERVISOR)   # 干完回主管
    graph.add_edge(GraphNode.REPORT_GENERATION, END)

    return graph


# 跨请求共享的检查点存储（模块级，全局唯一）
_checkpointer = MemorySaver()


def compile_graph():
    """编译成可执行的图（带人工审核的中断能力）。

    【checkpointer 是干什么的】
      没有它的话，图跑到一半"停下"就没有下一步了——因为没有任何地方
      记着"跑到哪了"。加上它之后，每次执行的状态都会被存下来，
      下次拿同一个 thread_id 就能从断点继续。

      这里用的是**内存版**（和 A2A 的 InMemoryTaskStore 一致）：
      服务重启就丢。想持久化可以换成 SqliteSaver / PostgresSaver——
      换法只是把这个对象换掉，其余代码不用动。

    【interrupt_before 是干什么的】
      在指定节点**执行之前**停下来。这里指定人工审核节点，
      所以流程会停在"计划已经生成、但还没经过用户确认"这个位置。
      用户的回话注入状态后，从这一步继续跑。

    【为什么要用模块级变量】
      检查点存储必须在多次请求之间共享——用户点"同意"是**另一个 HTTP 请求**，
      如果每次 compile 都新建一个空的存储，那次请求就找不到断点了。
    """
    return build_graph().compile(
        checkpointer=_checkpointer,
        interrupt_before=[GraphNode.HUMAN_FEEDBACK],
    )
