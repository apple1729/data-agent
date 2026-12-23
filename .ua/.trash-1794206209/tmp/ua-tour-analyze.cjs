const fs = require("fs");

const inputPath = process.argv[2];
const outputPath = process.argv[3];
const input = JSON.parse(fs.readFileSync(inputPath, "utf8"));
const nodes = input.nodes || [];
const edges = input.edges || [];
const layers = input.layers || [];
const byId = new Map(nodes.map((node) => [node.id, node]));

const fanIn = new Map(nodes.map((node) => [node.id, 0]));
const fanOut = new Map(nodes.map((node) => [node.id, 0]));
const adjacency = new Map(nodes.map((node) => [node.id, new Set()]));
const reverse = new Map(nodes.map((node) => [node.id, new Set()]));

for (const edge of edges) {
  if (!byId.has(edge.source) || !byId.has(edge.target)) continue;
  fanOut.set(edge.source, (fanOut.get(edge.source) || 0) + 1);
  fanIn.set(edge.target, (fanIn.get(edge.target) || 0) + 1);
  adjacency.get(edge.source).add(edge.target);
  reverse.get(edge.target).add(edge.source);
}

const rank = (map) =>
  [...map.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, 20)
    .map(([id, count]) => ({
      id,
      name: byId.get(id)?.name,
      [map === fanIn ? "fanIn" : "fanOut"]: count,
    }));

const entryNames = new Set([
  "index.ts",
  "index.js",
  "main.ts",
  "main.js",
  "app.ts",
  "app.js",
  "server.ts",
  "server.js",
  "mod.rs",
  "main.go",
  "main.py",
  "main.rs",
  "manage.py",
  "app.py",
  "wsgi.py",
  "asgi.py",
  "run.py",
  "__main__.py",
  "Application.java",
  "Main.java",
  "Program.cs",
  "config.ru",
  "index.php",
  "App.swift",
  "Application.kt",
  "main.cpp",
  "main.c",
]);

const topOut = new Set(rank(fanOut).map((item) => item.id));
const outValues = [...fanOut.values()].sort((a, b) => a - b);
const lowFanInThreshold = outValues[Math.floor(outValues.length * 0.25)] || 0;
const entryPointCandidates = [];
for (const node of nodes) {
  let score = 0;
  const path = node.filePath || "";
  if (node.type === "document" && node.name === "README.md" && !path.includes("/")) {
    score += 5;
  }
  if (node.type === "document" && path.endsWith(".md") && !path.includes("/")) {
    score += 2;
  }
  if (node.type === "file" && entryNames.has(node.name)) score += 3;
  if (node.type === "file" && path.split("/").length <= 2) score += 1;
  if (topOut.has(node.id)) score += 1;
  if ((fanIn.get(node.id) || 0) <= lowFanInThreshold) score += 1;
  if (score > 0) entryPointCandidates.push({ id: node.id, score, name: node.name, summary: node.summary });
}
entryPointCandidates.sort((a, b) => b.score - a.score || a.id.localeCompare(b.id));

const start =
  entryPointCandidates.find(
    (item) => byId.get(item.id)?.type === "file" && item.id !== "file:data-agent-py/app/__init__.py",
  )?.id || entryPointCandidates.find((item) => byId.get(item.id)?.type === "file")?.id;

const order = [];
const depthMap = {};
const byDepth = {};
if (start) {
  const queue = [[start, 0]];
  const visited = new Set([start]);
  while (queue.length) {
    const [id, depth] = queue.shift();
    order.push(id);
    depthMap[id] = depth;
    (byDepth[depth] ||= []).push(id);
    for (const target of adjacency.get(id) || []) {
      if (!visited.has(target)) {
        visited.add(target);
        queue.push([target, depth + 1]);
      }
    }
  }
}

function nonCode(typeSet) {
  return nodes
    .filter((node) => typeSet.has(node.type))
    .map(({ id, name, type, summary }) => ({ id, name, type, summary }));
}

const bidirectionalPairs = [];
const seenPairs = new Set();
for (const edge of edges) {
  if (adjacency.get(edge.target)?.has(edge.source)) {
    const pair = [edge.source, edge.target].sort();
    const key = pair.join("|");
    if (pair[0] !== pair[1] && !seenPairs.has(key)) {
      seenPairs.add(key);
      bidirectionalPairs.push(pair);
    }
  }
}
const clusters = bidirectionalPairs.slice(0, 10).map((members) => ({
  nodes: members,
  edgeCount: members.reduce(
    (sum, id) =>
      sum +
      [...(adjacency.get(id) || [])].filter((target) => members.includes(target)).length,
    0,
  ),
}));

const nodeSummaryIndex = Object.fromEntries(
  nodes.map(({ id, name, type, summary }) => [id, { name, type, summary }]),
);

fs.writeFileSync(
  outputPath,
  JSON.stringify(
    {
      scriptCompleted: true,
      entryPointCandidates: entryPointCandidates.slice(0, 5),
      fanInRanking: rank(fanIn),
      fanOutRanking: rank(fanOut),
      bfsTraversal: { startNode: start, order, depthMap, byDepth },
      nonCodeFiles: {
        documentation: nonCode(new Set(["document"])),
        infrastructure: nonCode(new Set(["service", "pipeline", "resource"])),
        data: nonCode(new Set(["table", "schema", "endpoint"])),
        config: nonCode(new Set(["config"])),
      },
      clusters,
      layers: { count: layers.length, list: layers },
      nodeSummaryIndex,
      totalNodes: nodes.length,
      totalEdges: edges.length,
    },
    null,
    2,
  ),
);
