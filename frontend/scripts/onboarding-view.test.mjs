// Gate 2: render the Start Here sections with mock data and check the DOM text.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const out = mkdtempSync(join(process.cwd(), ".tmp-onboarding-"));
try {
  execFileSync(process.execPath, ["node_modules/typescript/bin/tsc", "components/OnboardingDashboard.tsx", "components/icons.tsx", "lib/api.ts", "lib/types.ts",
    "--outDir", out, "--jsx", "react-jsx", "--module", "commonjs", "--target", "es2022",
    "--moduleResolution", "node", "--skipLibCheck", "--esModuleInterop"], { stdio: "inherit" });
  const require = createRequire(import.meta.url);
  const { OnboardingView } = require(join(out, "components", "OnboardingDashboard.js"));
  const summary = {
    files: 12,
    riskiest: [{ path: "core/db.py", risk_score: 80, direct: 3, transitive: 1, is_test: false }],
    cycles: [{ files: ["loop/a.py", "loop/b.py"], description: "2 files import each other" }],
    entry_points: [{ path: "core/db.py", imported_by: 3, symbols: 5 }],
    note: "test data",
  };
  const html = renderToStaticMarkup(createElement(OnboardingView, { summary, onSelectFile() {}, onBreakCycle() {} }));
  assert.match(html, /core\/db\.py/, "top risk file is rendered");
  assert.match(html, /loop\/a\.py/, "cycle file is rendered");
  assert.match(html, /80\/100/, "risk score is rendered");
  assert.match(html, /Break Cycle/, "cycle action is rendered");
  assert.match(html, /Imported by 3 files/, "entry-point fan-in is rendered");
  assert.match(html, /no tests/, "missing-test warning is rendered");
  console.log("onboarding view: ok");
} finally {
  rmSync(out, { recursive: true, force: true });
}
