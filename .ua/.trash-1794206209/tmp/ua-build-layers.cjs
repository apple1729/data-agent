const fs = require("fs");

const root = process.argv[2];
const graph = JSON.parse(
  fs.readFileSync(`${root}/.ua/intermediate/assembled-graph.json`, "utf8"),
);
const fileLevelTypes = new Set([
  "file",
  "config",
  "document",
  "service",
  "pipeline",
  "table",
  "schema",
  "resource",
  "endpoint",
]);

const layers = [
  {
    id: "layer:ui",
    name: "Vue Workflow Console",
    description:
      "Browser-facing pages, reusable workflow cards, graph visualization, state, routing, and client helpers for tracing the analytics pipeline.",
    nodeIds: [],
  },
  {
    id: "layer:api",
    name: "API & A2A Interface",
    description:
      "FastAPI application entry points, A2A agent-card discovery, JSON-RPC transport, and streaming task execution.",
    nodeIds: [],
  },
  {
    id: "layer:orchestration",
    name: "Agent Orchestration",
    description:
      "LangGraph state, conditional routing, supervisor dispatch, and the bounded execution loop that coordinates analysis work.",
    nodeIds: [],
  },
  {
    id: "layer:workers",
    name: "Analysis Worker Nodes",
    description:
      "Specialized graph nodes for recall, feasibility, planning, human feedback, SQL, Python, and report generation.",
    nodeIds: [],
  },
  {
    id: "layer:knowledge",
    name: "Knowledge & Language Services",
    description:
      "LLM clients, structured prompt orchestration, schema/domain models, embeddings, and pgvector-backed retrieval.",
    nodeIds: [],
  },
  {
    id: "layer:data",
    name: "Data & Persistence",
    description:
      "PostgreSQL schema, pgvector initialization, repository and session code, business-database access, and BIRD dataset assets.",
    nodeIds: [],
  },
  {
    id: "layer:prompts",
    name: "Prompt Templates",
    description:
      "Versioned prompt assets for intent recognition, evidence and schema recall, planning, SQL/Python generation, analysis, and reporting.",
    nodeIds: [],
  },
  {
    id: "layer:runtime",
    name: "Execution & Ingestion",
    description:
      "Python sandbox execution, result models, dataset ingestion, protocol smoke tests, and architecture plotting utilities.",
    nodeIds: [],
  },
  {
    id: "layer:config",
    name: "Configuration & Build",
    description:
      "Python and frontend manifests, TypeScript compiler projects, linting/formatting rules, environment examples, and shared fixtures.",
    nodeIds: [],
  },
  {
    id: "layer:project-support",
    name: "Infrastructure & Documentation",
    description:
      "Container orchestration, the isolated sandbox image, architecture diagrams, setup guides, data documentation, and interview notes.",
    nodeIds: [],
  },
];

const byId = new Map(layers.map((layer) => [layer.id, layer]));

function add(id, node) {
  const path = (node.filePath || "").replaceAll("\\", "/");
  if (!path) throw new Error(`Missing filePath for ${id}`);
  let layerId;

  if (node.type === "document") layerId = "layer:project-support";
  else if (node.type === "service" || /(^|\/)(Dockerfile|docker-compose\.ya?ml)$/i.test(path))
    layerId = "layer:project-support";
  else if (node.type === "table") layerId = "layer:data";
  else if (node.type === "config") layerId = "layer:config";
  else if (/^data-agent-frontend\/(src\/|index\.html$)/.test(path))
    layerId = "layer:ui";
  else if (/^data-agent-frontend\/scripts\//.test(path))
    layerId = "layer:runtime";
  else if (/^figures\/|drawio$/i.test(path))
    layerId = "layer:project-support";
  else if (path === "data-agent-py/app/prompts" || path.startsWith("data-agent-py/app/prompts/"))
    layerId = "layer:prompts";
  else if (/^data-agent-py\/app\/a2a\//.test(path) || path === "data-agent-py/app/main.py")
    layerId = "layer:api";
  else if (/^data-agent-py\/app\/graph\/nodes\/supervisor\.py$/.test(path))
    layerId = "layer:orchestration";
  else if (/^data-agent-py\/app\/graph\/nodes\//.test(path))
    layerId = "layer:workers";
  else if (/^data-agent-py\/app\/graph\//.test(path))
    layerId = "layer:orchestration";
  else if (
    /^data-agent-py\/app\/(llm|retrieval)\//.test(path) ||
    path === "data-agent-py/app/domain/schema.py"
  )
    layerId = "layer:knowledge";
  else if (
    /^data-agent-py\/app\/db\//.test(path) ||
    /^data-agent-py\/data\//.test(path)
  )
    layerId = "layer:data";
  else if (
    /^data-agent-py\/(app\/sandbox|app\/domain|scripts)\//.test(path)
  )
    layerId = "layer:runtime";
  else if (path === "data-agent-py/app/settings.py")
    layerId = "layer:config";
  else layerId = "layer:runtime";

  byId.get(layerId).nodeIds.push(id);
}

for (const node of graph.nodes) {
  if (fileLevelTypes.has(node.type)) add(node.id, node);
}

for (const layer of layers) {
  layer.nodeIds.sort((a, b) => a.localeCompare(b));
  if (!layer.nodeIds.length) throw new Error(`Empty layer ${layer.id}`);
}

const allIds = layers.flatMap((layer) => layer.nodeIds);
if (allIds.length !== new Set(allIds).size) {
  throw new Error("A file-level node was assigned to more than one layer");
}
const expectedCount = graph.nodes.filter((node) =>
  fileLevelTypes.has(node.type),
).length;
if (allIds.length !== expectedCount) {
  throw new Error(
    `Layer membership ${allIds.length} does not match ${expectedCount} file-level nodes`,
  );
}

fs.writeFileSync(
  `${root}/.ua/intermediate/layers.json`,
  `${JSON.stringify(layers, null, 2)}\n`,
);
console.log(
  layers.map((layer) => `${layer.id}=${layer.nodeIds.length}`).join(" "),
);
