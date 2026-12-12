// Prints the in-browser blast radius (lib/graphAlgo.ts localBlastRadius) for every FILE node of the
// graph read from stdin. Used by backend/tests/test_impact_parity.py to prove parity with the engine.
// Requires Node >= 22.18 (built-in TypeScript type stripping).
import { localBlastRadius } from "../lib/graphAlgo.ts";

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const graph = JSON.parse(Buffer.concat(chunks).toString("utf8"));
const files = graph.nodes.filter((n) => (n.node_type ?? "file") === "file");
const result = Object.fromEntries(files.map((n) => [n.id, localBlastRadius(graph, n.id)]));
process.stdout.write(JSON.stringify(result));
