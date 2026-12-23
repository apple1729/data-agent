const fs = require("fs");
const path = require("path");

const inputPath = process.argv[2];
const outputPath = process.argv[3];
const input = JSON.parse(fs.readFileSync(inputPath, "utf8"));
const fileNodes = input.fileNodes || [];
const importEdges = input.importEdges || [];
const allEdges = input.allEdges || [];
const idToNode = new Map(fileNodes.map((node) => [node.id, node]));
const nodeIds = new Set(idToNode.keys());

function normalized(filePath = "") {
  return filePath.replaceAll("\\", "/").replace(/^\.?\//, "");
}

function groupFor(node) {
  const filePath = normalized(node.filePath || node.name);
  const parts = filePath.split("/").filter(Boolean);
  return parts.length > 1 ? parts[0] : "root";
}

const directoryGroups = {};
const nodeTypeGroups = {};
for (const node of fileNodes) {
  const dir = groupFor(node);
  (directoryGroups[dir] ||= []).push(node.id);
  (nodeTypeGroups[node.type] ||= []).push(node.id);
}

const interGroupCounts = new Map();
const internalCounts = new Map();
const totalGroupEdges = new Map();
const fanIn = Object.fromEntries(fileNodes.map((node) => [node.id, 0]));
const fanOut = Object.fromEntries(fileNodes.map((node) => [node.id, 0]));

for (const edge of importEdges) {
  if (!nodeIds.has(edge.source) || !nodeIds.has(edge.target)) continue;
  fanOut[edge.source] = (fanOut[edge.source] || 0) + 1;
  fanIn[edge.target] = (fanIn[edge.target] || 0) + 1;
  const sourceGroup = groupFor(idToNode.get(edge.source));
  const targetGroup = groupFor(idToNode.get(edge.target));
  if (sourceGroup === targetGroup) {
    internalCounts.set(
      sourceGroup,
      (internalCounts.get(sourceGroup) || 0) + 1,
    );
  } else {
    const key = `${sourceGroup}\u0000${targetGroup}`;
    interGroupCounts.set(key, (interGroupCounts.get(key) || 0) + 1);
  }
  totalGroupEdges.set(
    sourceGroup,
    (totalGroupEdges.get(sourceGroup) || 0) + 1,
  );
  totalGroupEdges.set(
    targetGroup,
    (totalGroupEdges.get(targetGroup) || 0) + 1,
  );
}

const intraGroupDensity = {};
for (const [group, ids] of Object.entries(directoryGroups)) {
  const internalEdges = internalCounts.get(group) || 0;
  const totalEdges = totalGroupEdges.get(group) || 0;
  intraGroupDensity[group] = {
    internalEdges,
    totalEdges,
    density: totalEdges ? Number((internalEdges / totalEdges).toFixed(3)) : 0,
  };
}

const interGroupImports = [...interGroupCounts.entries()]
  .map(([key, count]) => {
    const [from, to] = key.split("\u0000");
    return { from, to, count };
  })
  .sort(
    (a, b) =>
      a.from.localeCompare(b.from) ||
      a.to.localeCompare(b.to) ||
      b.count - a.count,
  );

const crossCounts = new Map();
for (const edge of allEdges) {
  const source = idToNode.get(edge.source);
  const target = idToNode.get(edge.target);
  if (!source || !target) continue;
  const key = `${source.type}\u0000${target.type}\u0000${edge.type}`;
  crossCounts.set(key, (crossCounts.get(key) || 0) + 1);
}
const crossCategoryEdges = [...crossCounts.entries()]
  .map(([key, count]) => {
    const [fromType, toType, edgeType] = key.split("\u0000");
    return { fromType, toType, edgeType, count };
  })
  .sort(
    (a, b) =>
      a.fromType.localeCompare(b.fromType) ||
      a.toType.localeCompare(b.toType) ||
      a.edgeType.localeCompare(b.edgeType),
  );

const patternRules = [
  [/(^|\/)(routes?|api|controllers?|endpoints?|handlers?)(\/|$)/i, "api"],
  [/(^|\/)(services?|core|lib|domain|logic|graph|a2a|llm|retrieval)(\/|$)/i, "service"],
  [/(^|\/)(models?|db|data|persistence|repositor(y|ies)|entities|schemas?)(\/|$)/i, "data"],
  [/(^|\/)(components?|views?|pages?|ui|layouts?|screens?)(\/|$)/i, "ui"],
  [/(^|\/)(middleware|plugins?|interceptors?|guards?)(\/|$)/i, "middleware"],
  [/(^|\/)(utils?|helpers?|common|shared|tools?)(\/|$)/i, "utility"],
  [/(^|\/)(config|constants?|env|settings?)(\/|$)/i, "config"],
  [/(^|\/)(__tests__|tests?|specs?)(\/|$)/i, "test"],
  [/(^|\/)(types?|interfaces?|contracts?|dtos?)(\/|$)/i, "types"],
  [/(^|\/)(stores?|state|reducers?|actions?|slices?)(\/|$)/i, "state"],
  [/(^|\/)(docker|infra|deployment)(\/|$)/i, "infrastructure"],
  [/(^|\/)(docs?|documentation)(\/|$)/i, "documentation"],
];

function matchPattern(group) {
  const rule = patternRules.find(([pattern]) => pattern.test(group));
  return rule ? rule[1] : "unknown";
}

const patternMatches = Object.fromEntries(
  Object.keys(directoryGroups)
    .sort()
    .map((group) => [group, matchPattern(group)]),
);

const paths = fileNodes.map((node) => normalized(node.filePath || node.name));
const deploymentTopology = {
  hasDockerfile: paths.some((file) => /(^|\/)Dockerfile(\.|$)/.test(file)),
  hasCompose: paths.some((file) =>
    /(^|\/)docker-compose\.(ya?ml)$/i.test(file),
  ),
  hasK8s:
    paths.some((file) => /(^|\/)(k8s|kubernetes)\//i.test(file)) ||
    paths.some((file) => /\.k8s\.ya?ml$/i.test(file)),
  hasTerraform: paths.some((file) => /\.tf(vars)?$/.test(file)),
  hasCI:
    paths.some((file) => /(^|\/)\.github\/workflows\//.test(file)) ||
    paths.includes(".gitlab-ci.yml") ||
    paths.includes("Jenkinsfile"),
  infraFiles: fileNodes
    .filter((node) => ["service", "resource", "pipeline"].includes(node.type))
    .map((node) => node.filePath)
    .filter(Boolean)
    .sort(),
};

const dataPipeline = {
  schemaFiles: fileNodes
    .filter((node) => node.type === "schema")
    .map((node) => node.filePath),
  migrationFiles: fileNodes
    .filter((node) => node.type === "table")
    .map((node) => node.filePath),
  dataModelFiles: fileNodes
    .filter(
      (node) =>
        /\/db\/(models|knowledge_repo|schema_repo|business_db|session)\.py$/.test(
          normalized(node.filePath),
        ) ||
        /\/domain\//.test(normalized(node.filePath)),
    )
    .map((node) => node.filePath),
  apiHandlerFiles: fileNodes
    .filter(
      (node) =>
        /\/a2a\//.test(normalized(node.filePath)) ||
        /\/graph\/builder\.py$/.test(normalized(node.filePath)),
    )
    .map((node) => node.filePath),
};

const docGroups = new Set(
  fileNodes
    .filter((node) => node.type === "document")
    .map(groupFor),
);
const allGroups = Object.keys(directoryGroups).sort();
const undocumentedGroups = allGroups.filter((group) => !docGroups.has(group));
const docCoverage = {
  groupsWithDocs: docGroups.size,
  totalGroups: allGroups.length,
  coverageRatio: allGroups.length
    ? Number((docGroups.size / allGroups.length).toFixed(3))
    : 0,
  undocumentedGroups,
};

const directionMap = new Map();
for (const { from, to, count } of interGroupImports) {
  const key = [from, to].sort().join("\u0000");
  const entry = directionMap.get(key) || { a: from, b: to, ab: 0, ba: 0 };
  if (from < to) entry.ab += count;
  else entry.ba += count;
  directionMap.set(key, entry);
}
const dependencyDirection = [];
for (const entry of directionMap.values()) {
  if (entry.ab === entry.ba) continue;
  dependencyDirection.push(
    entry.ab > entry.ba
      ? { dependent: entry.a, dependsOn: entry.b }
      : { dependent: entry.b, dependsOn: entry.a },
  );
}
dependencyDirection.sort(
  (a, b) =>
    a.dependent.localeCompare(b.dependent) ||
    a.dependsOn.localeCompare(b.dependsOn),
);

const filesPerGroup = Object.fromEntries(
  Object.entries(directoryGroups)
    .map(([group, ids]) => [group, ids.length])
    .sort(([a], [b]) => a.localeCompare(b)),
);
const nodeTypeCounts = Object.fromEntries(
  Object.entries(nodeTypeGroups)
    .map(([type, ids]) => [type, ids.length])
    .sort(([a], [b]) => a.localeCompare(b)),
);

const sortedFanIn = Object.fromEntries(
  Object.entries(fanIn).sort((a, b) => b[1] - a[1]),
);
const sortedFanOut = Object.fromEntries(
  Object.entries(fanOut).sort((a, b) => b[1] - a[1]),
);

const output = {
  scriptCompleted: true,
  directoryGroups,
  nodeTypeGroups,
  crossCategoryEdges,
  interGroupImports,
  intraGroupDensity,
  patternMatches,
  deploymentTopology,
  dataPipeline,
  docCoverage,
  dependencyDirection,
  fileStats: {
    totalFileNodes: fileNodes.length,
    filesPerGroup,
    nodeTypeCounts,
  },
  fileFanIn: sortedFanIn,
  fileFanOut: sortedFanOut,
};

fs.writeFileSync(outputPath, JSON.stringify(output, null, 2));
console.log(
  `ua-arch-analyze: files=${fileNodes.length} groups=${allGroups.length} imports=${importEdges.length}`,
);
