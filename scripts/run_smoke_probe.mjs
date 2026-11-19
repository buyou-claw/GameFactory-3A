#!/usr/bin/env node
/**
 * scripts/run_smoke_probe.mjs
 *
 * Thin probe wrapper: run the CPU chain smoke test and report its exit code on
 * stdout so a harness probe can read the number.
 *
 *   node scripts/run_smoke_probe.mjs            # every stubbed kind
 *   node scripts/run_smoke_probe.mjs --kind tpose
 *
 * stdio is inherited (no piped capture), so the child's output reaches the
 * caller directly and no shell is involved.
 */
import { spawnSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(here, "..");
const smoke = resolve(repoRoot, "test", "harness", "smoke.py");

const result = spawnSync("python", [smoke, ...process.argv.slice(2)], {
  cwd: repoRoot,
  stdio: "inherit",
});

if (result.error) {
  console.log(`smoke exit_code=NA error=${result.error.code ?? result.error.message}`);
  process.exit(1);
}

console.log(`smoke exit_code=${result.status}`);
process.exit(result.status === 0 ? 0 : 1);
