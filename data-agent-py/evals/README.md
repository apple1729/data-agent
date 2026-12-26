# DataAgent 离线评测数据集

所有命令在 `data-agent-py` 下运行，使用项目 Python 3.11–3.13 环境。check、grade 和 estimate 不调用模型。run 默认使用 Mock，只有显式指定 live 和 --allow-paid 才会向模型服务发出请求。

## 命令行评测

```powershell
# 从仓库根目录进入项目
Set-Location .\data-agent-py
# 先运行一道已标注的题，随后跑全部开发样本
.\.venv\Scripts\python.exe -m evals run --task club_join_001
.\.venv\Scripts\python.exe -m evals run --workers 2 --repeat 1 --timeout 120
# 从 BIRD 留出题中选择第 1313 题，使用独立的 SQL 评分规则
.\.venv\Scripts\python.exe -m evals run --dataset bird --task bird_1313
# 将下面的 ID 替换成 runs 下的原始目录名
.\.venv\Scripts\python.exe -m evals grade --run-id <RUN_ID>
# 估算真实运行的请求数。可用 --chat-cost 和 --embedding-cost 传入同币种的每请求平均费用
.\.venv\Scripts\python.exe -m evals estimate --dataset bird --split dev --limit 50
# 确认费用、模型配置、Docker 和隔离库后才运行以下付费命令
.\.venv\Scripts\python.exe -m evals run --dataset bird --task bird_1313 --mode live --allow-paid
```

默认 curated 开发集是 4 条人工标注样本。--dataset bird 使用 200 道开发题或 --split test 的 100 道独立题。--limit 按文件顺序截取，不能代表完整分布。BIRD 仅使用题目和库名作答，不额外注入原题 evidence。Mock 替换召回与模型回复，保留真实图、人工中断、SQL 执行和审批恢复。模拟 SQL 只覆盖少数场景，其他输入可能返回 SELECT 1。Mock 结果不得当作模型基线。

每次运行存入 evals/runs，包含 manifest.json、report.md、report.json。每个任务目录有 task.json、trace.jsonl、execution.json、result.json、worker.log。轨迹记录节点输入、输出增量、观察到的耗时、审批事件，以及真实模型的原始回复（不记录提示词），可能包含业务记录，目录已忽略提交，请仅在本地保管。grade 读取存档的执行结果及任务，校验数据库快照指纹，另存 regrade 子目录。

评分只衡量 SQL 结果。比较列的位置和数量，忽略列别名，保留 NULL 和重复次数。人工题按 ordered 控制行序，BIRD 用 ORDER BY 文本启发式判断，嵌套排序等复杂情况需要复核。超过 10000 行或超过 400 行的无序近似匹配会标为不可判定。多次成功查询、澄清题和运行故障单独列出，不计入 SQL 匹配率。节点耗时取 tasks 开始和结束事件的接收时间差。模型 usage、实际成本和完整任务成功率尚未采集。

每次尝试在独立进程内运行，只读访问临时 SQLite 副本。默认模拟批准评测中的初始计划及变更，要求澄清的题遇到审批就停止。live 运行前自动核验 PostgreSQL 的隔离库。--timeout 限制子进程，默认最多 180 秒，不含快照准备和评分。并发范围 1–4。estimate 按一次审批、一次 SQL 和一次报告的正常路径计算，未计重试、Python、重规划和服务内部重试，不是费用上限。

## 检索、调度与版本对比

查看 report.json 中每个任务的 retrieval、trajectory 和 usage。grade 使用原始 trace.jsonl 离线重算。无法补采旧轨迹缺失的向量候选名称或 SDK 用量。

* 检索按任务标注评分。表取前 1、3、10 条，字段取前 30 条，最终 Schema 单独计算。名称忽略大小写，取前 K 后去重。召回率为命中数除以标注数，精确率为命中数除以返回项数。字段只衡量已标注的必要字段，不能覆盖所有可替代 SQL 写法。无标注、Mock 未检索或 UUID 无法解析时不评分。报告均值只纳入有数据的任务，n 是有效样本数。
* 调度遵守率为按批准顺序派发正确工具的次数除以工具派发次数。规则检查另外核对审批编号、计划内容与版本、Worker 指令、Python 前置 SQL、报告存在性及澄清限制。通过检查仅表示记录符合这些规则。任务内重试和调整次数分开统计。
* Live 的调用次数按 SDK create 调用统计，内部 HTTP 重试不单独计数。Token 从响应 usage 读取。可在 live 命令追加 --prices 并依次给出每百万聊天输入、聊天输出、嵌入输入 Token 的单价。估算成本为三项用量与单价乘积之和除以一百万，不含阶梯价和缓存优惠。价格或所需数据缺失时显示 —。Mock 没有真实用量。
* 对比命令为 `python -m evals compare --base <旧运行ID> --candidate <新运行ID>`。仅比较相同模式、题目、评分规则、重复序号、数据库快照的可判定 SQL 结果。输出在新实验的 compare 子目录。comparison.md 开头的匹配次数以输入一致的全部样本为分母，崩溃和未评分的算没匹配，所以修好的崩溃也能看出来。comparison.json 区分 improvement、regression、stable_pass、stable_fail 以及无法配对、输入变化和未评分的样本。请另行核对两次实验模型和其他参数是否符合对照设计。两次评测要用同一个 Python 环境：数据库快照的指纹里含有 SQLite 版本号，版本不同会全部标成 inputs_changed。评测 `eval-v1`、`eval-v2` 和 `eval-v3` 三个分支的完整步骤见 [COMPARE.md](./COMPARE.md)。

## BIRD 留出集和评测库

下列维护命令在 data-agent-py 目录下单独运行，使用项目虚拟环境和本机 PostgreSQL。它们与离线 check 分开，不调用模型。

```powershell
# 已建库时只做一致性核验。运行真实评测前先执行，失败时停止
.\.venv\Scripts\python.exe -m evals.environment.build_eval_db
# 在新的子进程验证数据库路由并编译图，不执行任务
.\.venv\Scripts\python.exe -m evals.environment.agent
```

仅在重新制作数据集时按顺序运行以下命令。第二条会重新生成 bird 子目录的三个 JSONL 和清单。第三条只新建数据库，遇到已存在的同名库会失败，不会重置它。

```powershell
.\.venv\Scripts\python.exe -m evals.environment.knowledge_db
.\.venv\Scripts\python.exe -m evals.datasets.splitter
.\.venv\Scripts\python.exe -m evals.environment.build_eval_db --create
```

datasets/bird 是 BIRD 原始记录的分区，包含参考 SQL，供选题和维护使用。datasets 下原有的 dev.jsonl 和 test.jsonl 是已经写好评分规则的五道题。两组文件不能直接互换。缓存只保存同库题号对和余弦分数，位于 evals/.cache，未纳入 Git。

按同库比较，SQL 模板将引号内容和数字替换为占位符。问题分词后按两倍交集大小除以两集合大小之和计算 Dice。模板相同、Dice ≥ 0.80、向量余弦 ≥ 0.87 或同时满足 Dice ≥ 0.68 和余弦 ≥ 0.81 时连边。另将余弦 ≥ 0.84 或 Dice ≥ 0.75 的临界对保守合并。连通分量整体分配，固定已有样本，按难度配额尝试 80 次选取库分布偏差较小的方案。阈值是初始经验值，未做人工标注校准。可能误并或漏掉同义题，尤其双引号也可能表示标识符。

只从 data_agent 读取。只向新建的 data_agent_eval 写入白名单问答、完整 Schema 和筛选后的术语及其已有向量。留出题 Evidence 与术语描述按大小写和空白归一化后匹配，匹配时跨库排除。此方法可能损失通用知识，不能保证语义改写后的证据完全隔离。核验会重新计算同库题对相似度并逐行对比评测库，无法覆盖自建题的语义泄漏。agent 入口仅核验 PostgreSQL 路由，不会切换 SQLite 路径或执行任务。run 的适配器会单独接入 SQLite 只读快照。

## 在 Windows 上运行

```powershell
# 从仓库根目录开始
Set-Location .\data-agent-py

# 核对一道题
.\.venv\Scripts\python.exe -m evals check --task school_agg_001

# 默认只执行开发集的参考 SQL
.\.venv\Scripts\python.exe -m evals check

# 维护数据集时核对所有参考答案
.\.venv\Scripts\python.exe -m evals check --split all

# 用安装了 pytest 和 Pydantic 2 的解释器运行测试
python -m pytest evals/tests -q
```

`check` 使用 `data/bird/dev.json` 和 `data/bird/dev_databases/<库名>/<库名>.sqlite`。若数据库缺失，命令失败并指出路径。集成测试需要 student_club 和 california_schools 的本地 SQLite 文件。输出中的 `reference verified` 只代表参考 SQL 与固定答案相符，`rubric schema only` 只代表评分规则结构有效。尚未测试模型能力。

## 从第一道题理解四元组

打开 `datasets/dev.jsonl`，每行一个 JSON 对象。以 `school_agg_001` 为例。

| 部分 | 对应字段 | 用处 |
|---|---|---|
| Request | question | 统计县级学校记录数，按指定规则取前三名 |
| Environment | initial_state.databaseId | 选择 california_schools 的独立快照 |
| Stopping Criteria | stopping_criteria | 记录超时、主管轮数限制、人工审核策略，供 Runner 使用 |
| Scorer | expected_tables、expected_columns、reference_sql、expected_result、grading_rules | 标明应使用的数据、参考结果和排序要求，供评分器使用 |

学校统计题按全部记录计算，不限在营学校。参考 SQL 的结果还用 Python 按 County 计数核对过。修改题意时要重新核对统计口径。

## 增加新题

1. 开发调试用 `dev.jsonl`。保留的验收题放在 `test.jsonl`。当前只有 4 道开发题和 1 道验收题，后续目标为 24 道。样本来源包括 BIRD 原题和自建题。BIRD 原题保留原始问题、库名、SQL 和 question_id，difficulty 为本项目分级。
2. 为题目分配唯一 task_id 和人工审定的 template_id。只换年份、县名、Top 3 换成 Top 5 等题目使用相同模板，同一模板只能出现在一个分组。数据库可复用。加载器检查全套题的模板、编号、同库重复问题和同库重复 SQL，无法自动识别所有语义近似题。
3. 查询题使用 `kind=query`，结果是按列顺序排列的二维数组。无行用 `[]`，一个 NULL 值用 `[[null]]`。参考答案验证按固定行序逐行比对，多行参考 SQL 应显式声明稳定排序。生成 SQL 的结果比较和浮点容差由 graders/sql.py 负责。
4. 澄清题使用 `kind=clarification` 并标明缺失条件和禁止调用的工具。此类题没有参考 SQL 和结果，评分细则仍须人工审阅。
5. 执行 `check --split all` 与 pytest。成功后再使用新版本数据集。

## 数据隔离的边界

`snapshot()` 从只读 SQLite 连接备份到临时目录，每个库核对完毕后关闭连接并清理副本。参考查询在只读连接上执行，限制可用的数据库操作，超过配置时间由 SQLite 进度回调中断。仅用于受信任的参考查询。

`Task.agent_input()` 只导出 `input` 和 `databaseId`。模型执行端不得收到整份 Task、参考答案或测试脚本。开发集与测试集的分离无法消除已有历史问答索引中的答案。正式运行 Agent 前，必须单独准备并审查不含评测答案的检索库，不能复用当前全量 BIRD 知识库。不要对原库运行 `scripts.ingest_bird`，该脚本会清空表。

## BIRD 术语体检

在 data-agent-py 下执行。默认按导入和留出规则重建术语清单，添加 --postgres 可只读核对两个实际术语表。

```powershell
.\.venv\Scripts\python.exe -m evals.environment.audit_knowledge --postgres
python -m pytest evals/tests/test_audit_knowledge.py -q
```

报告写入 evals/runs/knowledge_audit/audit.md 和 audit.json。仅供离线诊断，含留出题的参考值，不得放入检索库或模型提示。重复运行覆盖同名报告。脚本只解析简单的字段等值表达式，无法验证全部业务语义。请对照原题和实际表结构复核后再决定是否清洗。

## 业务术语清洗版 V2

原库 data_agent 和评测基线 data_agent_eval 保持只读。data_agent_clean 存放全部 50 条修订，含全量问答，禁止用于评测。data_agent_eval_clean 只在原评测副本上应用 40 条修订。旧报告和 recommendations.md 记录的是变更前的状态，实际替换清单见 environment/glossary_v2.json。

在 data-agent-py 目录中执行。以下两条均不调用模型。

```powershell
.\.venv\Scripts\python.exe -m evals.environment.clean_knowledge
.\.venv\Scripts\python.exe -m evals estimate --dataset bird --split dev --task bird_18
```

第一条逐表验证两个副本及向量的一致性，不重新计算向量。仅在两个目标库都不存在、需要从原库重新构建时才追加 --create，这会调用付费向量接口，预计 5 批。

实际付费运行前先确认预算。原有 run --mode live 命令追加 --clean-knowledge 即使用清洗评测库，默认不加仍走基线。实验 manifest 保存数据库名及清洗清单哈希。第 18 题已用于定位和修正问题，应作为开发回归案例，不能用单题改进推断独立测试集收益。
