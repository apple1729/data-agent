import fs from "node:fs";

const root = "D:\\Pro work\\data-agent";
const extracted = JSON.parse(
  fs.readFileSync(`${root}\\.ua\\tmp\\ua-file-extract-results-2.json`, "utf8"),
);
const batches = JSON.parse(
  fs.readFileSync(`${root}\\.ua\\intermediate\\batches.json`, "utf8"),
);
const batch = batches.batches.find((item) => item.batchIndex === 2);
const input = JSON.parse(
  fs.readFileSync(`${root}\\.ua\\tmp\\ua-file-analyzer-input-2.json`, "utf8"),
);

const fileMeta = {
  "data-agent-py/app/__init__.py": {
    summary: "Marks the Python application as an importable package.",
    tags: ["python", "package", "entry-point"],
    complexity: "simple",
  },
  "data-agent-py/app/a2a/agent_card.py": {
    summary:
      "Builds the A2A agent card that advertises the service name, JSON-RPC interface, streaming capability, and SQL skill to clients.",
    tags: ["a2a", "discovery", "agent-card", "api"],
    complexity: "moderate",
  },
  "data-agent-py/app/db/business_db.py": {
    summary:
      "Resolves and opens BIRD SQLite business databases, separating queryable source data from PostgreSQL metadata.",
    tags: ["database", "sqlite", "bird", "data-access"],
    complexity: "simple",
  },
  "data-agent-py/app/db/knowledge_repo.py": {
    summary:
      "Retrieves complete historical question-answer records by vector metadata identifiers.",
    tags: ["repository", "knowledge", "question-answer", "database"],
    complexity: "simple",
  },
  "data-agent-py/app/db/models.py": {
    summary:
      "Defines the SQLAlchemy models for tables, columns, foreign keys, glossaries, and historical questions used by the retrieval system.",
    tags: ["data-model", "sqlalchemy", "schema", "database"],
    complexity: "moderate",
  },
  "data-agent-py/app/db/schema_repo.py": {
    summary:
      "Queries database schemas with eager-loaded columns and foreign-key endpoints for table-relation reasoning and prompt construction.",
    tags: ["repository", "schema", "foreign-key", "sqlalchemy"],
    complexity: "moderate",
  },
  "data-agent-py/app/db/session.py": {
    summary:
      "Creates the PostgreSQL engine, connection health settings, and shared SQLAlchemy session factory for metadata storage.",
    tags: ["database", "session", "postgresql", "sqlalchemy"],
    complexity: "simple",
  },
  "data-agent-py/app/graph/nodes/scheme_recall.py": {
    summary:
      "Provides the asynchronous schema-recall graph node that searches table and column knowledge by the rewritten query.",
    tags: ["langgraph", "retrieval", "schema", "graph-node"],
    complexity: "moderate",
  },
  "data-agent-py/app/main.py": {
    summary:
      "Assembles the FastAPI application from the A2A agent card, graph executor, task store, and SDK-provided streaming routes.",
    tags: ["entry-point", "fastapi", "a2a", "application-bootstrap"],
    complexity: "moderate",
  },
  "data-agent-py/app/retrieval/__init__.py": {
    summary: "Marks the retrieval subsystem as an importable package.",
    tags: ["python", "package", "retrieval"],
    complexity: "simple",
  },
  "data-agent-py/app/retrieval/document_mapper.py": {
    summary:
      "Converts tables, columns, glossaries, and historical questions into vector documents with database and type metadata.",
    tags: ["retrieval", "document-mapping", "vector-search", "serialization"],
    complexity: "moderate",
  },
  "data-agent-py/app/retrieval/embeddings.py": {
    summary:
      "Wraps DashScope's OpenAI-compatible embedding API, lazily creates the client, and preserves embedding response order.",
    tags: ["embeddings", "dashscope", "openai-compatible", "retrieval"],
    complexity: "simple",
  },
  "data-agent-py/app/retrieval/vector_store.py": {
    summary:
      "Creates and queries the PostgreSQL pgvector store, writing document embeddings and filtering similarity searches by database and vector type.",
    tags: ["pgvector", "vector-store", "postgresql", "retrieval"],
    complexity: "moderate",
  },
  "data-agent-py/app/settings.py": {
    summary:
      "Loads environment-driven application, PostgreSQL, model, sandbox, and BIRD dataset settings with runtime defaults.",
    tags: ["configuration", "environment", "settings", "runtime"],
    complexity: "moderate",
  },
  "data-agent-py/scripts/ingest_bird.py": {
    summary:
      "Idempotently imports BIRD schemas and historical knowledge into PostgreSQL, then batches and stores their embeddings in pgvector.",
    tags: ["data-pipeline", "ingestion", "bird", "embeddings"],
    complexity: "complex",
  },
  "data-agent-py/scripts/search_demo.py": {
    summary:
      "Provides a command-line demonstration that searches tables, columns, glossaries, and historical questions for a natural-language query.",
    tags: ["cli", "retrieval", "diagnostics", "demonstration"],
    complexity: "moderate",
  },
};

const symbolMeta = {
  "build_agent_card": [
    "Constructs the A2A discovery card with a JSON-RPC interface, streaming support, and SQL skill metadata.",
    ["a2a", "discovery", "agent-card"],
  ],
  "get_database_path": [
    "Resolves the conventional BIRD SQLite file path for a database identifier.",
    ["path", "sqlite", "bird"],
  ],
  "connect": [
    "Opens a SQLite connection after verifying that the BIRD database file exists.",
    ["connection", "sqlite", "validation"],
  ],
  "available_databases": [
    "Lists the locally available BIRD database directories in sorted order.",
    ["database", "discovery", "filesystem"],
  ],
  "find_questions_by_ids": [
    "Loads complete historical question records for a batch of vector result identifiers.",
    ["repository", "query", "knowledge"],
  ],
  "find_foreign_keys_by_database": [
    "Loads a database's foreign keys with both endpoint columns and their tables eagerly resolved.",
    ["foreign-key", "query", "schema"],
  ],
  "find_tables_with_columns": [
    "Loads a selected batch of tables together with their columns.",
    ["query", "schema", "columns"],
  ],
  "find_all_tables_with_columns": [
    "Loads every table and column for one database in deterministic name order.",
    ["query", "schema", "database"],
  ],
  "find_tables_by_database_and_names": [
    "Loads tables selected by database and table-name set for final relation expansion.",
    ["query", "schema", "lookup"],
  ],
  "scheme_recall_node": [
    "Runs table and column vector searches asynchronously and returns the recalled schema into graph state.",
    ["graph-node", "retrieval", "schema"],
  ],
  "build_app": [
    "Builds the FastAPI app and wires the A2A request handler, task store, and discovery/JSON-RPC routes.",
    ["application-bootstrap", "fastapi", "a2a"],
  ],
  "from_table": [
    "Maps a table model to an embeddable document containing table and database metadata.",
    ["mapping", "vector-search", "table"],
  ],
  "from_column": [
    "Maps a column model and owning table to an embeddable document with table and column identifiers.",
    ["mapping", "vector-search", "column"],
  ],
  "from_glossary": [
    "Maps a glossary record to a searchable sentence with database and business-term metadata.",
    ["mapping", "glossary", "vector-search"],
  ],
  "from_question": [
    "Maps a historical question to an embeddable document while retaining its record identifier for answer lookup.",
    ["mapping", "question-answer", "vector-search"],
  ],
  "_get_client": [
    "Lazily creates and caches the OpenAI-compatible DashScope client after validating the API key.",
    ["factory", "singleton", "dashscope"],
  ],
  "embed_texts": [
    "Embeds a batch of texts with DashScope and restores response ordering by provider index.",
    ["embeddings", "batch", "dashscope"],
  ],
  "embed_one": [
    "Embeds one text through the batch embedding function for retrieval and diagnostics.",
    ["embeddings", "utility", "retrieval"],
  ],
  "init_schema": [
    "Creates the pgvector table, metadata index, and cosine-distance embedding index idempotently.",
    ["pgvector", "schema", "initialization"],
  ],
  "add_documents": [
    "Validates document-vector alignment and bulk inserts vectorized documents into PostgreSQL.",
    ["pgvector", "batch-insert", "validation"],
  ],
  "search": [
    "Executes a filtered pgvector similarity search and returns rows ranked by cosine similarity.",
    ["pgvector", "similarity-search", "filtering"],
  ],
  "count": [
    "Counts all rows currently stored in the vector table.",
    ["pgvector", "diagnostics", "count"],
  ],
  "search_by_text": [
    "Embeds a text query and runs a filtered vector-store search in one retrieval helper.",
    ["retrieval", "embeddings", "vector-search"],
  ],
  "_to_vector_literal": [
    "Serializes a numeric embedding list into the string literal accepted by pgvector.",
    ["serialization", "pgvector", "formatting"],
  ],
  "load_json": [
    "Loads a JSON dataset file from the configured BIRD data directory with an existence check.",
    ["file-io", "json", "ingestion"],
  ],
  "reset_tables": [
    "Truncates the five metadata tables and restarts identities before an idempotent import.",
    ["database", "reset", "idempotency"],
  ],
  "_primary_key_indexes": [
    "Normalizes BIRD primary-key declarations, including composite keys, into a flat index set.",
    ["normalization", "primary-key", "bird"],
  ],
  "ingest_schema": [
    "Imports BIRD tables, columns, primary-key markers, and foreign keys into SQLAlchemy models.",
    ["ingestion", "schema", "foreign-key"],
  ],
  "ingest_knowledge": [
    "Imports deduplicated BIRD evidence as glossaries and all question-SQL pairs as historical knowledge.",
    ["ingestion", "glossary", "question-answer"],
  ],
  "build_vector_documents": [
    "Transforms all imported tables, columns, glossaries, and questions into an ordered document collection.",
    ["document-mapping", "batch", "retrieval"],
  ],
  "ingest_vectors": [
    "Initializes the vector table, embeds documents in bounded batches, and reports ingestion completion.",
    ["embeddings", "batch-processing", "pgvector"],
  ],
  "search_all": [
    "Searches all four knowledge categories and prints ranked, truncated results for a query.",
    ["cli", "retrieval", "diagnostics"],
  ],
  "main": [
    "Runs the module's command-line workflow and validates required runtime configuration.",
    ["entry-point", "cli", "application-bootstrap"],
  ],
};

const classMeta = {
  "data-agent-py/app/db/models.py:Base": [
    "Provides the declarative SQLAlchemy base used by all metadata ORM models.",
    ["base-class", "sqlalchemy", "data-model"],
    "simple",
  ],
  "data-agent-py/app/db/models.py:DbTable": [
    "Represents an imported business table with its readable description, database identifier, and column relationship.",
    ["data-model", "table", "sqlalchemy"],
    "moderate",
  ],
  "data-agent-py/app/db/models.py:DbColumn": [
    "Represents a table column with type, readable description, primary-key marker, and owning table.",
    ["data-model", "column", "sqlalchemy"],
    "moderate",
  ],
  "data-agent-py/app/db/models.py:DbForeignKey": [
    "Represents a relationship between source and target columns with both ORM endpoints resolved.",
    ["data-model", "foreign-key", "sqlalchemy"],
    "moderate",
  ],
  "data-agent-py/app/db/models.py:GlossaryKnowledge": [
    "Stores database-specific business evidence, synonyms, and human-readable descriptions.",
    ["data-model", "glossary", "knowledge"],
    "moderate",
  ],
  "data-agent-py/app/db/models.py:QuestionKnowledge": [
    "Stores historical natural-language questions and their canonical SQL answers.",
    ["data-model", "question-answer", "knowledge"],
    "moderate",
  ],
  "data-agent-py/app/retrieval/document_mapper.py:VectorDocument": [
    "Carries embeddable text together with metadata used to filter vector searches.",
    ["data-model", "vector-search", "metadata"],
    "simple",
  ],
};

const nodes = [];
const edges = [];
const filePaths = new Set();
const knownExternalNodeIds = new Set();

for (const neighbors of Object.values(batch.neighborMap ?? {})) {
  for (const neighbor of neighbors) {
    for (const symbol of neighbor.symbols ?? []) {
      knownExternalNodeIds.add(`function:${neighbor.path}:${symbol}`);
      knownExternalNodeIds.add(`class:${neighbor.path}:${symbol}`);
    }
  }
}

for (const file of extracted.results) {
  filePaths.add(file.path);
  const meta = fileMeta[file.path];
  if (!meta) {
    throw new Error(`Missing file metadata for ${file.path}`);
  }
  nodes.push({
    id: `file:${file.path}`,
    type: "file",
    name: file.path.split("/").at(-1),
    filePath: file.path,
    summary: meta.summary,
    tags: meta.tags,
    complexity: meta.complexity,
  });

  for (const fn of file.functions ?? []) {
    const metaValue = symbolMeta[fn.name];
    if (!metaValue) {
      throw new Error(`Missing symbol metadata for ${file.path}:${fn.name}`);
    }
    const [summary, tags] = metaValue;
    const span = fn.endLine - fn.startLine + 1;
    const complexity = span >= 50 ? "complex" : span >= 12 ? "moderate" : "simple";
    const id = `function:${file.path}:${fn.name}`;
    nodes.push({
      id,
      type: "function",
      name: fn.name,
      filePath: file.path,
      lineRange: [fn.startLine, fn.endLine],
      summary,
      tags,
      complexity,
    });
    edges.push({
      source: `file:${file.path}`,
      target: id,
      type: "contains",
      direction: "forward",
      weight: 1.0,
    });
  }

  for (const cls of file.classes ?? []) {
    const key = `${file.path}:${cls.name}`;
    const metaValue = classMeta[key];
    if (!metaValue) {
      throw new Error(`Missing class metadata for ${key}`);
    }
    const [summary, tags, complexity] = metaValue;
    const id = `class:${file.path}:${cls.name}`;
    nodes.push({
      id,
      type: "class",
      name: cls.name,
      filePath: file.path,
      lineRange: [cls.startLine, cls.endLine],
      summary,
      tags,
      complexity,
    });
    edges.push({
      source: `file:${file.path}`,
      target: id,
      type: "contains",
      direction: "forward",
      weight: 1.0,
    });
  }
}

const nodeIds = new Set(nodes.map((node) => node.id));
for (const file of extracted.results) {
  for (const exported of file.exports ?? []) {
    const target = nodeIds.has(`function:${file.path}:${exported.name}`)
      ? `function:${file.path}:${exported.name}`
      : `class:${file.path}:${exported.name}`;
    if (!nodeIds.has(target)) {
      throw new Error(`Export target missing for ${target}`);
    }
    edges.push({
      source: `file:${file.path}`,
      target,
      type: "exports",
      direction: "forward",
      weight: 0.8,
    });
  }
}

for (const [filePath, imports] of Object.entries(input.batchImportData)) {
  for (const imported of imports) {
    edges.push({
      source: `file:${filePath}`,
      target: `file:${imported}`,
      type: "imports",
      direction: "forward",
      weight: 0.7,
    });
  }
}

const calls = [
  [
    "data-agent-py/app/graph/nodes/scheme_recall.py:scheme_recall_node",
    "data-agent-py/app/retrieval/vector_store.py:search_by_text",
  ],
  [
    "data-agent-py/app/main.py:build_app",
    "data-agent-py/app/a2a/agent_card.py:build_agent_card",
  ],
  [
    "data-agent-py/app/main.py:build_app",
    "data-agent-py/app/a2a/executor.py:GraphAgentExecutor",
  ],
  [
    "data-agent-py/app/retrieval/vector_store.py:search_by_text",
    "data-agent-py/app/retrieval/embeddings.py:embed_one",
  ],
  [
    "data-agent-py/scripts/ingest_bird.py:build_vector_documents",
    "data-agent-py/app/retrieval/document_mapper.py:from_table",
  ],
  [
    "data-agent-py/scripts/ingest_bird.py:build_vector_documents",
    "data-agent-py/app/retrieval/document_mapper.py:from_column",
  ],
  [
    "data-agent-py/scripts/ingest_bird.py:build_vector_documents",
    "data-agent-py/app/retrieval/document_mapper.py:from_glossary",
  ],
  [
    "data-agent-py/scripts/ingest_bird.py:build_vector_documents",
    "data-agent-py/app/retrieval/document_mapper.py:from_question",
  ],
  [
    "data-agent-py/scripts/ingest_bird.py:ingest_vectors",
    "data-agent-py/app/retrieval/vector_store.py:init_schema",
  ],
  [
    "data-agent-py/scripts/ingest_bird.py:ingest_vectors",
    "data-agent-py/app/retrieval/embeddings.py:embed_texts",
  ],
  [
    "data-agent-py/scripts/ingest_bird.py:ingest_vectors",
    "data-agent-py/app/retrieval/vector_store.py:add_documents",
  ],
  [
    "data-agent-py/scripts/ingest_bird.py:ingest_vectors",
    "data-agent-py/app/retrieval/vector_store.py:count",
  ],
  [
    "data-agent-py/scripts/search_demo.py:search_all",
    "data-agent-py/app/retrieval/embeddings.py:embed_one",
  ],
  [
    "data-agent-py/scripts/search_demo.py:search_all",
    "data-agent-py/app/retrieval/vector_store.py:search",
  ],
];

for (const [sourceFileSymbol, targetFileSymbol] of calls) {
  const [sourcePath, sourceSymbol] = sourceFileSymbol.split(/:(?=[^:]+$)/);
  const [targetPath, targetSymbol] = targetFileSymbol.split(/:(?=[^:]+$)/);
  const source = nodeIds.has(`function:${sourcePath}:${sourceSymbol}`)
    ? `function:${sourcePath}:${sourceSymbol}`
    : `class:${sourcePath}:${sourceSymbol}`;
  const target = nodeIds.has(`function:${targetPath}:${targetSymbol}`)
    ? `function:${targetPath}:${targetSymbol}`
    : `class:${targetPath}:${targetSymbol}`;
  if (
    !nodeIds.has(source) ||
    (!nodeIds.has(target) && !knownExternalNodeIds.has(target))
  ) {
    throw new Error(`Call endpoint missing: ${source} -> ${target}`);
  }
  edges.push({
    source,
    target,
    type: "calls",
    direction: "forward",
    weight: 0.8,
  });
}

const uniqueNodes = [...new Map(nodes.map((node) => [node.id, node])).values()];
const uniqueEdges = [
  ...new Map(
    edges.map((edge) => [`${edge.source}|${edge.target}|${edge.type}`, edge]),
  ).values(),
];

if (uniqueNodes.length !== 57) {
  throw new Error(`Expected 57 nodes, got ${uniqueNodes.length}`);
}
if (uniqueNodes.some((node) => node.type === "file" && !filePaths.has(node.filePath))) {
  throw new Error("A file node references an unknown path");
}

const parts = Math.ceil(Math.max(uniqueNodes.length / 60, uniqueEdges.length / 120));
const filesSorted = [...filePaths].sort((a, b) => a.localeCompare(b));
const chunkSize = Math.ceil(filesSorted.length / parts);
const pathToPart = new Map();
for (let index = 0; index < filesSorted.length; index += 1) {
  pathToPart.set(filesSorted[index], Math.floor(index / chunkSize));
}

for (let part = 0; part < parts; part += 1) {
  const partNodeIds = new Set(
    uniqueNodes
      .filter((node) => pathToPart.get(node.filePath) === part)
      .map((node) => node.id),
  );
  const partNodes = uniqueNodes.filter((node) => partNodeIds.has(node.id));
  const partEdges = uniqueEdges.filter((edge) => partNodeIds.has(edge.source));
  const output = { nodes: partNodes, edges: partEdges };
  const suffix = parts === 1 ? "" : `-part-${part + 1}`;
  const outputPath = `${root}\\.ua\\intermediate\\batch-2${suffix}.json`;
  fs.writeFileSync(outputPath, `${JSON.stringify(output, null, 2)}\n`, "utf8");
}

console.log(
  JSON.stringify({
    parts,
    nodes: uniqueNodes.length,
    edges: uniqueEdges.length,
    nodeTypes: Object.fromEntries(
      Object.entries(Object.groupBy(uniqueNodes, (node) => node.type)).map(
        ([type, values]) => [type, values.length],
      ),
    ),
    edgeTypes: Object.fromEntries(
      Object.entries(Object.groupBy(uniqueEdges, (edge) => edge.type)).map(
        ([type, values]) => [type, values.length],
      ),
    ),
  }),
);
