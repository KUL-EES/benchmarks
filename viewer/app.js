"use strict";
// JUBE scaling viewer. Data comes from serve.py: /api/runs and /api/run?id=N.
//
// A "series" is one benchmark on one partition within one run, or, with "merge
// selected runs", within all selected runs together (e.g. extra core counts that
// were run later); merged rows are numbered "run:wp". Each series has its own
// reference row and scaling mode:
//   strong (subjobs equal for all rows; x = cores)
//     speedup    = T_ref / T
//     efficiency = 100 * T_ref * cores_ref / (T * cores)
//   weak (subjobs vary; x = subjobs)
//     throughput = (k * T_ref) / (k_ref * T)
//     efficiency = 100 * T_ref / T
//   core-hours   = Walltime (s) * cores / 3600
// Cores and subjobs come from the result columns "Cores" and "Subjobs" (see
// result_columns in schedulers/slurm/scheduler.yaml). Older runs without them:
// cores = slurm_nodes * slurm_ntasks_per_node * slurm_cpus_per_task, subjobs = job_nsubjobs.

const COLORS = ["#2f6fdf", "#e0731f", "#2a9d5b", "#c93a5a", "#8a5cd6", "#1f9fb5", "#b0892a", "#6b7280"];

const state = {
  runs: [],               // from /api/runs
  selected: [],           // run ids, in the order they were selected
  data: {},               // run id -> {columns, rows} | {error} | {loading: true}
  refs: {},               // series key -> jube_wp_id of the reference row
  modes: {},              // series key -> "auto" | "strong" | "weak"
  timeCol: null,          // chosen time column (null = default)
  merge: false,           // one series per benchmark and partition over all selected runs
  allCols: false,
  filter: "",
};

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (s) => (s === undefined || s === null || String(s).trim() === "" ? null : (Number.isFinite(+s) ? +s : null));
const fmt = (v, d = 2) => (v === null || v === undefined ? "–" : (Number.isInteger(v) ? String(v) : v.toFixed(d)));
const stdCol = (col) => col.replace(/\(s\)\s*$/, "(std)");

async function api(path) {
  const r = await fetch(path);
  const j = await r.json().catch(() => ({ error: `${r.status} ${r.statusText}` }));
  if (!r.ok || j.error) throw new Error(j.error || `${r.status} ${r.statusText}`);
  return j;
}

// ---------------------------------------------------------------- runs list
async function loadRuns() {
  setStatus("loading runs …");
  try {
    state.runs = (await api("/api/runs")).sort((a, b) => b.id - a.id);
    setStatus("");
  } catch (e) {
    setStatus(e.message, true);
  }
  renderRuns();
}

function renderRuns() {
  const f = state.filter.toLowerCase();
  const html = state.runs
    .filter((r) => !f || `${r.id} ${r.tags.join(" ")} ${r.start} ${r.comment}`.toLowerCase().includes(f))
    .map((r) => {
      const status = r.wps === 0 ? "no workpackages"
        : `${r.done}/${r.wps} done` + (r.error ? `, <span class="err">${r.error} error</span>` : "");
      return `<label class="run">
        <input type="checkbox" data-id="${r.id}" ${state.selected.includes(r.id) ? "checked" : ""}>
        <span class="title">#${r.id} ${r.tags.filter((t) => t !== "sofia").map((t) => `<span class="tag">${esc(t)}</span>`).join("")}</span>
        <span class="meta">${esc(r.start.slice(0, 16))} · ${status}</span>
      </label>`;
    }).join("");
  $("#runs").innerHTML = html || `<p class="hint" style="padding:12px">No runs match.</p>`;
}

async function toggleRun(id, on) {
  if (on) {
    if (!state.selected.includes(id)) state.selected.push(id);
    await loadRun(id);
  } else {
    state.selected = state.selected.filter((x) => x !== id);
    render();
  }
}

async function loadRun(id) {
  state.data[id] = { loading: true };
  render();
  try {
    state.data[id] = await api(`/api/run?id=${id}`);
  } catch (e) {
    state.data[id] = { error: e.message };
  }
  render();
}

// ---------------------------------------------------------------- series
function buildSeries() {
  const groups = new Map();   // key -> series, in the order the runs were selected
  for (const id of state.selected) {
    const d = state.data[id];
    if (!d || !d.columns) continue;
    for (const values of d.rows) {
      const row = Object.fromEntries(d.columns.map((c, i) => [c, values[i]]));
      const part = row.partition || row.slurm_partition || "";  // older runs: slurm_partition
      const bench = row.benchmark || "";
      const key = `${state.merge ? "merged" : id}|${bench}|${part}`;
      if (!groups.has(key)) groups.set(key, { key, run: id, runs: [], bench, part, rows: [] });
      const s = groups.get(key);
      if (!s.runs.includes(id)) s.runs.push(id);
      row._run = id;
      row._wp = state.merge ? `${id}:${row.jube_wp_id}` : row.jube_wp_id;
      s.rows.push(row);
    }
  }
  const series = [...groups.values()];
  series.forEach((s, i) => {
    s.color = COLORS[i % COLORS.length];
    const runs = s.runs.length > 1 ? `runs ${s.runs.join("+")}` : `run ${s.run}`;
    s.label = [runs, s.bench, s.part].filter(Boolean).join(" · ");
    // columns of all runs of the series (for "all JUBE columns")
    s.columns = [...new Set(s.runs.flatMap((id) => state.data[id].columns))];
  });
  return series;
}

function timeColumns() {
  // numeric columns of the selected runs; time-like ones "(s)" first
  const cols = new Set();
  for (const id of state.selected) {
    const d = state.data[id];
    if (!d || !d.columns) continue;
    d.columns.forEach((c, i) => {
      if (/^(jube_|slurm_|job_nsubjobs$|Cores$|Subjobs$)/.test(c) || /\(std\)$/.test(c)) return;
      if (d.rows.some((r) => num(r[i]) !== null)) cols.add(c);
    });
  }
  return [...cols].sort((a, b) => (/\(s\)$/.test(b) - /\(s\)$/.test(a)) || a.localeCompare(b));
}

function chooseTimeCol(cols) {
  if (state.timeCol && cols.includes(state.timeCol)) return state.timeCol;
  const loaded = state.selected.map((id) => state.data[id]).filter((d) => d && d.columns);
  const inAll = (c) => loaded.length > 0 && loaded.every((d) => d.columns.includes(c));
  return ["Model run (s)", "Walltime (s)"].find(inAll) || cols[0] || null;
}

function derive(s, timeCol) {
  const cores = (r) => num(r.Cores)
    ?? (num(r.slurm_nodes) || 1) * (num(r.slurm_ntasks_per_node) || 1) * (num(r.slurm_cpus_per_task) || 1);
  const nsub = (r) => num(r.Subjobs) ?? num(r.job_nsubjobs) ?? 1;
  const auto = new Set(s.rows.map(nsub)).size > 1 ? "weak" : "strong";
  const choice = state.modes[s.key] || "auto";
  s.mode = choice === "auto" ? auto : choice;
  s.autoMode = auto;
  const sc = stdCol(timeCol);
  s.points = s.rows.map((r) => ({
    row: r, wp: r._wp, nodes: num(r.slurm_nodes), cores: cores(r), k: nsub(r),
    t: num(r[timeCol]), std: num(r[sc]), wall: num(r["Walltime (s)"]),
  }));
  s.points.forEach((p) => { p.x = s.mode === "weak" ? p.k : p.cores; });
  s.points.sort((a, b) => a.x - b.x || a.row._run - b.row._run || num(a.row.jube_wp_id) - num(b.row.jube_wp_id));
  const valid = s.points.filter((p) => p.t !== null && p.t > 0);
  let ref = valid.find((p) => p.wp === state.refs[s.key]);
  if (!ref) ref = valid[0];   // smallest x with a time
  s.ref = ref;
  for (const p of s.points) {
    const ok = ref && p.t !== null && p.t > 0;
    p.speed = !ok ? null : s.mode === "weak" ? (p.k * ref.t) / (ref.k * p.t) : ref.t / p.t;
    p.eff = !ok ? null : s.mode === "weak" ? (100 * ref.t) / p.t : (100 * ref.t * ref.cores) / (p.t * p.cores);
    p.coreh = p.wall !== null ? (p.wall * p.cores) / 3600 : null;
  }
}

// ---------------------------------------------------------------- render
function render() {
  const cols = timeColumns();
  const timeCol = chooseTimeCol(cols);
  $("#timecol").innerHTML = cols.map((c) => `<option ${c === timeCol ? "selected" : ""}>${esc(c)}</option>`).join("");
  const series = buildSeries();
  if (timeCol) series.forEach((s) => derive(s, timeCol));
  renderTables(series, timeCol);
  renderCharts(series, timeCol);
}

function renderTables(series, timeCol) {
  const parts = [];
  for (const id of state.selected) {
    const d = state.data[id];
    if (d && d.loading) parts.push(`<p class="hint">run ${id}: running jube result …</p>`);
    if (d && d.error) parts.push(`<p class="err">run ${id}: ${esc(d.error)}</p>`);
    if (d && d.columns && d.rows.length === 0) parts.push(`<p class="hint">run ${id}: no results yet</p>`);
  }
  for (const s of series) {
    const speedName = s.mode === "weak" ? "Throughput (×)" : "Speedup (×)";
    const extra = state.allCols ? s.columns : [];
    const head = ["ref", "wp", "nodes", "cores", "subjobs", esc(timeCol), "std"]
      .map((h) => `<th>${h}</th>`).join("")
      + `<th class="derived">${speedName}</th><th class="derived">Efficiency (%)</th><th>Core-h</th>`
      + extra.map((c) => `<th>${esc(c)}</th>`).join("");
    const body = s.points.map((p) => `<tr class="${p === s.ref ? "ref" : ""}">
        <td><input type="radio" name="ref-${esc(s.key)}" data-key="${esc(s.key)}" data-wp="${esc(p.wp)}" ${p === s.ref ? "checked" : ""} ${p.t === null ? "disabled" : ""}></td>
        <td>${esc(p.wp)}</td><td>${fmt(p.nodes)}</td><td>${p.cores}</td><td>${p.k}</td>
        <td>${fmt(p.t)}</td><td>${fmt(p.std)}</td>
        <td class="derived">${fmt(p.speed)}</td><td class="derived">${fmt(p.eff, 1)}</td><td>${fmt(p.coreh)}</td>
        ${extra.map((c) => `<td>${esc(p.row[c] ?? "")}</td>`).join("")}
      </tr>`).join("");
    const modeSel = ["auto", "strong", "weak"].map((m) =>
      `<option value="${m}" ${(state.modes[s.key] || "auto") === m ? "selected" : ""}>${m === "auto" ? `auto (${s.autoMode})` : m}</option>`).join("");
    const none = s.ref ? "" : `<p class="hint">No values in “${esc(timeCol)}” for this run: nothing to compare or plot.</p>`;
    parts.push(`<section class="series">
      <h2><span class="swatch" style="background:${s.color}"></span>${esc(s.label)}
        <select data-mode="${esc(s.key)}" title="Scaling type">${modeSel}</select></h2>${none}
      <div class="tablewrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>
    </section>`);
  }
  $("#tables").innerHTML = parts.join("") || `<p class="hint">Select one or more runs on the left.</p>`;
}

function renderCharts(series, timeCol) {
  const box = $("#charts");
  const sections = ["strong", "weak"].filter((m) => series.some((s) => s.mode === m && s.ref));
  box.innerHTML = sections.map((m) => `<h3>${m === "strong" ? "Strong scaling (x = cores)" : "Weak scaling (x = subjobs)"}</h3>
    <div class="charts"><div class="chart" id="c-${m}-t"></div><div class="chart" id="c-${m}-s"></div><div class="chart" id="c-${m}-e"></div></div>`).join("");
  const css = getComputedStyle(document.documentElement);
  const fg = css.getPropertyValue("--text").trim(), grid = css.getPropertyValue("--border").trim();
  const axis = (title, type) => ({ title: { text: title }, type, gridcolor: grid, zerolinecolor: grid, linecolor: grid });
  const layout = (title, xt, yt, ytype) => ({
    title: { text: title, font: { size: 14 } }, margin: { l: 60, r: 15, t: 40, b: 50 },
    paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)", font: { color: fg, size: 12 },
    xaxis: axis(xt, "log"), yaxis: axis(yt, ytype), showlegend: true,
    legend: { orientation: "h", y: -0.25 }, hovermode: "closest",
  });
  const config = { responsive: true, displaylogo: false };

  for (const m of sections) {
    const ss = series.filter((s) => s.mode === m && s.ref);
    const xName = m === "strong" ? "cores" : "subjobs";
    const tr = { t: [], s: [], e: [] };
    for (const s of ss) {
      const pts = s.points.filter((p) => p.t !== null);
      const xs = pts.map((p) => p.x);
      const hover = pts.map((p) => `wp ${p.wp}<br>${p.cores} cores, ${p.k} subjob(s)`);
      const line = (y, extra = {}) => ({ x: xs, y, text: hover, name: s.label, mode: "lines+markers",
        line: { color: s.color }, marker: { color: s.color, size: 7 }, legendgroup: s.key, ...extra });
      const ideal = (y) => ({ x: xs, y, name: `${s.label} ideal`, mode: "lines", hoverinfo: "skip",
        line: { color: s.color, dash: "dot", width: 1 }, legendgroup: s.key, showlegend: false });
      const err = pts.some((p) => p.std) ? { error_y: { type: "data", array: pts.map((p) => p.std || 0), color: s.color } } : {};
      tr.t.push(line(pts.map((p) => p.t), err));
      tr.s.push(line(pts.map((p) => p.speed)));
      tr.e.push(line(pts.map((p) => p.eff)));
      const r = s.ref;
      if (m === "strong") {
        tr.t.push(ideal(pts.map((p) => (r.t * r.cores) / p.cores)));
        tr.s.push(ideal(pts.map((p) => p.cores / r.cores)));
      } else {
        tr.t.push(ideal(pts.map(() => r.t)));
        tr.s.push(ideal(pts.map((p) => p.k / r.k)));
      }
      tr.e.push(ideal(pts.map(() => 100)));
    }
    Plotly.newPlot(`c-${m}-t`, tr.t, layout(timeCol, xName, timeCol, m === "strong" ? "log" : "linear"), config);
    Plotly.newPlot(`c-${m}-s`, tr.s, layout(m === "strong" ? "Speedup" : "Throughput", xName, "× reference", m === "strong" ? "log" : "linear"), config);
    Plotly.newPlot(`c-${m}-e`, tr.e, layout("Efficiency", xName, "%", "linear"), config);
  }
}

// ---------------------------------------------------------------- CSV
function downloadCsv() {
  const cols = timeColumns();
  const timeCol = chooseTimeCol(cols);
  const series = buildSeries();
  if (!timeCol || series.length === 0) return;
  series.forEach((s) => derive(s, timeCol));
  const q = (v) => (v === null || v === undefined ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v));
  const lines = [["series", "scaling", "reference_wp", "wp", "nodes", "cores", "subjobs", timeCol, "std",
    "speedup_or_throughput", "efficiency_pct", "core_hours"].map(q).join(",")];
  for (const s of series) {
    for (const p of s.points) {
      lines.push([s.label, s.mode, s.ref ? s.ref.wp : "", p.wp, p.nodes, p.cores, p.k, p.t, p.std, p.speed, p.eff, p.coreh].map(q).join(","));
    }
  }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([lines.join("\n") + "\n"], { type: "text/csv" }));
  a.download = `scaling_runs_${state.selected.join("_")}.csv`;
  a.click();
  URL.revokeObjectURL(a.href);
}

function setStatus(msg, error = false) {
  const el = $("#status");
  el.textContent = msg;
  el.className = error ? "err" : "hint";
}

// ---------------------------------------------------------------- events
$("#runs").addEventListener("change", (e) => {
  if (e.target.dataset.id) toggleRun(Number(e.target.dataset.id), e.target.checked);
});
$("#filter").addEventListener("input", (e) => { state.filter = e.target.value; renderRuns(); });
$("#timecol").addEventListener("change", (e) => { state.timeCol = e.target.value; render(); });
$("#allcols").addEventListener("change", (e) => { state.allCols = e.target.checked; render(); });
$("#merge").addEventListener("change", (e) => { state.merge = e.target.checked; render(); });
$("#csv").addEventListener("click", downloadCsv);
$("#refresh").addEventListener("click", async () => {
  await loadRuns();
  await Promise.all(state.selected.map(loadRun));
});
$("#tables").addEventListener("change", (e) => {
  const t = e.target;
  if (t.dataset.wp !== undefined && t.dataset.key) { state.refs[t.dataset.key] = t.dataset.wp; render(); }
  if (t.dataset.mode) { state.modes[t.dataset.mode] = t.value; render(); }
});

loadRuns();
