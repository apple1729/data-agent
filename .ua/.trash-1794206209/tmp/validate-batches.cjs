const fs = require("fs");
const path = require("path");

const root = process.argv[2];
const intermediate = path.join(root, ".ua", "intermediate");
const batches = JSON.parse(
  fs.readFileSync(path.join(intermediate, "batches.json"), "utf8"),
).batches;
const validTypes = new Set([
  "file",
  "function",
  "class",
  "config",
  "document",
  "service",
  "pipeline",
  "table",
  "schema",
  "resource",
  "endpoint",
]);

const rows = [];
for (const batch of batches) {
  const files = fs
    .readdirSync(intermediate)
    .filter((name) =>
      new RegExp(`^batch-${batch.batchIndex}(?:-part-\\d+)?\\.json$`).test(name),
    )
    .sort();
  const nodes = [];
  const edges = [];
  const parseErrors = [];
  for (const name of files) {
    try {
      const part = JSON.parse(
        fs.readFileSync(path.join(intermediate, name), "utf8"),
      );
      nodes.push(...(part.nodes || []));
      edges.push(...(part.edges || []));
    } catch (error) {
      parseErrors.push(`${name}: ${error.message}`);
    }
  }

  const ids = nodes.map((node) => node.id).filter(Boolean);
  const fileNodes = new Set(
    nodes.map((node) => node.filePath).filter(Boolean),
  );
  rows.push({
    batch: batch.batchIndex,
    parts: files.length,
    nodes: nodes.length,
    edges: edges.length,
    batchFiles: batch.files.length,
    fileNodes: fileNodes.size,
    missingFiles: batch.files
      .filter((file) => !fileNodes.has(file.path))
      .map((file) => file.path),
    duplicateIds: ids.length - new Set(ids).size,
    badTypes: nodes.filter((node) => !validTypes.has(node.type)).length,
    missingFields: nodes.filter(
      (node) =>
        !node.id ||
        !node.type ||
        !node.name ||
        !node.summary ||
        !Array.isArray(node.tags) ||
        node.tags.length === 0 ||
        !node.complexity,
    ).length,
    selfEdges: edges.filter((edge) => edge.source === edge.target).length,
    parseErrors,
  });
}

console.log(JSON.stringify(rows, null, 2));
