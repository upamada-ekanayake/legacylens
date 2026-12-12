// Unit tests for the function detail view (Part 5). Runs with `node --test` on Node >= 22.18, which strips
// the TypeScript types of lib/graphAlgo.ts. Also run by backend/tests/test_function_view_ui.py.
import test from "node:test";
import assert from "node:assert/strict";

import { fileOnlyGraph, functionFocusLine, getFunctionSubgraph } from "../lib/graphAlgo.ts";

const file = (id) => ({ id, label: id.split("/").pop(), kind: "file", path: id, summary: "", risk_level: "low" });
const fn = (path, name, start_line) => ({
  id: `${path}#${name}`,
  label: name,
  kind: "symbol",
  node_type: "function",
  path,
  start_line,
  summary: "",
  risk_level: "low",
});

const graph = {
  source_type: "github",
  repo_name: "t/x",
  ingestion: "github",
  warnings: [],
  nodes: [
    file("app/A.java"),
    file("app/B.java"),
    fn("app/A.java", "doWork", 12),
    fn("app/A.java", "helper", 30),
    fn("app/A.java", "log", 44),
    fn("app/B.java", "other", 5),
  ],
  edges: [
    { source: "app/A.java", target: "app/A.java#doWork", relation: "contains", symbols: [] },
    { source: "app/A.java", target: "app/A.java#helper", relation: "contains", symbols: [] },
    { source: "app/A.java", target: "app/A.java#log", relation: "contains", symbols: [] },
    { source: "app/B.java", target: "app/B.java#other", relation: "contains", symbols: [] },
    { source: "app/A.java#doWork", target: "app/A.java#helper", relation: "calls", symbols: [] },
    { source: "app/A.java#doWork", target: "app/B.java#other", relation: "calls", symbols: [] },
    { source: "app/A.java#helper", target: "app/A.java#doWork", relation: "calls", symbols: [] },
  ],
  cycles: [],
};

test("returns only the selected file's function nodes, in source order", () => {
  const { nodes } = getFunctionSubgraph(graph, "app/A.java");
  assert.deepEqual(
    nodes.map((n) => n.label),
    ["doWork", "helper", "log"],
  );
});

test("keeps only calls whose two ends are functions of that file", () => {
  const { edges } = getFunctionSubgraph(graph, "app/A.java");
  assert.deepEqual(
    edges.map((e) => `${e.source}->${e.target}`),
    ["app/A.java#doWork->app/A.java#helper", "app/A.java#helper->app/A.java#doWork"],
  );
  // The call into app/B.java is not drawn, because that node is not in this view.
  assert.equal(
    edges.some((e) => e.target.startsWith("app/B.java")),
    false,
  );
});

test("each file gets its own subgraph", () => {
  const other = getFunctionSubgraph(graph, "app/B.java");
  assert.deepEqual(
    other.nodes.map((n) => n.label),
    ["other"],
  );
  assert.deepEqual(other.edges, []);
});

test("unknown or function id gives an empty subgraph", () => {
  assert.deepEqual(getFunctionSubgraph(graph, "app/Missing.java"), { nodes: [], edges: [] });
  assert.deepEqual(getFunctionSubgraph(graph, "app/A.java#doWork"), { nodes: [], edges: [] });
});

test("the main canvas view still hides function nodes", () => {
  const view = fileOnlyGraph(graph);
  assert.deepEqual(
    view.nodes.map((n) => n.id),
    ["app/A.java", "app/B.java"],
  );
  assert.equal(view.edges.length, 0);
});

test("focus line comes from start_line", () => {
  const nodes = getFunctionSubgraph(graph, "app/A.java").nodes;
  assert.equal(functionFocusLine(nodes[0]), 12);
  assert.equal(functionFocusLine(nodes[2]), 44);
  assert.equal(functionFocusLine({ ...nodes[0], start_line: null }), null);
  assert.equal(functionFocusLine({ ...nodes[0], start_line: 0 }), null);
  assert.equal(functionFocusLine(undefined), null);
});
