const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");

const projectRoot = process.argv[2];
if (!projectRoot) {
  throw new Error("Usage: node finalize-graph.cjs <project-root>");
}

const uaDir = path.join(projectRoot, ".ua");
const intermediate = path.join(uaDir, "intermediate");
const readJson = (relativePath) =>
  JSON.parse(fs.readFileSync(path.join(projectRoot, relativePath), "utf8"));
const writeJson = (relativePath, value) =>
  fs.writeFileSync(
    path.join(projectRoot, relativePath),
    `${JSON.stringify(value, null, 2)}\n`,
  );

const scan = readJson(".ua/intermediate/scan-result.json");
const merged = readJson(".ua/intermediate/assembled-graph.json");
const layers = readJson(".ua/intermediate/layers.json");
const tour = readJson(".ua/intermediate/tour.json");
const gitCommitHash = execFileSync("git", ["rev-parse", "HEAD"], {
  cwd: projectRoot,
  encoding: "utf8",
}).trim();

const nodeIds = new Set(merged.nodes.map((node) => node.id));
const normalizeRefs = (items, label) =>
  items.map((item) => {
    const normalized = { ...item };
    const refs = Array.isArray(item.nodeIds) ? item.nodeIds : [];
    normalized.nodeIds = refs.filter((id) => nodeIds.has(id));
    if (normalized.nodeIds.length === 0) {
      throw new Error(`${label} has no valid node references: ${item.id || item.title}`);
    }
    return normalized;
  });

const graph = {
  version: "1.0.0",
  project: {
    name: scan.name,
    languages: scan.languages,
    frameworks: scan.frameworks,
    description: scan.description,
    analyzedAt: new Date().toISOString(),
    gitCommitHash,
  },
  nodes: merged.nodes,
  edges: merged.edges,
  layers: normalizeRefs(layers, "Layer"),
  tour: normalizeRefs(tour, "Tour step").sort((a, b) => a.order - b.order),
};

writeJson(".ua/intermediate/assembled-graph.json", graph);
console.log(
  JSON.stringify({
    nodes: graph.nodes.length,
    edges: graph.edges.length,
    layers: graph.layers.length,
    tourSteps: graph.tour.length,
    gitCommitHash,
  }),
);
