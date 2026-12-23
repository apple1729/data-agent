const fs = require("fs");

const batch = JSON.parse(
  fs.readFileSync(".ua/intermediate/batches.json", "utf8"),
).batches.find((item) => item.batchIndex === 1);

const nodes = [];
const edges = [];

function addFile(path, summary, tags, complexity, languageNotes) {
  const node = {
    id: `file:${path}`,
    type: "file",
    name: path.split("/").pop(),
    filePath: path,
    summary,
    tags,
    complexity,
  };
  if (languageNotes) node.languageNotes = languageNotes;
  nodes.push(node);
}

function addClass(path, name, startLine, endLine, summary, tags, complexity) {
  nodes.push({
    id: `class:${path}:${name}`,
    type: "class",
    name,
    filePath: path,
    lineRange: [startLine, endLine],
    summary,
    tags,
    complexity,
  });
}

function addFunction(path, name, startLine, endLine, summary, tags, complexity) {
  nodes.push({
    id: `function:${path}:${name}`,
    type: "function",
    name,
    filePath: path,
    lineRange: [startLine, endLine],
    summary,
    tags,
    complexity,
  });
}

function addEdge(source, target, type, weight) {
  edges.push({ source, target, type, direction: "forward", weight });
}

addFile(
  "data-agent-py/app/domain/schema.py",
  "Defines the Pydantic schema snapshot shared by graph nodes and renders table, column, and foreign-key metadata into prompt text.",
  ["data-model", "schema", "prompt-formatting", "validation"],
  "moderate",
  "Pydantic models intentionally keep Java-compatible camelCase JSON field names.",
);
addClass("data-agent-py/app/domain/schema.py", "DbColumnView", 18, 28, "Represents one database column, including its type, description, and primary-key marker.", ["data-model", "column", "pydantic"], "simple");
addClass("data-agent-py/app/domain/schema.py", "DbTableView", 31, 35, "Groups a database table name with the column views exposed to downstream agents.", ["data-model", "table", "pydantic"], "simple");
addClass("data-agent-py/app/domain/schema.py", "ForeignKeyTableView", 38, 41, "Carries the table name for one side of a foreign-key relationship.", ["data-model", "foreign-key", "table"], "simple");
addClass("data-agent-py/app/domain/schema.py", "ForeignKeyColumnView", 44, 48, "Carries a foreign-key column name together with its owning table.", ["data-model", "foreign-key", "column"], "simple");
addClass("data-agent-py/app/domain/schema.py", "DbForeignKeyView", 51, 67, "Models a source-to-target foreign-key pair and renders it as a SQL join expression.", ["data-model", "foreign-key", "expression"], "simple");
addClass("data-agent-py/app/domain/schema.py", "Schema", 70, 120, "Holds a database snapshot and formats tables, columns, keys, and foreign-key expressions for LLM prompts.", ["domain-model", "schema", "prompt-formatting"], "moderate");

addFile(
  "data-agent-py/app/graph/nodes/__init__.py",
  "Package barrel that exposes all thirteen LangGraph node functions from one import surface.",
  ["barrel", "entry-point", "langgraph", "graph-nodes"],
  "simple",
);

addFile(
  "data-agent-py/app/graph/nodes/evidence_recall.py",
  "Rewrites the latest user question, retrieves glossary and historical-question evidence from pgvector, and builds the evidence context for later planning.",
  ["langgraph-node", "retrieval", "vector-search", "query-rewrite"],
  "moderate",
);
addFunction(
  "data-agent-py/app/graph/nodes/evidence_recall.py",
  "evidence_recall_node",
  31,
  111,
  "Runs query rewriting, filtered glossary and history retrieval, full-question hydration, and evidence-template composition for one graph turn.",
  ["langgraph-node", "retrieval", "async", "evidence"],
  "moderate",
);

addFile(
  "data-agent-py/app/graph/nodes/feasibility.py",
  "Uses the rewritten question, recalled schema, and evidence to decide whether a request is a feasible data-analysis task.",
  ["langgraph-node", "feasibility", "routing", "llm"],
  "simple",
);
addFunction(
  "data-agent-py/app/graph/nodes/feasibility.py",
  "feasibility_node",
  25,
  54,
  "Builds a schema-aware feasibility prompt and stores the tagged assessment used by the graph's conditional edge.",
  ["langgraph-node", "feasibility", "routing", "async"],
  "moderate",
);

addFile(
  "data-agent-py/app/graph/nodes/planner.py",
  "Produces a structured draft execution plan that is presented for human review before the Supervisor dynamically dispatches work.",
  ["langgraph-node", "planning", "human-in-the-loop", "llm"],
  "moderate",
);
addFunction(
  "data-agent-py/app/graph/nodes/planner.py",
  "planner_node",
  30,
  74,
  "Generates the draft plan, logs its steps, and preserves the raw model response while tolerating format imperfections.",
  ["langgraph-node", "planning", "structured-output", "async"],
  "moderate",
);

addFile(
  "data-agent-py/app/graph/nodes/python_analyze.py",
  "Turns successful Python execution output into a natural-language analysis and records the result for the final report.",
  ["langgraph-node", "python-analysis", "reflection", "llm"],
  "moderate",
);
addFunction(
  "data-agent-py/app/graph/nodes/python_analyze.py",
  "python_analyze_node",
  26,
  74,
  "Skips failed or missing Python results, otherwise asks the model to interpret the output and merges step-scoped analysis into execution state.",
  ["langgraph-node", "python-analysis", "error-handling", "async"],
  "moderate",
);

addFile(
  "data-agent-py/app/graph/nodes/python_generator.py",
  "Generates sandboxed Python analysis code from the current plan step, SQL result sample, schema, and sandbox limits.",
  ["langgraph-node", "code-generation", "python", "sandbox"],
  "moderate",
);
addFunction(
  "data-agent-py/app/graph/nodes/python_generator.py",
  "python_generator_node",
  29,
  90,
  "Builds a Python-generation prompt from SQL output and sandbox settings, extracts executable code, and records stage-specific failures.",
  ["langgraph-node", "code-generation", "python", "error-handling"],
  "moderate",
);

addFile(
  "data-agent-py/app/graph/nodes/report_generator.py",
  "Aggregates plan and execution data into the final Markdown report while filtering internal error and analysis keys.",
  ["langgraph-node", "reporting", "markdown", "aggregation"],
  "complex",
);
addFunction(
  "data-agent-py/app/graph/nodes/report_generator.py",
  "report_generator_node",
  52,
  85,
  "Builds the final report prompt from the user request, plan, and user-visible execution results, then stores the generated Markdown.",
  ["langgraph-node", "reporting", "markdown", "async"],
  "moderate",
);
addFunction(
  "data-agent-py/app/graph/nodes/report_generator.py",
  "_build_user_requirements_and_plan",
  88,
  102,
  "Formats the original request and draft plan into a structured report prompt section.",
  ["reporting", "formatting", "plan-summary"],
  "simple",
);
addFunction(
  "data-agent-py/app/graph/nodes/report_generator.py",
  "_build_analysis_steps_and_data",
  105,
  140,
  "Formats execution results by step, attaches matching tool metadata and SQL, and excludes internal status keys.",
  ["reporting", "formatting", "filtering", "execution-results"],
  "moderate",
);

addFile(
  "data-agent-py/app/graph/nodes/sql_generator.py",
  "Generates SQL for the current Supervisor step from natural-language instructions, schema context, and retrieved evidence.",
  ["langgraph-node", "sql-generation", "code-extraction", "llm"],
  "moderate",
);
addFunction(
  "data-agent-py/app/graph/nodes/sql_generator.py",
  "sql_generator_node",
  34,
  88,
  "Builds and invokes the SQL-generation prompt, strips code fences, and records recoverable stage failures for Supervisor retry decisions.",
  ["langgraph-node", "sql-generation", "error-handling", "async"],
  "moderate",
);

addFile(
  "data-agent-py/app/graph/nodes/supervisor.py",
  "Central dynamic dispatcher that reads execution history, chooses the next SQL, Python, report, or end node, and enforces a twelve-iteration circuit breaker.",
  ["langgraph-node", "supervisor", "orchestration", "routing", "circuit-breaker"],
  "complex",
);
addFunction(
  "data-agent-py/app/graph/nodes/supervisor.py",
  "supervisor_node",
  62,
  133,
  "Clears the draft plan on first entry, invokes the LLM dispatcher, appends executable steps, and safely terminates on completion or iteration limits.",
  ["supervisor", "orchestration", "langgraph-node", "async"],
  "complex",
);
addFunction(
  "data-agent-py/app/graph/nodes/supervisor.py",
  "_build_agent_trace",
  141,
  189,
  "Converts execution history, recent SQL or Python artifacts, and stage failures into compact context for the next dispatch decision.",
  ["trace-formatting", "execution-history", "supervisor"],
  "moderate",
);
addFunction(
  "data-agent-py/app/graph/nodes/supervisor.py",
  "_format_errors",
  192,
  221,
  "Prioritizes stage-specific failures over generic errors when presenting one execution step to the Supervisor.",
  ["error-handling", "trace-formatting", "supervisor"],
  "moderate",
);
addFunction(
  "data-agent-py/app/graph/nodes/supervisor.py",
  "_decide_next_step",
  261,
  278,
  "Calls the model with the Supervisor decision prompt and falls back to a safe finished decision when parsing fails.",
  ["llm", "routing", "fallback", "supervisor"],
  "moderate",
);
addFunction(
  "data-agent-py/app/graph/nodes/supervisor.py",
  "_normalize_node_name",
  281,
  290,
  "Canonicalizes model-proposed agent names into SQL generation, Python generation, report generation, or END.",
  ["routing", "normalization", "supervisor"],
  "simple",
);

addFile(
  "data-agent-py/app/graph/nodes/table_relation.py",
  "Performs schema linking through adaptive score thresholds, foreign-key expansion, candidate rendering, and LLM-assisted final table selection.",
  ["langgraph-node", "schema-linking", "foreign-key", "ranking"],
  "complex",
);
addFunction(
  "data-agent-py/app/graph/nodes/table_relation.py",
  "table_relation_node",
  45,
  140,
  "Combines recalled table and column scores, expands related tables through foreign keys, asks the model to trim candidates, and outputs the final schema JSON.",
  ["langgraph-node", "schema-linking", "foreign-key", "async"],
  "complex",
);
addFunction(
  "data-agent-py/app/graph/nodes/table_relation.py",
  "_to_table_view",
  157,
  169,
  "Converts a database table entity into a prompt-facing view and optionally keeps only semantically selected or key columns.",
  ["schema", "view-mapping", "token-budgeting"],
  "simple",
);
addFunction(
  "data-agent-py/app/graph/nodes/table_relation.py",
  "_to_fk_view",
  172,
  182,
  "Converts database foreign-key entities into the nested source/target view used by schema prompts.",
  ["foreign-key", "view-mapping", "schema"],
  "simple",
);
addFunction(
  "data-agent-py/app/graph/nodes/table_relation.py",
  "_build_selection",
  206,
  233,
  "Selects tables and columns for one similarity threshold while ensuring a non-empty fallback selection.",
  ["ranking", "thresholding", "schema-linking"],
  "moderate",
);
addFunction(
  "data-agent-py/app/graph/nodes/table_relation.py",
  "_select_threshold",
  236,
  258,
  "Searches upward from the base similarity threshold to find a candidate table set closest to the target count.",
  ["thresholding", "ranking", "schema-linking"],
  "moderate",
);
addFunction(
  "data-agent-py/app/graph/nodes/table_relation.py",
  "_parse_table_names",
  266,
  276,
  "Extracts, validates, de-duplicates, and returns the final table-name array from an LLM response.",
  ["parsing", "table-selection", "robustness"],
  "simple",
);

addFile(
  "data-agent-py/app/llm/__init__.py",
  "Minimal package marker for the LLM integration layer.",
  ["barrel", "package", "llm"],
  "simple",
);

addFile(
  "data-agent-py/app/llm/client.py",
  "Configures and calls the DashScope OpenAI-compatible chat model, supporting user, system, and combined messages with thinking disabled.",
  ["llm", "api-client", "singleton", "dashscope"],
  "moderate",
);
addFunction(
  "data-agent-py/app/llm/client.py",
  "_get_client",
  21,
  32,
  "Lazily creates and reuses the OpenAI-compatible client after validating the API key.",
  ["singleton", "api-client", "configuration"],
  "simple",
);
addFunction(
  "data-agent-py/app/llm/client.py",
  "chat",
  35,
  65,
  "Sends role-aware chat messages to the configured model and returns plain text with thinking mode disabled.",
  ["llm", "api-client", "chat-completion"],
  "moderate",
);

addFile(
  "data-agent-py/app/llm/dto.py",
  "Defines Pydantic contracts for rewritten queries, tool parameters, execution plans, and Supervisor dispatch decisions.",
  ["type-definition", "pydantic", "structured-output", "planning"],
  "moderate",
);
addClass("data-agent-py/app/llm/dto.py", "EvidenceQueryRewrite", 17, 20, "Defines the standalone-query field returned by evidence query rewriting.", ["type-definition", "query-rewrite", "pydantic"], "simple");
addClass("data-agent-py/app/llm/dto.py", "ToolParameters", 23, 40, "Describes instructions, report guidance, and SQL captured for a plan tool call.", ["type-definition", "tool-call", "pydantic"], "simple");
addClass("data-agent-py/app/llm/dto.py", "ExecutionStep", 43, 65, "Represents one planned tool invocation with its sequence number and parameters.", ["type-definition", "execution-plan", "pydantic"], "moderate");
addClass("data-agent-py/app/llm/dto.py", "Plan", 68, 102, "Represents the execution plan and provides positional step lookup and append operations used by dynamic dispatch.", ["execution-plan", "supervisor", "pydantic"], "moderate");
addClass("data-agent-py/app/llm/dto.py", "SupervisorDecision", 105, 123, "Captures the Supervisor's reasoning, selected agent, task instruction, report summary, and completion flag.", ["supervisor", "routing", "structured-output"], "moderate");

addFile(
  "data-agent-py/app/llm/markdown.py",
  "Extracts fenced code content from model responses so generated SQL and Python can be executed without Markdown delimiters.",
  ["utility", "markdown", "code-extraction", "parsing"],
  "simple",
);
addFunction(
  "data-agent-py/app/llm/markdown.py",
  "extract_raw_text",
  13,
  36,
  "Finds the first fenced block, skips its language label, and returns the enclosed text or the original response when no fence exists.",
  ["utility", "markdown", "code-extraction"],
  "moderate",
);

addFile(
  "data-agent-py/app/llm/prompts.py",
  "Loads cached `.st` prompt templates and renders escaped braces and placeholders for LLM calls.",
  ["prompt-management", "template", "caching", "utility"],
  "moderate",
);
addFunction(
  "data-agent-py/app/llm/prompts.py",
  "load",
  35,
  41,
  "Reads a named prompt template from disk with caching and reports available templates when the name is missing.",
  ["prompt-management", "filesystem", "caching"],
  "simple",
);
addFunction(
  "data-agent-py/app/llm/prompts.py",
  "render",
  44,
  59,
  "Restores escaped braces and substitutes named variables while preserving unknown placeholders for diagnosis.",
  ["prompt-management", "template", "variable-substitution"],
  "moderate",
);
addFunction(
  "data-agent-py/app/llm/prompts.py",
  "available",
  62,
  64,
  "Lists the stem names of all available prompt templates.",
  ["prompt-management", "introspection", "utility"],
  "simple",
);

addFile(
  "data-agent-py/app/llm/structured.py",
  "Generates JSON-schema hints for prompts and robustly parses structured model output into Pydantic models.",
  ["structured-output", "validation", "parsing", "pydantic"],
  "moderate",
);
addFunction(
  "data-agent-py/app/llm/structured.py",
  "format_hint",
  24,
  31,
  "Produces prompt instructions and a JSON schema so the model returns the expected object shape.",
  ["structured-output", "prompt-formatting", "json-schema"],
  "simple",
);
addFunction(
  "data-agent-py/app/llm/structured.py",
  "parse",
  34,
  49,
  "Extracts JSON from model text, validates it with a Pydantic model, and retries after removing trailing commas.",
  ["structured-output", "validation", "parsing", "robustness"],
  "moderate",
);
addFunction(
  "data-agent-py/app/llm/structured.py",
  "_extract_json",
  52,
  64,
  "Removes Markdown wrappers and surrounding prose so only the JSON object remains.",
  ["parsing", "json", "robustness"],
  "moderate",
);

for (const node of nodes) {
  if (node.type === "function" || node.type === "class") {
    addEdge(`file:${node.filePath}`, node.id, "contains", 1.0);
  }
}

const exported = new Set([
  "DbColumnView",
  "DbTableView",
  "ForeignKeyTableView",
  "ForeignKeyColumnView",
  "DbForeignKeyView",
  "Schema",
  "EvidenceQueryRewrite",
  "ToolParameters",
  "ExecutionStep",
  "Plan",
  "SupervisorDecision",
  "evidence_recall_node",
  "feasibility_node",
  "planner_node",
  "python_analyze_node",
  "python_generator_node",
  "report_generator_node",
  "sql_generator_node",
  "supervisor_node",
  "table_relation_node",
  "chat",
  "extract_raw_text",
  "load",
  "render",
  "available",
  "format_hint",
  "parse",
]);
for (const node of nodes) {
  if ((node.type === "function" || node.type === "class") && exported.has(node.name)) {
    addEdge(`file:${node.filePath}`, node.id, "exports", 0.8);
  }
}

for (const [sourcePath, targets] of Object.entries(batch.batchImportData)) {
  for (const targetPath of targets) {
    addEdge(`file:${sourcePath}`, `file:${targetPath}`, "imports", 0.7);
  }
}

function fn(path, name) {
  return `function:${path}:${name}`;
}

const nodesPath = "data-agent-py/app/graph/nodes";
addEdge(fn(`${nodesPath}/evidence_recall.py`, "evidence_recall_node"), fn("data-agent-py/app/llm/client.py", "chat"), "calls", 0.8);
addEdge(fn(`${nodesPath}/evidence_recall.py`, "evidence_recall_node"), fn("data-agent-py/app/llm/prompts.py", "render"), "calls", 0.8);
addEdge(fn(`${nodesPath}/evidence_recall.py`, "evidence_recall_node"), fn("data-agent-py/app/llm/structured.py", "format_hint"), "calls", 0.8);
addEdge(fn(`${nodesPath}/evidence_recall.py`, "evidence_recall_node"), fn("data-agent-py/app/llm/structured.py", "parse"), "calls", 0.8);
addEdge(fn(`${nodesPath}/feasibility.py`, "feasibility_node"), fn("data-agent-py/app/llm/client.py", "chat"), "calls", 0.8);
addEdge(fn(`${nodesPath}/feasibility.py`, "feasibility_node"), fn("data-agent-py/app/llm/prompts.py", "render"), "calls", 0.8);
addEdge(fn(`${nodesPath}/planner.py`, "planner_node"), fn("data-agent-py/app/llm/client.py", "chat"), "calls", 0.8);
addEdge(fn(`${nodesPath}/planner.py`, "planner_node"), fn("data-agent-py/app/llm/prompts.py", "render"), "calls", 0.8);
addEdge(fn(`${nodesPath}/planner.py`, "planner_node"), fn("data-agent-py/app/llm/structured.py", "parse"), "calls", 0.8);
addEdge(fn(`${nodesPath}/python_analyze.py`, "python_analyze_node"), fn("data-agent-py/app/llm/client.py", "chat"), "calls", 0.8);
addEdge(fn(`${nodesPath}/python_analyze.py`, "python_analyze_node"), fn("data-agent-py/app/llm/prompts.py", "render"), "calls", 0.8);
addEdge(fn(`${nodesPath}/python_generator.py`, "python_generator_node"), fn("data-agent-py/app/llm/client.py", "chat"), "calls", 0.8);
addEdge(fn(`${nodesPath}/python_generator.py`, "python_generator_node"), fn("data-agent-py/app/llm/prompts.py", "render"), "calls", 0.8);
addEdge(fn(`${nodesPath}/python_generator.py`, "python_generator_node"), fn("data-agent-py/app/llm/markdown.py", "extract_raw_text"), "calls", 0.8);
addEdge(fn(`${nodesPath}/sql_generator.py`, "sql_generator_node"), fn("data-agent-py/app/llm/client.py", "chat"), "calls", 0.8);
addEdge(fn(`${nodesPath}/sql_generator.py`, "sql_generator_node"), fn("data-agent-py/app/llm/prompts.py", "render"), "calls", 0.8);
addEdge(fn(`${nodesPath}/sql_generator.py`, "sql_generator_node"), fn("data-agent-py/app/llm/markdown.py", "extract_raw_text"), "calls", 0.8);
addEdge(fn(`${nodesPath}/report_generator.py`, "report_generator_node"), fn("data-agent-py/app/llm/client.py", "chat"), "calls", 0.8);
addEdge(fn(`${nodesPath}/report_generator.py`, "report_generator_node"), fn("data-agent-py/app/llm/prompts.py", "render"), "calls", 0.8);
addEdge(fn(`${nodesPath}/supervisor.py`, "supervisor_node"), fn(`${nodesPath}/supervisor.py`, "_build_agent_trace"), "calls", 0.8);
addEdge(fn(`${nodesPath}/supervisor.py`, "supervisor_node"), fn(`${nodesPath}/supervisor.py`, "_decide_next_step"), "calls", 0.8);
addEdge(fn(`${nodesPath}/supervisor.py`, "supervisor_node"), fn(`${nodesPath}/supervisor.py`, "_normalize_node_name"), "calls", 0.8);
addEdge(fn(`${nodesPath}/supervisor.py`, "_decide_next_step"), fn("data-agent-py/app/llm/client.py", "chat"), "calls", 0.8);
addEdge(fn(`${nodesPath}/supervisor.py`, "_decide_next_step"), fn("data-agent-py/app/llm/structured.py", "format_hint"), "calls", 0.8);
addEdge(fn(`${nodesPath}/supervisor.py`, "_decide_next_step"), fn("data-agent-py/app/llm/structured.py", "parse"), "calls", 0.8);
addEdge(fn(`${nodesPath}/table_relation.py`, "table_relation_node"), fn(`${nodesPath}/table_relation.py`, "_select_threshold"), "calls", 0.8);
addEdge(fn(`${nodesPath}/table_relation.py`, "table_relation_node"), fn(`${nodesPath}/table_relation.py`, "_to_table_view"), "calls", 0.8);
addEdge(fn(`${nodesPath}/table_relation.py`, "table_relation_node"), fn(`${nodesPath}/table_relation.py`, "_to_fk_view"), "calls", 0.8);
addEdge(fn(`${nodesPath}/table_relation.py`, "table_relation_node"), fn(`${nodesPath}/table_relation.py`, "_parse_table_names"), "calls", 0.8);
addEdge(fn(`${nodesPath}/table_relation.py`, "table_relation_node"), fn("data-agent-py/app/llm/client.py", "chat"), "calls", 0.8);
addEdge(fn(`${nodesPath}/table_relation.py`, "table_relation_node"), fn("data-agent-py/app/llm/prompts.py", "render"), "calls", 0.8);
addEdge(fn("data-agent-py/app/llm/structured.py", "parse"), fn("data-agent-py/app/llm/structured.py", "_extract_json"), "calls", 0.8);

const sortedPaths = [...new Set(batch.files.map((file) => file.path))].sort();
const partCount = 2;
const groupSize = Math.ceil(sortedPaths.length / partCount);
for (let part = 1; part <= partCount; part += 1) {
  const filePaths = new Set(sortedPaths.slice((part - 1) * groupSize, part * groupSize));
  const partNodes = nodes.filter((node) => filePaths.has(node.filePath));
  const partNodeIds = new Set(partNodes.map((node) => node.id));
  const partEdges = edges.filter((edge) => partNodeIds.has(edge.source));
  const output = { nodes: partNodes, edges: partEdges };
  fs.writeFileSync(
    `.ua/intermediate/batch-1-part-${part}.json`,
    JSON.stringify(output, null, 2),
  );
  console.log(`part=${part} files=${filePaths.size} nodes=${partNodes.length} edges=${partEdges.length}`);
}
console.log(`total nodes=${nodes.length} edges=${edges.length}`);
