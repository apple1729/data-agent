# Data Agent

> **Multi-Agent Analytics, End-to-End Automated.**
> 一个基于多节点 AI Agent 协作的端到端数据分析平台：自然语言进，可执行 SQL / Python 出，自动生成 Markdown 分析报告。

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python" />
  <img src="https://img.shields.io/badge/LangGraph-0.2%2B-1C3C3C" />
  <img src="https://img.shields.io/badge/Vue-3.5-42B883?logo=vuedotjs" />
  <img src="https://img.shields.io/badge/Element%20Plus-2.13-409EFF" />
  <img src="https://img.shields.io/badge/PostgreSQL%20%2B%20pgvector-pg16-336791?logo=postgresql" />
  <img src="https://img.shields.io/badge/A2A%20Protocol-0.3.x-8A2BE2" />
</p>

---

## 项目亮点

- **端到端 Multi-Agent 编排**：基于 [LangGraph](https://github.com/langchain-ai/langgraph) 构建的 **14 节点 / 4 阶段 DAG** —— 从「证据召回 → Schema 召回 → 表关系推理 → 可行性评估 → 任务规划 → Supervisor 调度 → SQL/Python/Report 执行」全链路可观测。
- **Supervisor-Orchestrated 多智能体架构**：上层 LLM Supervisor 只按已批准的计划逐步派单，出错时原步重试（最多 2 次），要改计划必须重新提交人工审批；下层 **SQL Sub-Agent / Python Sub-Agent / Report Sub-Agent** 三路 Worker 通过 Dispatch Bus 分派、Feedback Bus 回灌，自带循环熔断（`MAX_ITERATIONS=12`）。
- **Human-in-the-Loop 可介入**：Planner 节点产出可解释的候选计划，`HUMAN_FEEDBACK_NODE` 显式承接「批准 / 退回 / 终止」，退回的初始计划回到 Planner、退回的计划变更回到 Replanner 重新规划，避免 Agent 一条道走到黑。
- **三层知识体系（Schema + 业务术语 + 历史问答）**：业务关系表 + `pgvector` 向量库混合检索；表 / 列 / Glossary / Question 四类向量按 `vectorType + databaseId` 精准过滤召回，告别「一把梭塞 prompt」。
- **双引擎执行（SQL · Python）**：复杂指标走 SQL，统计 / 透视走 Python Docker 沙箱，并由 Python 分析节点解读结果；图表由报告节点输出 ECharts 配置。
- **原生 A2A 协议接入**：Python `a2a-sdk` 提供 JSON-RPC / SSE Transport，前端 `@a2a-js/sdk` 直连，**Live Streaming** 推送每个节点输出。
- **可视化运行流水线**：前端实时绘制 System DAG，节点高亮、阶段进度、决策分支一目了然，节点级 Trace 完整可回放。
- **一键 Docker 启动**：`pgvector/pgvector:pg16` + 自动初始化 SQL，零手工建表；BIRD-SQL 基准数据集（11 库 / 1534 题）的题目和表结构已随仓库提供，业务库需另外下载。

---

## 系统架构

### 端到端多节点 Agent 编排图

> 4 个阶段 / 14 个节点，覆盖「知识召回 → 可行性评估 → 规划与人工审批 → Supervisor 多 Agent 执行」全链路。
> 实线是固定连线，虚线是条件分支，与 [`builder.py`](./data-agent-py/app/graph/builder.py) 一致。

```mermaid
flowchart TD
  START([START])

  subgraph S1["阶段一 · 知识召回"]
    EVIDENCE_RECALL["证据召回"]
    SCHEMA_RECALL["表结构召回"]
    TABLE_RELATION["表关系推理"]
  end

  subgraph S2["阶段二 · 可行性评估"]
    FEASIBILITY_ASSESSMENT["可行性评估"]
  end

  subgraph S3["阶段三 · 规划与人工审批"]
    PLANNER["任务规划"]
    REPLANNER["计划变更"]
    HUMAN_FEEDBACK["人工审批（图在这里暂停）"]
  end

  subgraph S4["阶段四 · Supervisor 多 Agent 执行"]
    SUPERVISOR["Supervisor 调度"]
    SQL_GENERATION["SQL 生成"]
    SQL_EXECUTION["SQL 执行"]
    PYTHON_GENERATION["Python 生成"]
    PYTHON_EXECUTION["Python 沙箱执行"]
    PYTHON_ANALYSIS["Python 结果解读"]
    REPORT_GENERATION["报告生成"]
  end

  FINISH([END])

  START --> EVIDENCE_RECALL
  EVIDENCE_RECALL --> SCHEMA_RECALL
  SCHEMA_RECALL --> TABLE_RELATION
  TABLE_RELATION --> FEASIBILITY_ASSESSMENT
  FEASIBILITY_ASSESSMENT -.->|"可以分析"| PLANNER
  FEASIBILITY_ASSESSMENT -.->|"需要澄清或闲聊"| FINISH

  PLANNER --> HUMAN_FEEDBACK
  REPLANNER --> HUMAN_FEEDBACK
  HUMAN_FEEDBACK -.->|"批准"| SUPERVISOR
  HUMAN_FEEDBACK -.->|"退回初始计划"| PLANNER
  HUMAN_FEEDBACK -.->|"退回计划变更"| REPLANNER
  HUMAN_FEEDBACK -.->|"终止任务"| FINISH

  SUPERVISOR -.->|"查数据"| SQL_GENERATION
  SUPERVISOR -.->|"做统计"| PYTHON_GENERATION
  SUPERVISOR -.->|"写报告"| REPORT_GENERATION
  SUPERVISOR -.->|"申请改计划"| REPLANNER
  SUPERVISOR -.-> FINISH
  SQL_GENERATION --> SQL_EXECUTION
  SQL_EXECUTION --> SUPERVISOR
  PYTHON_GENERATION --> PYTHON_EXECUTION
  PYTHON_EXECUTION --> PYTHON_ANALYSIS
  PYTHON_ANALYSIS --> SUPERVISOR
  REPORT_GENERATION --> FINISH
```

- Supervisor 只派发已批准计划里的步骤。子 Agent 出错时原步重试，最多 2 次；需要改计划时转给 Replanner，改好的计划要重新审批。
- Supervisor 最多调度 12 轮，超过就终止任务。
- `SUPERVISOR → END` 在图里注册了，但现有派单逻辑不会走到：执行阶段正常结束时，最后一步都是生成报告。

### 技术栈一览

| 层 | 技术 |
| --- | --- |
| **Agent 编排** | Python 3.11+ · LangGraph · A2A SDK |
| **大模型 / 向量** | DashScope OpenAI 兼容模式（`deepseek-v4-pro` · `text-embedding-v4` 1024d） |
| **后端** | FastAPI · SQLAlchemy · PostgreSQL |
| **存储** | PostgreSQL 16 + pgvector（HNSW · COSINE） |
| **Python 沙箱** | Docker + Python 数据分析镜像 |
| **前端** | Vue 3.5 · Vite 7 · Pinia · Element Plus · `@a2a-js/sdk` · md-editor-v3 |
| **数据集** | BIRD-SQL Dev (11 业务库 / 1534 QA 对) |

> 详细数据建模与向量化流程请见 [DATA.md](./DATA.md)。

---

## 快速安装与启动

### 0. 前置条件

- **Docker Desktop**（启动 PostgreSQL + pgvector）
- **Python 3.11–3.13**
- **Node.js 20.19+ / 22.12+** & **pnpm**
- 一份 DashScope API Key（或任何 OpenAI 兼容服务）

### 1. 克隆仓库

```bash
git clone <your-repo-url> data-agent
cd data-agent
```

### 2. 启动数据库（pgvector）

```bash
docker compose up -d
```

首次启动会自动：
1. 拉取 `pgvector/pgvector:pg16` 镜像
2. 创建数据库 `data_agent`（`postgres` / `postgres`）
3. 顺序执行 `init-pgvector.sql` → `database.sql`，自动建好 5 张业务表（`vector_store` 在第 7 步导入数据时创建）

> 详细启动 / 验证 / 排错见 [DOCKER.md](./DOCKER.md)。

### 3. 安装 Python 依赖

```bash
cd data-agent-py
python -m venv .venv

# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -e .
```

> 第 4、7、8 步的命令都在 `data-agent-py` 目录、激活虚拟环境后执行。

### 4. 构建 Python 沙箱镜像

> Python Sub-Agent 写的代码在断网的 Docker 容器里执行。镜像需要自己构建一次（约 250MB，预装 pandas / numpy / scipy），没有它 Python 步骤会失败。

```bash
docker build -t data-agent-python-sandbox:latest docker/python-sandbox
```

想换回完整的 Anaconda 镜像（3GB+），在下一步的 `.env` 里设置
`DATA_AGENT_PYTHON_DOCKER_IMAGE=continuumio/anaconda3:latest` 即可，不用改代码。

### 5. 配置大模型 API Key

复制 [data-agent-py/.env.example](./data-agent-py/.env.example) 为 `data-agent-py/.env`，
并填写 `DASHSCOPE_API_KEY`。

### 6. 下载 BIRD 业务库

> 生成的 SQL 会在 BIRD 的 11 个 SQLite 业务库上真实执行。库文件太大，没有随仓库提供；缺了它们，SQL 步骤会因为找不到数据库文件而失败。

1. 下载 [BIRD 官方](https://bird-bench.github.io/) dev 数据集（约 350 MB）：<https://bird-bench.oss-cn-beijing.aliyuncs.com/dev.zip>
2. 解压后得到 `dev_20240627/`，把里面的 `dev_databases.zip` 再解压到 `data-agent-py/data/bird/`（解压后约 1.4 GB）
3. 确认最终路径是 `data-agent-py/data/bird/dev_databases/<库名>/<库名>.sqlite`，例如 `dev_databases/california_schools/california_schools.sqlite`

### 7. 灌入示例数据集（首次必做）

> 使用 BIRD-SQL Dev 数据集，自动生成 schema / glossary / question 三类知识 + 向量。`vector_store` 也在这一步创建，跳过的话提问会直接失败。

```bash
python -m scripts.ingest_bird
```

> 重复执行会先清空已有数据再重新导入。数据来源、字段语义、向量元数据规则参见 [DATA.md](./DATA.md)。

### 8. 启动后端

```bash
python -m app.main
# 服务端口：http://localhost:9933
```

### 9. 启动前端

另开一个终端，在仓库根目录执行：

```bash
cd data-agent-frontend
pnpm install
pnpm dev
# 访问：http://localhost:3500
```

前端已通过 Vite 代理把 `/api/*` 转发到 `http://localhost:9933`，无需额外跨域配置。

### 10. 体验

打开 [http://localhost:3500](http://localhost:3500)，点击 **Launch Workspace / Start Analyzing**：
1. 用自然语言提问（例："列出加州减免率最高的 10 所学校"）
2. 观察右侧 **DAG MINI-MAP** 实时点亮节点
3. 在人工审批阶段批准计划、退回修改或终止任务
4. 等待 SQL / Python 执行 + Markdown 报告生成

---

## 仓库结构

```
data-agent/
├── data-agent-py/               # Python 后端（LangGraph / A2A / 知识库）
│   ├── app/
│   │   ├── graph/nodes/         # 14 个 Graph 节点实现
│   │   ├── graph/edges.py       # 条件路由边
│   │   ├── a2a/                 # A2A 协议适配
│   │   └── db/                  # 数据模型与 PostgreSQL 初始化 SQL
│   ├── evals/                   # 离线评测（数据集 / 评分 / 报告）
│   └── tests/                   # 后端测试
├── data-agent-frontend/         # Vue 3 前端（DAG 可视化 / Live Trace）
├── docker-compose.yml           # pgvector 一键启动
├── DOCKER.md                    # 数据库容器说明
├── DATA.md                      # 数据建模与向量化说明
└── README.md
```

---

## 延伸阅读

- 数据库容器与排错：[DOCKER.md](./DOCKER.md)
- 数据集 / Schema / 向量化全流程：[DATA.md](./DATA.md)
- Graph 节点编排入口：[`builder.py`](./data-agent-py/app/graph/builder.py)
- Supervisor 决策实现：[`supervisor.py`](./data-agent-py/app/graph/nodes/supervisor.py)

---

## License

本项目仅供学习与研究使用。BIRD-SQL 数据集版权归原作者所有。
