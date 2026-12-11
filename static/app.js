"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const state = { operations: [], inventory: [], customers: [], vehicles: [], downtime: [] };
const COLORS = ["#1f5eff", "#12805c", "#b54708", "#7a5af8", "#c11574", "#0e9384", "#4e5ba6", "#dc6803", "#2e90fa", "#6172f3"];
const ENGINE_NAMES = { schedule: "جدولة الإنتاج", inventory: "المخزون والمشتريات", routing: "التوزيع والمسارات" };
const fmt = (n, d = 0) => (n === null || n === undefined) ? "—" : Number(n).toLocaleString("ar-EG", { maximumFractionDigits: d });
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(Math.round(m % 60)).padStart(2, "0")}`;

function toast(msg) { const t = $("#toast"); t.textContent = msg; t.style.display = "block"; clearTimeout(t._h); t._h = setTimeout(() => (t.style.display = "none"), 3000); }

async function api(url, opts = {}) {
  const r = await fetch(url, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail ? (typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail)) : `خطأ ${r.status}`);
  return j;
}
const post = (url, body) => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

// ---------------------------------------------------------------- التنقل
function showTab(id) {
  $$("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === id));
  $$(".tab").forEach((s) => s.classList.toggle("active", s.id === id));
  if (id === "runs") loadRuns();
  if (id === "home") loadHome();
  window.scrollTo(0, 0);
}
$$("#tabs button").forEach((b) => (b.onclick = () => showTab(b.dataset.tab)));
$$("[data-go]").forEach((c) => (c.onclick = () => showTab(c.dataset.go)));

// ---------------------------------------------------------------- جداول عامة
function table(rows, cols, rowClass) {
  if (!rows.length) return "<p class='hint' style='padding:10px'>لا توجد بيانات</p>";
  cols = cols || Object.keys(rows[0]).map((k) => [k, k]);
  return `<table><thead><tr>${cols.map(([, h]) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows
    .map((r) => `<tr class="${rowClass ? rowClass(r) : ""}">${cols.map(([k, , f]) => `<td>${f ? f(r[k], r) : esc(typeof r[k] === "number" ? fmt(r[k], 2) : r[k])}</td>`).join("")}</tr>`)
    .join("")}</tbody></table>`;
}

function setData(kind, rows) {
  state[kind] = rows;
  $$(`.data-bar[data-kind="${kind}"] [data-count]`).forEach((c) => (c.textContent = `${rows.length} صف`));
  const pv = $(`[data-preview="${kind}"]`);
  if (pv) {
    const shown = rows.slice(0, 50).map((r) => {
      const o = { ...r };
      if (typeof o.demand_history === "string" && o.demand_history.length > 40) o.demand_history = o.demand_history.slice(0, 40) + "…";
      return o;
    });
    pv.innerHTML = table(shown);
  }
  if (kind === "operations") refreshMachines();
}

$$(".data-bar").forEach((bar) => {
  const kind = bar.dataset.kind;
  $("[data-sample]", bar).onclick = async () => {
    setData(kind, await api(`/api/sample/${kind}`));
    if (kind === "customers" && !$("#r-dla").value) loadDepot();
    toast("تم تحميل البيانات التجريبية");
  };
  $("[data-upload]", bar).onchange = async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    try { setData(kind, await api("/api/upload", { method: "POST", body: fd })); toast(`تم رفع ${f.name}`); }
    catch (err) { toast(err.message); }
    e.target.value = "";
  };
});

async function loadDepot() {
  const d = await api("/api/sample/depot");
  $("#r-dn").value = d.name; $("#r-dla").value = d.lat; $("#r-dlo").value = d.lon;
}

function kpi(label, value, base, lowerIsBetter = true, unit = "") {
  let d = "";
  if (base !== undefined && base !== null) {
    const diff = value - base;
    const better = lowerIsBetter ? diff < 0 : diff > 0;
    const pct = base ? Math.round((100 * Math.abs(diff)) / Math.abs(base)) : 0;
    d = diff === 0 ? `<div class="d">مثل الطريقة اليدوية (${fmt(base, 1)}${unit})</div>`
      : `<div class="d ${better ? "up" : "down"}">${better ? "▲ أفضل" : "▼ أسوأ"} بنسبة ${fmt(pct)}% — اليدوي: ${fmt(base, 1)}${unit}</div>`;
  }
  return `<div class="kpi"><div class="l">${label}</div><div class="v">${fmt(value, 1)}${unit}</div>${d}</div>`;
}

function explainBox(lines) {
  return `<div class="explain"><h3>لماذا هذا القرار؟</h3><ul>${lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul></div>`;
}

function actionsBar(res) {
  return `<div class="actions" data-run="${res.run_id}">
    <span>قرار رقم <b>#${res.run_id}</b> — حُسب في ${fmt(res.solve_seconds, 2)} ثانية</span>
    <span class="badge proposed" data-badge>مقترح</span>
    <button class="btn good" data-approve>اعتماد</button>
    <button class="btn bad" data-reject>رفض</button>
    <a class="btn sec" href="/api/runs/${res.run_id}/export">تصدير CSV للـERP</a>
  </div>`;
}
document.addEventListener("click", async (e) => {
  const bar = e.target.closest("[data-run]");
  if (!bar) return;
  const status = e.target.matches("[data-approve]") ? "approved" : e.target.matches("[data-reject]") ? "rejected" : null;
  if (!status) return;
  await post(`/api/runs/${bar.dataset.run}/status`, { status });
  const b = $("[data-badge]", bar);
  if (b) { b.className = `badge ${status}`; b.textContent = status === "approved" ? "معتمد" : "مرفوض"; }
  toast(status === "approved" ? "تم اعتماد القرار" : "تم رفض القرار");
  if ($("#runs").classList.contains("active")) loadRuns();
  if ($("#home").classList.contains("active")) loadHome();
});

async function runEngine(btn, out, fn) {
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = "جارٍ الحساب…";
  out.innerHTML = "<div class='loading'>المحرك يبحث عن أفضل حل…</div>";
  try { await fn(); } catch (err) { out.innerHTML = `<div class="err">${esc(err.message)}</div>`; }
  btn.disabled = false;
  btn.textContent = label;
}

// ---------------------------------------------------------------- الجدولة
function refreshMachines() {
  const ms = [...new Set(state.operations.map((o) => String(o.machine)))].sort();
  $("#d-m").innerHTML = ms.map((m) => `<option>${esc(m)}</option>`).join("");
}
function renderDowntime() {
  $("#d-list").innerHTML = state.downtime.map((d, i) => `<span class="chip">⛔ ${esc(d.machine)}: من ${d.start} إلى ${d.end} س <button data-i="${i}">✕</button></span>`).join("");
  $$("#d-list button").forEach((b) => (b.onclick = () => { state.downtime.splice(+b.dataset.i, 1); renderDowntime(); }));
}
$("#d-add").onclick = () => {
  const m = $("#d-m").value, s = +$("#d-s").value, e = +$("#d-e").value;
  if (!m || e <= s) return toast("حدد ماكينة وفترة صحيحة");
  state.downtime.push({ machine: m, start: s, end: e });
  renderDowntime();
};

$("#s-run").onclick = (e) => runEngine(e.target, $("#s-result"), async () => {
  if (!state.operations.length) throw new Error("حمّل بيانات أوامر التشغيل أولاً");
  const res = await post("/api/schedule", {
    operations: state.operations, downtime: state.downtime,
    weights: { tardiness: +$("#s-wt").value, makespan: +$("#s-wm").value }, time_limit: +$("#s-tl").value,
  });
  const k = res.kpis, b = res.baseline_kpis;
  $("#s-result").innerHTML = `
    ${actionsBar(res)}
    <div class="kpis">
      ${kpi("التسليم في الموعد", k.on_time_pct, b.on_time_pct, false, "%")}
      ${kpi("إجمالي ساعات التأخير", k.total_tardiness, b.total_tardiness)}
      ${kpi("زمن الإنجاز الكلي (ساعة)", k.makespan, b.makespan)}
      ${kpi("أوامر متأخرة", k.late_jobs, b.late_jobs)}
    </div>
    ${explainBox(res.explanation)}
    <h3 style="margin-top:20px">مخطط Gantt</h3>
    ${gantt(res)}
    <h3 style="margin-top:20px">حالة الأوامر</h3>
    <div class="preview">${table(res.jobs, [["job_id", "الأمر"], ["product", "المنتج"], ["priority", "الأولوية"], ["due", "موعد التسليم (س)"], ["end", "الانتهاء (س)"], ["tardiness", "التأخير (س)"]], (r) => (r.tardiness > 0 ? "late" : ""))}</div>
    <h3>استغلال الماكينات</h3>
    <div class="preview">${table(Object.entries(k.utilization).map(([m, u]) => ({ m, u, bu: b.utilization[m] })), [["m", "الماكينة"], ["u", "المحسّن %"], ["bu", "اليدوي %"]])}</div>`;
});

function gantt(res) {
  const H = Math.max(res.kpis.makespan, ...res.downtime.map((d) => d.end), 1);
  const jobs = [...new Set(res.tasks.map((t) => t.job_id))].sort();
  const color = (j) => COLORS[jobs.indexOf(j) % COLORS.length];
  const pct = (x) => (100 * x) / H;
  const step = H > 60 ? 10 : H > 24 ? 4 : 2;
  const axis = Array.from({ length: Math.floor(H / step) + 1 }, (_, i) => `<span style="left:${pct(i * step)}%">${i * step}س</span>`).join("");
  const rows = res.machines.map((m) => {
    const bars = res.tasks.filter((t) => t.machine === m).map((t) =>
      `<div class="g-bar" title="${esc(t.job_id)} — عملية ${t.op_seq}: ${t.start}→${t.end} س" style="left:${pct(t.start)}%;width:${pct(t.end - t.start)}%;background:${color(t.job_id)}">${esc(t.job_id)}</div>`).join("");
    const downs = res.downtime.filter((d) => d.machine === m).map((d) => `<div class="g-down" title="توقف" style="left:${pct(d.start)}%;width:${pct(d.end - d.start)}%"></div>`).join("");
    return `<div class="g-row"><div class="g-name">${esc(m)}</div><div class="g-track">${downs}${bars}</div></div>`;
  }).join("");
  return `<div class="gantt">${rows}<div class="g-axis">${axis}</div></div>`;
}

// ---------------------------------------------------------------- المخزون
$("#i-run").onclick = (e) => runEngine(e.target, $("#i-result"), async () => {
  if (!state.inventory.length) throw new Error("حمّل بيانات الأصناف أولاً");
  const budget = $("#i-b").value ? +$("#i-b").value : null;
  const res = await post("/api/inventory", { items: state.inventory, service_level: +$("#i-sl").value, review_days: +$("#i-rd").value, budget });
  const k = res.kpis;
  $("#i-result").innerHTML = `
    ${actionsBar(res)}
    <div class="kpis">
      ${kpi("أصناف يجب طلبها", k.items_to_order)}
      ${kpi("أصناف معرضة للنفاد", k.stockout_risk_items)}
      ${kpi("تكلفة أمر الشراء", k.total_order_cost)}
      ${kpi("الاحتياج الكامل بدون ميزانية", k.unconstrained_cost)}
    </div>
    ${explainBox(res.explanation)}
    <h3 style="margin-top:20px">خطة الشراء</h3>
    <div class="preview" style="max-height:500px">${table(res.items, [
      ["sku", "الكود"], ["name", "الصنف"], ["on_hand", "المتاح"], ["on_order", "تحت التوريد"], ["forecast_daily", "الطلب اليومي المتوقع"],
      ["days_of_cover", "أيام التغطية"], ["safety_stock", "مخزون الأمان"], ["reorder_point", "نقطة إعادة الطلب"],
      ["order_qty", "كمية الطلب", (v) => `<b>${fmt(v)}</b>`], ["order_cost", "التكلفة"], ["action", "الإجراء"],
      ["stockout_risk", "خطر نفاد", (v) => (v ? "⚠️" : "")]], (r) => (r.stockout_risk ? "late" : r.order_qty > 0 ? "order" : ""))}</div>`;
});

// ---------------------------------------------------------------- التوزيع
$("#r-run").onclick = (e) => runEngine(e.target, $("#r-result"), async () => {
  if (!state.customers.length) throw new Error("حمّل بيانات العملاء أولاً");
  if (!state.vehicles.length) throw new Error("حمّل بيانات المركبات أولاً");
  if (!$("#r-dla").value) await loadDepot();
  const [h, m] = $("#r-ss").value.split(":").map(Number);
  const res = await post("/api/routing", {
    depot: { name: $("#r-dn").value, lat: +$("#r-dla").value, lon: +$("#r-dlo").value },
    customers: state.customers, vehicles: state.vehicles, speed_kmh: +$("#r-sp").value,
    use_time_windows: $("#r-tw").checked, shift_start_min: h * 60 + m, time_limit: +$("#r-tl").value,
  });
  const k = res.kpis, b = res.baseline_kpis;
  $("#r-result").innerHTML = `
    ${actionsBar(res)}
    <div class="kpis">
      ${kpi("إجمالي المسافة (كم)", k.total_km, b.total_km)}
      ${kpi("المركبات المستخدمة", k.vehicles_used, b.trips)}
      ${kpi("تكلفة التشغيل", k.total_cost)}
      ${kpi("متوسط امتلاء المركبة", k.avg_load_pct, null, false, "%")}
      ${kpi("عملاء لم يُخدموا", k.customers_unserved, b.unserved)}
    </div>
    ${explainBox(res.explanation)}
    <div class="two" style="margin-top:16px">
      <div class="map">${routeMap(res)}</div>
      <div>${res.routes.map((r, i) => `
        <div class="panel" style="margin:0 0 10px;border-inline-start:5px solid ${COLORS[i % COLORS.length]}">
          <b>${esc(r.vehicle)}</b> — ${fmt(r.distance_km, 1)} كم · حمولة ${fmt(r.load)}/${fmt(r.capacity)} (${fmt(r.load_pct)}%) · عودة ${hhmm(r.return_min)}
          <ol style="margin:6px 0 0;font-size:13px">${r.stops.map((s) => `<li>${esc(s.name)} — ${fmt(s.demand)} وحدة — وصول ${hhmm(s.arrival_min)}</li>`).join("")}</ol>
        </div>`).join("")}
        ${res.unserved.length ? `<div class="err">لم يُخدم: ${res.unserved.map((u) => esc(u.name)).join("، ")}</div>` : ""}
      </div>
    </div>`;
});

function routeMap(res) {
  const pts = [res.depot, ...res.routes.flatMap((r) => r.stops)];
  const lats = pts.map((p) => p.lat), lons = pts.map((p) => p.lon);
  const [minLa, maxLa, minLo, maxLo] = [Math.min(...lats), Math.max(...lats), Math.min(...lons), Math.max(...lons)];
  const W = 640, H = 480, pad = 30;
  const sc = Math.min((W - 2 * pad) / (maxLo - minLo || 1), (H - 2 * pad) / (maxLa - minLa || 1));
  const X = (lo) => pad + (lo - minLo) * sc, Y = (la) => H - pad - (la - minLa) * sc;
  let svg = `<svg viewBox="0 0 ${W} ${H}" width="100%" style="direction:ltr;font-family:inherit">`;
  res.routes.forEach((r, i) => {
    const c = COLORS[i % COLORS.length];
    const path = [res.depot, ...r.stops, res.depot].map((p) => `${X(p.lon).toFixed(1)},${Y(p.lat).toFixed(1)}`).join(" ");
    svg += `<polyline points="${path}" fill="none" stroke="${c}" stroke-width="2.5" stroke-opacity=".85"/>`;
    r.stops.forEach((s, n) => {
      svg += `<circle cx="${X(s.lon)}" cy="${Y(s.lat)}" r="9" fill="${c}"><title>${esc(s.name)}</title></circle>
              <text x="${X(s.lon)}" y="${Y(s.lat) + 4}" text-anchor="middle" font-size="10" fill="#fff">${n + 1}</text>`;
    });
  });
  svg += `<rect x="${X(res.depot.lon) - 9}" y="${Y(res.depot.lat) - 9}" width="18" height="18" fill="#101828"><title>${esc(res.depot.name)}</title></rect>
          <text x="${X(res.depot.lon)}" y="${Y(res.depot.lat) - 14}" text-anchor="middle" font-size="12">${esc(res.depot.name)}</text></svg>`;
  const legend = res.routes.map((r, i) => `<span><i style="background:${COLORS[i % COLORS.length]}"></i>${esc(r.vehicle)}</span>`).join("");
  return `<div class="legend"><span><i style="background:#101828"></i>المستودع</span>${legend}</div>${svg}`;
}

// ---------------------------------------------------------------- السجل والرئيسية
function kpiSummary(engine, k) {
  if (!k) return "";
  if (engine === "schedule") return `في الموعد ${fmt(k.on_time_pct)}% · تأخير ${fmt(k.total_tardiness)} س · إنجاز ${fmt(k.makespan)} س`;
  if (engine === "inventory") return `${fmt(k.items_to_order)} أصناف للطلب · تكلفة ${fmt(k.total_order_cost)} · ${fmt(k.stockout_risk_items)} معرضة للنفاد`;
  return `${fmt(k.total_km, 1)} كم · ${fmt(k.vehicles_used)} مركبات · ${fmt(k.customers_served)} عميل`;
}
const STATUS = { proposed: "مقترح", approved: "معتمد", rejected: "مرفوض" };
function runsTable(runs) {
  if (!runs.length) return "<p class='hint'>لا توجد قرارات بعد. ابدأ بتشغيل أحد المحركات.</p>";
  return `<div class="preview" style="max-height:none">${table(runs, [
    ["id", "#"], ["engine", "المحرك", (v) => ENGINE_NAMES[v] || v],
    ["created", "التاريخ", (v) => new Date(v * 1000).toLocaleString("ar-EG")],
    ["kpis", "الملخص", (v, r) => kpiSummary(r.engine, v)],
    ["status", "الحالة", (v) => `<span class="badge ${v}">${STATUS[v] || v}</span>`],
    ["id", "", (v, r) => `<span data-run="${v}" class="actions" style="margin:0">${r.status === "proposed" ? `<button class="btn good" data-approve>اعتماد</button><button class="btn bad" data-reject>رفض</button>` : ""}<a class="link" href="/api/runs/${v}/export">تصدير</a></span>`],
  ])}</div>`;
}
async function loadRuns() { $("#runs-list").innerHTML = runsTable(await api("/api/runs")); }
async function loadHome() { $("#home-runs").innerHTML = runsTable(await api("/api/runs?limit=8")); }

loadHome();
