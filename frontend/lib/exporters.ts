import type { GraphPayload, ImpactReport } from "./types";

const TOOL = { name: "LegacyLens", version: "0.2.0", informationUri: "https://github.com/upamada-ekanayake/legacylens" } as const;

const RULES = [
  {
    id: "LL001",
    name: "BlastRadiusDirect",
    shortDescription: { text: "File directly depends on the changed file." },
    defaultConfiguration: { level: "warning" },
  },
  {
    id: "LL002",
    name: "BlastRadiusTransitive",
    shortDescription: { text: "File transitively depends on the changed file." },
    defaultConfiguration: { level: "note" },
  },
  {
    id: "LL003",
    name: "CircularDependency",
    shortDescription: { text: "File participates in a circular import." },
    defaultConfiguration: { level: "warning" },
  },
] as const;

function location(uri: string) {
  return { physicalLocation: { artifactLocation: { uri } } };
}

/** SARIF 2.1.0 log built only from parsed facts (impact report + detected cycles). */
export function buildSarif(graph: GraphPayload, impact: ImpactReport | null) {
  const results: object[] = [];
  if (impact) {
    for (const uri of impact.direct_impacts) {
      results.push({
        ruleId: "LL001",
        level: "warning",
        message: { text: `${uri} depends on ${impact.target_id} (import or HTTP call); changes to it can affect this file directly.` },
        locations: [location(uri)],
      });
    }
    for (const uri of impact.transitive_impacts) {
      results.push({
        ruleId: "LL002",
        level: "note",
        message: { text: `${uri} depends on ${impact.target_id} through other files; re-test after changes.` },
        locations: [location(uri)],
      });
    }
  }
  for (const cycle of graph.cycles) {
    for (const uri of cycle.nodes) {
      results.push({
        ruleId: "LL003",
        level: "warning",
        message: { text: cycle.description },
        locations: [location(uri)],
      });
    }
  }
  return {
    $schema: "https://json.schemastore.org/sarif-2.1.0.json",
    version: "2.1.0",
    runs: [
      {
        tool: { driver: { ...TOOL, rules: RULES } },
        automationDetails: { id: `legacylens/${graph.repo_name}/${impact?.target_id ?? "graph"}` },
        results,
      },
    ],
  };
}

export function buildManifest(graph: GraphPayload, impact: ImpactReport | null) {
  return {
    generator: `${TOOL.name} ${TOOL.version}`,
    generated_at: new Date().toISOString(),
    repository: graph.repo_name,
    source_type: graph.source_type,
    truncated: graph.truncated,
    totals: { files: graph.nodes.length, edges: graph.edges.length, cycles: graph.cycles.length },
    blast_radius: impact,
    cycles: graph.cycles,
  };
}

export function safeFileName(text: string): string {
  return text.replace(/[^a-z0-9._-]+/gi, "_").replace(/^_+|_+$/g, "") || "legacylens";
}

export function downloadJson(fileName: string, data: unknown): void {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1_000);
}
