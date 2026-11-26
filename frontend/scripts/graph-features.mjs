// Runs the frontend's graph features (lib/*.ts) on a graph read from stdin and prints JSON:
// architecture health, the Mermaid export, and the Cycle Breaker refactor template for the first cycle.
// Used by backend/tests/test_graph_features.py. Requires Node >= 22.18 (built-in TypeScript type stripping).
import { architectureHealth, cycleBreakPlan, cyclePath, localBlastRadius, topHotspot } from "../lib/graphAlgo.ts";
import { buildMermaid } from "../lib/mermaid.ts";
import { planExtraction, validateAiPatch } from "../lib/refactorDiff.ts";

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const { graph, impactTarget, aiAnswers = [] } = JSON.parse(Buffer.concat(chunks).toString("utf8"));

const impact = impactTarget ? localBlastRadius(graph, impactTarget) : null;
let template = null;
if (graph.cycles.length) {
  const cycle = graph.cycles[0];
  const plan = cycleBreakPlan(cycle, graph.edges);
  const picked = planExtraction(graph, plan.singleCuts.length ? plan.singleCuts : plan.cutSet, cyclePath(cycle, graph.edges));
  template = picked ? picked.template : { ok: false, reason: "no cut" };
}
const newFile = template?.ok ? template.newFile : "x";
process.stdout.write(
  JSON.stringify({
    health: architectureHealth(graph),
    hotspot: topHotspot(graph),
    // cut edges as indexes into graph.edges, so callers can compare them with a reference
    plans: graph.cycles.map((c) => {
      const p = cycleBreakPlan(c, graph.edges);
      const at = (e) => graph.edges.indexOf(e);
      return { singleCuts: p.singleCuts.map(at), cutSet: p.cutSet.map(at), internalEdgeCount: p.internalEdgeCount, remainingCyclicFiles: p.remainingCyclicFiles };
    }),
    mermaid: buildMermaid(graph, impact),
    template,
    aiChecks: aiAnswers.map((a) => validateAiPatch(a, graph, newFile)),
  }),
);
