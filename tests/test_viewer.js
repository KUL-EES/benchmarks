// Tests for viewer/app.js (calculations, reference row, strong/weak, older runs), headless:
// fake page elements, fake data requests and a fake Plotly. Needs Node.js.
//     node tests/test_viewer.js
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

// ---------------------------------------------------------------- test data
const RUNS = [
  { id: 1, tags: ["sofia", "zen5_dense", "cclm", "strong"], start: "2026-12-01 10:00:00", change: "", comment: "", wps: 3, done: 3, error: 0 },
  { id: 2, tags: ["sofia", "zen5_dense", "cclm", "weak"], start: "2026-12-01 11:00:00", change: "", comment: "", wps: 3, done: 3, error: 0 },
  { id: 3, tags: ["sofia", "zen5_himem", "lis", "strong"], start: "2026-10-01 10:00:00", change: "", comment: "", wps: 2, done: 2, error: 0 },
  { id: 4, tags: ["sofia", "zen5_dense", "cclm", "strong"], start: "2026-12-02 10:00:00", change: "", comment: "", wps: 1, done: 1, error: 0 },
];
const RESULTS = {
  // strong, new format: model run 90 -> 46 -> 25 s on 16 -> 32 -> 64 cores
  1: { columns: ["jube_wp_id", "benchmark", "Cores", "Subjobs", "Model run (s)", "Model run (std)", "Walltime (s)", "partition"],
       rows: [["0", "cclm", "16", "1", "90", "1.5", "100", "zen5_dense"],
              ["1", "cclm", "32", "1", "46", "", "55", "zen5_dense"],
              ["2", "cclm", "64", "1", "25", "", "30", "zen5_dense"]] },
  // weak, new format: walltime 100 -> 105 -> 120 s for 1 -> 2 -> 4 subjobs
  2: { columns: ["jube_wp_id", "benchmark", "Cores", "Subjobs", "Walltime (s)", "partition"],
       rows: [["0", "cclm", "16", "1", "100", "zen5_dense"],
              ["1", "cclm", "32", "2", "105", "zen5_dense"],
              ["2", "cclm", "64", "4", "120", "zen5_dense"]] },
  // older format: no Cores/Subjobs, benchmark not first, slurm_partition
  3: { columns: ["benchmark", "jube_wp_id", "slurm_partition", "slurm_nodes", "slurm_ntasks_per_node", "slurm_cpus_per_task", "Walltime (s)"],
       rows: [["lis", "0", "zen5_himem", "1", "8", "2", "400"],
              ["lis", "1", "zen5_himem", "2", "8", "2", "220"]] },
  // later run with an extra core count for run 1
  4: { columns: ["jube_wp_id", "benchmark", "Cores", "Subjobs", "Model run (s)", "Walltime (s)", "partition"],
       rows: [["0", "cclm", "128", "1", "15", "20", "zen5_dense"]] },
};

// ---------------------------------------------------------------- fake browser
const elements = {};
const el = (sel) => (elements[sel] ||= { innerHTML: "", textContent: "", className: "", listeners: {},
  addEventListener(type, fn) { this.listeners[type] = fn; } });
const plots = {};
let csv = null;
const ctx = {
  console, setTimeout,
  document: { querySelector: el, documentElement: {}, createElement: () => ({ click() {} }) },
  getComputedStyle: () => ({ getPropertyValue: () => "#000" }),
  Plotly: { newPlot: (id, traces) => { plots[id] = traces; } },
  Blob: class { constructor(parts) { csv = parts.join(""); } },
  URL: Object.assign(URL, { createObjectURL: () => "blob:x", revokeObjectURL: () => {} }),
  fetch: async (url) => ({ ok: true, json: async () =>
    url === "/api/runs" ? RUNS : RESULTS[new URL(url, "http://x").searchParams.get("id")] }),
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "viewer", "app.js"), "utf8"), ctx);

// ---------------------------------------------------------------- helpers
let failures = 0;
const check = (name, got, want, tol = 1e-6) => {
  const ok = typeof want === "number" ? Math.abs(got - want) <= tol : JSON.stringify(got) === JSON.stringify(want);
  console.log(`${ok ? "ok  " : "FAIL"} ${name}${ok ? "" : `: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`);
  if (!ok) failures++;
};
const tick = () => new Promise((r) => setTimeout(r, 10));
const select = async (id, on = true) => { el("#runs").listeners.change({ target: { dataset: { id: String(id) }, checked: on } }); await tick(); };
const series = () => {
  const s = vm.runInContext("buildSeries()", ctx);
  const tc = vm.runInContext("chooseTimeCol(timeColumns())", ctx);
  s.forEach((x) => vm.runInContext("derive", ctx)(x, tc));
  return { s, tc, run: (id) => s.find((x) => x.run === id) };
};

// ---------------------------------------------------------------- tests
(async () => {
  await tick();
  check("run list shows all runs", (el("#runs").innerHTML.match(/class="run"/g) || []).length, 4);

  // strong run, default reference = fewest cores, default time column = Model run (s)
  await select(1);
  let { s, tc, run } = series();
  check("default time column", tc, "Model run (s)");
  check("strong detected", run(1).mode, "strong");
  check("reference = fewest cores", run(1).ref.cores, 16);
  check("speedup at 64 cores = 90/25", run(1).points[2].speed, 3.6);
  check("efficiency at 64 cores = 100*90*16/(25*64)", run(1).points[2].eff, 90);
  check("std column used for error bars", run(1).points[0].std, 1.5);
  check("strong charts drawn", Object.keys(plots).sort(), ["c-strong-e", "c-strong-s", "c-strong-t"]);
  check("ideal time line at 64 cores = 90*16/64", plots["c-strong-t"][1].y[2], 22.5);
  check("core-hours at 64 cores = 30*64/3600", run(1).points[2].coreh, 30 * 64 / 3600);

  // another reference row
  el("#tables").listeners.change({ target: { dataset: { key: run(1).key, wp: "1" } } });
  ({ run } = series());
  check("speedup at 64 cores vs. 32 cores = 46/25", run(1).points[2].speed, 1.84);
  check("efficiency at 64 cores vs. 32 cores", run(1).points[2].eff, 100 * 46 * 32 / (25 * 64));

  // overlay a weak run: Model run (s) is not in all runs -> Walltime (s)
  await select(2);
  ({ tc, run } = series());
  check("time column falls back to Walltime (s)", tc, "Walltime (s)");
  check("weak detected from Subjobs", run(2).mode, "weak");
  check("throughput at 4 subjobs = 4*100/120", run(2).points[2].speed, 400 / 120);
  check("weak efficiency at 4 subjobs = 100*100/120", run(2).points[2].eff, 10000 / 120);
  check("strong and weak charts", Object.keys(plots).filter((k) => k.startsWith("c-weak")).length, 3);
  check("Cores/Subjobs not offered as time columns",
    vm.runInContext("timeColumns()", ctx).filter((c) => /^(Cores|Subjobs)$/.test(c)), []);

  // force the weak run to strong
  el("#tables").listeners.change({ target: { dataset: { mode: run(2).key }, value: "strong" } });
  ({ run } = series());
  check("scaling type can be overridden", run(2).mode, "strong");

  // older run format
  await select(1, false);
  await select(2, false);
  await select(3);
  ({ run } = series());
  check("older run: cores = nodes*tasks*cpus", run(3).points.map((p) => p.cores), [16, 32]);
  check("older run: partition from slurm_partition", run(3).part, "zen5_himem");
  check("older run: strong without a Subjobs column", run(3).mode, "strong");
  check("older run: efficiency = 100*400*16/(220*32)", run(3).points[1].eff, 100 * 400 * 16 / (220 * 32));

  // merge: run 4 adds 128 cores to run 1 (same benchmark and partition)
  await select(3, false);
  await select(1);
  await select(4);
  ({ s, run } = series());
  check("without merge: one series per run", s.length, 2);
  el("#merge").listeners.change({ target: { checked: true } });
  ({ s } = series());
  check("merged: one series", s.length, 1);
  check("merged: label names both runs", s[0].label, "runs 1+4 · cclm · zen5_dense");
  check("merged: points of both runs, by cores", s[0].points.map((p) => p.cores), [16, 32, 64, 128]);
  check("merged: wp ids are run:wp", s[0].points.map((p) => p.wp), ["1:0", "1:1", "1:2", "4:0"]);
  check("merged: reference = fewest cores (run 1)", s[0].ref.wp, "1:0");
  check("merged: efficiency at 128 cores = 100*90*16/(15*128)", s[0].points[3].eff, 100 * 90 * 16 / (15 * 128));
  el("#tables").listeners.change({ target: { dataset: { key: s[0].key, wp: "1:2" } } });
  ({ s } = series());
  check("merged: reference can be set by run:wp", s[0].ref.cores, 64);
  el("#merge").listeners.change({ target: { checked: false } });
  await select(1, false);
  await select(4, false);
  await select(3);

  // CSV export
  el("#csv").listeners.click();
  check("CSV: header + one line per row", csv.trim().split("\n").length, 3);

  process.exitCode = failures ? 1 : 0;
})();
