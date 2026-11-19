#!/usr/bin/env node
/**
 * scripts/verify_smoke_preflight.mjs
 *
 * Proves that `test/harness/smoke.py` reports a MISSING DEPENDENCY instead of
 * crashing with an opaque mid-run traceback.
 *
 * Fault injection: temporarily rename the installed `trimesh` package inside
 * the active interpreter's site-packages, run the smoke test, assert the
 * preflight fired, then restore the package. The restore runs in a `finally`
 * block and is verified afterwards; the repository is never modified.
 *
 * Two phases:
 *   1. control  — trimesh present: smoke exits 0 and prints "OK  N kind(s)"
 *   2. injected — trimesh hidden:  smoke exits 3 and prints the install hint
 *
 * Exit 0 only when every assertion holds. stdio of the child is captured, so
 * this script reports the evidence itself.
 */
import { spawnSync } from "node:child_process";
import { existsSync, renameSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(here, "..");
const smoke = resolve(repoRoot, "test", "harness", "smoke.py");

const failures = [];
function check(label, ok, detail = "") {
  const mark = ok ? "PASS" : "FAIL";
  console.log(`  [${mark}] ${label}${detail ? ` — ${detail}` : ""}`);
  if (!ok) failures.push(label);
}

function run(cmd, args) {
  const r = spawnSync(cmd, args, { cwd: repoRoot, encoding: "utf8" });
  if (r.error) throw new Error(`${cmd} failed to start: ${r.error.message}`);
  const raw = `${r.stdout ?? ""}${r.stderr ?? ""}`;
  // smoke.py colourises its verdict, so strip ANSI before matching.
  const out = raw.replace(/\u001b\[[0-9;]*m/g, "");
  return { status: r.status, out, raw };
}

// ── locate the installed trimesh package ──────────────────────────────────────
const probe = run("python", [
  "-c",
  "import site,sys;print('|'.join(site.getsitepackages()+[site.getusersitepackages()]))",
]);
if (probe.status !== 0) {
  console.error("cannot locate site-packages:\n" + probe.out);
  process.exit(1);
}
const roots = probe.out.trim().split("|").filter(Boolean);
const trimeshDir = roots.map((r) => join(r, "trimesh")).find((p) => existsSync(p));
if (!trimeshDir) {
  console.error(
    `trimesh is not installed in any of:\n  ${roots.join("\n  ")}\n` +
      "Install it first: python -m pip install \"trimesh[easy]\"",
  );
  process.exit(1);
}
const backupDir = `${trimeshDir}.a3game-preflight-backup`;
console.log(`trimesh package: ${trimeshDir}`);

// ── phase 1: control ─────────────────────────────────────────────────────────
console.log("\n▶ control (trimesh present)");
const control = run("python", [smoke, "--kind", "3d_object"]);
check("control smoke exits 0", control.status === 0, `exit=${control.status}`);
check("control smoke reports OK", /OK\s+\d+ kind\(s\) passed/.test(control.out));
check(
  "control smoke does NOT print the install hint",
  !control.out.includes("Missing CPU-only dependenc"),
);

// ── phase 2: injected ────────────────────────────────────────────────────────
console.log("\n▶ injected (trimesh hidden)");
let injected = null;
let injectedError = null;
try {
  renameSync(trimeshDir, backupDir);
  injected = run("python", [smoke, "--kind", "3d_object"]);
} catch (err) {
  injectedError = err;
} finally {
  if (existsSync(backupDir)) {
    renameSync(backupDir, trimeshDir);
  }
}

if (injectedError) {
  check("fault injection ran", false, injectedError.message);
} else {
  check("injected smoke exits 3", injected.status === 3, `exit=${injected.status}`);
  check(
    "injected smoke names the missing dependency",
    /Missing CPU-only dependenc/.test(injected.out) && injected.out.includes("trimesh"),
  );
  check(
    "injected smoke prints the pip install hint",
    injected.out.includes("pip install") && injected.out.includes("trimesh[easy]"),
  );
  check(
    "injected smoke does NOT crash with a raw traceback",
    !/ModuleNotFoundError/.test(injected.out),
  );
  check(
    "injected smoke does NOT report a chain failure",
    !/unexpected exception/.test(injected.out),
  );
}

// ── restore verification ─────────────────────────────────────────────────────
console.log("\n▶ restore");
check("trimesh package restored on disk", existsSync(trimeshDir));
check("backup directory cleaned up", !existsSync(backupDir));
const reimport = run("python", ["-c", "import trimesh;print(trimesh.__version__)"]);
check(
  "trimesh imports again",
  reimport.status === 0,
  reimport.out.trim().split("\n").pop(),
);

console.log("\n" + "─".repeat(60));
if (failures.length) {
  console.log(`FAILED  ${failures.length} assertion(s)`);
  for (const f of failures) console.log(`  · ${f}`);
  process.exit(1);
}
console.log("OK  preflight reports the missing dependency and the environment is intact");
