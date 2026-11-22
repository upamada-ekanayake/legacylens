// Runs the frontend's graph features (lib/*.ts) on a graph read from stdin and prints JSON:
// architecture health, the Mermaid export, and the Cycle Breaker refactor template for the first cycle.
// Used by backend/tests/test_graph_features.py. Requires Node >= 22.18 (built-in TypeScript type stripping).
import { architectureHealth, cycleBreakPlan, cyclePath, localBlastRadius } from "../lib/graphAlgo.ts";
import { buildMermaid } from "../lib/mermaid.ts";
import { buildExtractionTemplate, pickExtractionCut, validateAiPatch } from "../lib/refactorDiff.ts";

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const { graph, impactTarget, aiAnswers = [] } = JSON.parse(Buffer.concat(chunks).toString("utf8"));

const impact = impactTarget ? localBlastRadius(graph, impactTarget) : null;
let template = null;
if (graph.cycles.length) {
  const cycle = graph.cycles[0];
  const plan = cycleBreakPlan(cycle, graph.edges);
  const cut = pickExtractionCut(graph, plan.singleCuts.length ? plan.singleCuts : plan.cutSet);
  template = cut ? buildExtractionTemplate(graph, cut, cyclePath(cycle, graph.edges)) : { ok: false, reason: "no cut" };
}
const newFile = template?.ok ? template.newFile : "x";
process.stdout.write(
  JSON.stringify({
    health: architectureHealth(graph),
    mermaid: buildMermaid(graph, impact),
    template,
    aiChecks: aiAnswers.map((a) => validateAiPatch(a, graph, newFile)),
  }),
);
