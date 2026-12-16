"use strict";
const $ = (id) => document.getElementById(id);
const OPEN = 5 * 60, CLOSE = 22 * 60, SLOT = 30, N = (CLOSE - OPEN) / SLOT;
const BAND = { "Lower risk": "--b-lower", "Caution": "--b-caution", "Extreme Caution": "--b-xcaution", "Danger": "--b-danger", "Extreme Danger": "--b-xdanger" };

function bandOf(f) {
  if (f >= 125) return "Extreme Danger";
  if (f >= 103) return "Danger";
  if (f >= 90) return "Extreme Caution";
  if (f >= 80) return "Caution";
  return "Lower risk";
}
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pct = (min) => ((min - OPEN) / (CLOSE - OPEN)) * 100;
const hm = (m) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;

async function init() {
  try {
    const st = await (await fetch("/api/status")).json();
    $("goal").value = st.default_goal;
    $("runClaude").disabled = !st.claude_available;
    if (!st.claude_available) $("runClaude").title = "Set ANTHROPIC_API_KEY on the server to enable";
    if (st.recorded_claude) {
      $("replay").hidden = false;
      $("replay").addEventListener("click", replay);
    }
  } catch (e) {
    $("status").textContent = "Server not reachable.";
  }
  $("legend").innerHTML = Object.entries(BAND).map(([k, v]) => `<span><i style="background:var(${v})"></i>${k}</span>`).join("")
    + `<span><i style="background:repeating-linear-gradient(135deg,var(--ban) 0 2px,transparent 2px 6px)"></i>Legal midday break (sun work)</span>`
    + `<span><i style="border:1px solid var(--ghost);border-top:0;height:6px"></i>As written (manager's plan)</span><span><i style="background:var(--accent)"></i>Shade plan</span>`;
  $("run").addEventListener("click", () => run("rules"));
  $("runClaude").addEventListener("click", () => run("claude"));
  const auto = new URLSearchParams(location.search).get("run");
  if (auto === "rules") run("rules");
}

async function replay() {
  $("status").textContent = "Loading the recorded Claude run...";
  try {
    const r = await fetch("/api/recorded");
    const rep = await r.json();
    if (!r.ok) throw new Error(rep.error || r.status);
    render(rep);
    $("status").textContent = `Recorded run (${rep.recorded}, ${rep.planner}): ${rep.trace.length} tool steps, plan ${rep.verification.ok ? "verified" : "has open items"}. Replayed from the log, not live.`;
  } catch (e) {
    $("status").textContent = "Could not load the recorded run: " + e.message;
  }
}

async function run(planner) {
  const goal = $("goal").value;
  $("run").disabled = $("runClaude").disabled = true;
  $("status").textContent = planner === "claude" ? "Claude is planning through the tools..." : "Planning...";
  try {
    const r = await fetch("/api/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ planner, goal }) });
    const rep = await r.json();
    if (!r.ok) throw new Error(rep.error || r.status);
    render(rep);
    $("status").textContent = `Done: ${rep.trace.length} steps, plan ${rep.verification.ok ? "verified" : "has open items"} (${rep.planner}).`;
  } catch (e) {
    $("status").textContent = "Run failed: " + e.message;
  } finally {
    $("run").disabled = false;
    fetch("/api/status").then((x) => x.json()).then((st) => { $("runClaude").disabled = !st.claude_available; }).catch(() => {});
  }
}

function render(rep) {
  $("site").textContent = rep.site;
  $("dayLabel").textContent = rep.day;
  const b = rep.before, a = rep.after;
  const kpi = (k, before, after) => `<div class="kpi"><div class="k">${k}</div><div class="v"><s>${before}</s> &rarr; ${after}</div></div>`;
  $("kpis").innerHTML =
    kpi("Worker-hours in the legal midday break", b.worker_hours_in_midday_break, a.worker_hours_in_midday_break) +
    kpi("Worker-hours above company heat limit", b.worker_hours_over_company_limit, a.worker_hours_over_company_limit) +
    `<div class="kpi"><div class="k">Of those, waiting for HSE decision</div><div class="v">${a.worker_hours_over_limit_pending_hse}</div></div>` +
    `<div class="kpi"><div class="k">Outbound privacy checks / identities sent</div><div class="v">${rep.privacy.outbound_checks} / ${rep.privacy.identities_sent}</div></div>`;
  renderTimeline(rep);
  renderHse(rep);
  $("notices").innerHTML = rep.notices.map((n) => `<pre>${esc(n.text)}</pre>`).join("");
  $("trace").innerHTML = rep.trace.map(traceItem).join("");
}

function renderTimeline(rep) {
  const days = [...new Set(rep.slots.map((s) => s.day))];
  const banStart = rep.legal.midday_break_in_force ? 12 * 60 + 30 : null;
  const banEnd = 15 * 60;
  const asWritten = Object.fromEntries(rep.baseline_tasks.map((t) => [t.task, t.as_written]));
  let html = "";
  days.forEach((day, di) => {
    const daySlots = rep.slots.filter((s) => s.day === day && s.minute >= OPEN && s.minute < CLOSE);
    const cols = `repeat(${N}, 1fr)`;
    const heat = daySlots.map((s) => {
      const f = s.hi_shade_f + s.sun_add_f;
      return `<span title="${hm(s.minute)} heat index in sun ${Math.round(f)}F (${bandOf(f)})" style="background:var(${BAND[bandOf(f)]})"></span>`;
    }).join("");
    const banEl = banStart !== null ? `<div class="ban" style="left:${pct(banStart)}%;width:${pct(banEnd) - pct(banStart)}%"></div>` : "";
    const axis = Array.from({ length: N / 2 }, (_, i) => `<span>${hm(OPEN + i * 60)}</span>`).join("");
    const rows = rep.plan.map((p) => {
      const segs = p.segments.filter(([s]) => rep.slots[s].day === day);
      const ghost = di === 0 ? ghostBar(asWritten[p.task]) : "";
      if (!segs.length && !ghost) return "";
      const bars = segs.map(([s, n]) => {
        const m0 = rep.slots[s].minute, m1 = m0 + n * SLOT;
        const cls = p.status === "pending_hse" ? "bar-plan pending" : "bar-plan";
        return `<div class="${cls}" style="left:${pct(m0)}%;width:${pct(m1) - pct(m0)}%" title="${esc(p.status)}">${hm(m0)}-${hm(m1)}</div>`;
      }).join("");
      const moved = di === 0 && p.status === "moved_to_next_day" ? ` <span class="muted">(moved to next day)</span>` : "";
      return `<div class="tl-row"><div class="tl-label" title="${esc(p.title)}"><b>${p.task}</b>${esc(p.title)}${moved}</div><div class="tl-track">${banEl}${ghost}${bars}</div></div>`;
    }).join("");
    html += `<div class="tl-day"><h3>${day}${di === 0 ? " (planning day)" : " (next day)"}</h3>
      <div class="tl-row"><div class="tl-label muted">Heat in direct sun</div><div class="tl-track"><div class="heat" style="grid-template-columns:${cols}">${heat}</div>${banEl}</div></div>
      ${rows}
      <div class="tl-row"><div></div><div class="axis" style="grid-template-columns:repeat(${N / 2},1fr)">${axis}</div></div></div>`;
  });
  $("timeline").innerHTML = html;
}

function ghostBar(label) {
  if (!label) return "";
  const m = label.match(/(\d\d):(\d\d)-(\d\d):(\d\d)$/);
  if (!m) return "";
  const m0 = +m[1] * 60 + +m[2], m1 = +m[3] * 60 + +m[4];
  return `<div class="bar-ghost" title="As written: ${hm(m0)}-${hm(m1)}" style="left:${pct(m0)}%;width:${pct(m1) - pct(m0)}%"></div>`;
}

function renderHse(rep) {
  $("hse").innerHTML = rep.hse_requests.map((h) => {
    const p = h.proposal;
    return `<div class="hse"><h3>Needs HSE decision: ${esc(h.task)} ${esc(h.title)} (crew ${esc(h.crew)})</h3>
      <div class="small">${esc(h.reason)}</div>
      ${p ? `<div class="small">Least-hot option: <b>${esc(p.segment)}</b>, peak ${p.peak_effective_hi_f}F (${p.peak_effective_hi_c}C, ${esc(p.band_at_peak)}), ${p.exceeds_limit_by_f}F over the ${p.limit_f}F limit.</div>` : ""}
      ${h.exemption_claimed ? `<div class="small muted">Exemption claimed: ${esc(h.exemption_claimed)}</div>` : ""}
      <ul>${h.controls_if_approved.map((c) => `<li>${esc(c)}</li>`).join("")}</ul></div>`;
  }).join("");
}

function traceItem(s) {
  const r = s.result || {};
  let summary = "";
  if (s.tool === "schedule_task") summary = r.ok ? `committed ${esc((r.when || []).join(", "))}` : `<span class="rej">rejected: ${esc((r.rejected_by_rules || []).map((x) => x.rule).join(", ") || r.error)}</span>`;
  else if (s.tool === "find_slots") summary = `${r.found} option(s)${r.options && r.options[0] ? `, best ${esc(r.options[0].segment)}` : ""}`;
  else if (s.tool.startsWith("verify_plan")) summary = r.ok ? "all rules hold" : `<span class="rej">${(r.violations || []).length} violation(s), ${(r.unplanned || []).length} unplanned</span>`;
  else if (s.tool === "request_hse_signoff") summary = "sent to HSE lead, crew held";
  const args = Object.keys(s.args || {}).length ? esc(JSON.stringify(s.args)) : "";
  return `<li><span class="ph ${s.phase}">${s.phase}</span> <code>${esc(s.tool)}</code> <span class="muted small">${args}</span>
    ${summary ? `<div>${summary}</div>` : ""}${s.note ? `<div class="note">${esc(s.note)}</div>` : ""}
    <details><summary>result</summary><pre>${esc(JSON.stringify(r, null, 1)).slice(0, 4000)}</pre></details></li>`;
}

init();
