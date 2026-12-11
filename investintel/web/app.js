// India Investment Intelligence dashboard. Plain ES module, no build step, no
// external resources. Every value from the API is inserted as text, never as
// HTML, because names and headlines are third-party data.

const view = document.getElementById("view");
let token = sessionStorage.getItem("iii-token") || "";

// ---------------------------------------------------------------- helpers

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

const fmt = (x, d = 2) => (x === null || x === undefined || Number.isNaN(x)) ? "n/a"
  : Number(x).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d });
const inr = (x) => (x === null || x === undefined) ? "n/a" : "Rs " + fmt(x);
const pct = (x, d = 2) => (x === null || x === undefined) ? "n/a" : fmt(x * 100, d) + "%";
const pill = (t) => h("span", { class: `pill ${t}` }, t ?? "n/a");
const signed = (x, suffix = "") => h("span", { class: x > 0 ? "pos" : x < 0 ? "neg" : "" },
  x === null || x === undefined ? "n/a" : (x > 0 ? "+" : "") + fmt(x) + suffix);

function table(cols, rows) {
  const head = h("tr", {}, cols.map(c => h("th", { class: c.num ? "num" : null }, c.t)));
  const body = rows.map(r => h("tr", {}, cols.map(c => {
    const v = c.f ? c.f(r) : r[c.k];
    return h("td", { class: c.num ? "num" : null }, v instanceof Node ? v : (v ?? ""));
  })));
  return rows.length ? h("table", {}, h("thead", {}, head), h("tbody", {}, body)) : h("p", { class: "note" }, "None.");
}

const card = (k, v, sub) => h("div", { class: "card" }, h("div", { class: "k" }, k), h("div", { class: "v" }, v),
  sub ? h("div", { class: "note" }, sub) : null);
const panel = (title, ...kids) => h("section", { class: "panel" }, title ? h("h2", {}, title) : null, ...kids);
const msg = (t, err) => h("div", { class: err ? "msg err" : "msg" }, t);

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers["X-III-Token"] = token;
  const r = await fetch(path, { ...opts, headers });
  if (r.status === 401) { document.getElementById("token-bar").classList.remove("hidden"); throw new Error("access token required"); }
  const ct = r.headers.get("content-type") || "";
  const body = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error(body.detail || body || r.statusText);
  return body;
}
const post = (p, b) => api(p, { method: "POST", body: JSON.stringify(b || {}) });

async function waitJob(id, onLog) {
  for (;;) {
    const j = await api(`/api/jobs/${id}`);
    if (onLog) onLog(j.log?.slice(-1)[0] || j.status);
    if (j.status !== "running") return j;
    await new Promise(res => setTimeout(res, 2000));
  }
}

function jobButton(label, start, done) {
  const status = h("span", { class: "note" });
  const btn = h("button", {
    type: "button", onclick: async () => {
      btn.disabled = true; status.textContent = "starting";
      try {
        const { job } = await start();
        const j = await waitJob(job, (m) => { status.textContent = m; });
        status.textContent = j.status === "done" ? "finished" : `failed: ${j.error}`;
        if (j.status === "done" && done) done(j.result);
      } catch (e) { status.textContent = e.message; }
      btn.disabled = false;
    }
  }, label);
  return h("span", {}, btn, " ", status);
}

function lineChart(series, keys) {
  const W = 900, H = 280, P = 36;
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("class", "chart");
  svg.setAttribute("role", "img");
  const vals = series.flatMap(p => keys.map(k => p[k.k]).filter(v => v !== null && v !== undefined));
  if (!vals.length) return h("p", { class: "note" }, "No price history stored.");
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const x = i => P + (i / Math.max(series.length - 1, 1)) * (W - 2 * P);
  const y = v => H - P - ((v - lo) / ((hi - lo) || 1)) * (H - 2 * P);
  const g = document.createElementNS(ns, "g"); g.setAttribute("class", "grid");
  for (let t = 0; t <= 4; t++) {
    const v = lo + (hi - lo) * t / 4, yy = y(v);
    const ln = document.createElementNS(ns, "line");
    Object.entries({ x1: P, x2: W - P, y1: yy, y2: yy }).forEach(([a, b]) => ln.setAttribute(a, b));
    g.append(ln);
    const tx = document.createElementNS(ns, "text"); tx.setAttribute("x", 2); tx.setAttribute("y", yy + 4);
    tx.textContent = fmt(v, 0); g.append(tx);
  }
  svg.append(g);
  for (const k of keys) {
    let d = "", pen = false;
    series.forEach((p, i) => {
      const v = p[k.k];
      if (v === null || v === undefined) { pen = false; return; }
      d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`; pen = true;
    });
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", d); path.setAttribute("fill", "none"); path.setAttribute("stroke", k.color);
    path.setAttribute("stroke-width", k.w || 1.4);
    svg.append(path);
  }
  const first = document.createElementNS(ns, "text"); first.setAttribute("x", P); first.setAttribute("y", H - 8);
  first.textContent = series[0].d; svg.append(first);
  const last = document.createElementNS(ns, "text"); last.setAttribute("x", W - P - 70); last.setAttribute("y", H - 8);
  last.textContent = series[series.length - 1].d; svg.append(last);
  const legend = h("div", { class: "note" }, keys.map(k => h("span", {}, `${k.label}  `)));
  return h("div", {}, svg, legend);
}

// ------------------------------------------------------------------ views

const views = {};

views.market = async () => {
  const f = await api("/api/market");
  const d = f.detail || {};
  const reg = d.regime || {};
  const out = [h("h1", {}, "Market")];
  if (f.status !== "executed") return [...out, msg(f.conclusion, true)];
  out.push(h("div", { class: "grid" },
    card("Trend", reg.trend?.label, `confidence ${fmt((reg.trend?.confidence || 0) * 100, 0)}% of ${reg.trend?.signals_counted} signals`),
    card("Volatility", reg.volatility?.label?.replace("_", " "), reg.volatility?.evidence),
    card("Risk appetite", reg.risk_appetite?.label, `confidence ${fmt((reg.risk_appetite?.confidence || 0) * 100, 0)}%`),
    card("Market risk", d.market_risk),
    d.breadth?.status === "ok" ? card("Breadth", `${d.breadth.pct_above_200dma}% above 200-day`,
      `${d.breadth.advances} up / ${d.breadth.declines} down; ${d.breadth.coverage}`) : card("Breadth", "unavailable")));
  const idx = Object.entries(d.indices || {}).map(([s, r]) => ({ s, ...r }));
  out.push(panel("Indices and macro series", table([
    { t: "Series", k: "name" }, { t: "Last", f: r => fmt(r.last), num: 1 }, { t: "Date", k: "date" },
    { t: "1 day", f: r => signed(r.change_1d_pct, "%"), num: 1 }, { t: "1 month", f: r => signed(r.change_1m_pct, "%"), num: 1 },
    { t: "3 months", f: r => signed(r.change_3m_pct, "%"), num: 1 }, { t: "1 year", f: r => signed(r.change_1y_pct, "%"), num: 1 },
    { t: "vs 200-day", f: r => r.above_sma200 === undefined ? "" : (r.above_sma200 ? "above" : "below") }], idx)));
  const sec = d.sectors || [];
  const maxAbs = Math.max(1, ...sec.map(s => Math.abs(s.relative_3m_pp || 0)));
  out.push(panel("Sectors, 3-month return relative to NIFTY 50", table([
    { t: "Index", k: "index" }, { t: "pp", f: r => signed(r.relative_3m_pp), num: 1 },
    { t: "", f: r => h("div", { class: "bar" + ((r.relative_3m_pp || 0) < 0 ? " neg" : ""), style: null },
      ) }], sec)));
  // widths set after render (no inline style attribute, to respect the CSP)
  out.push(panel("Evidence", h("ul", { class: "plain" }, f.evidence.map(e => h("li", {}, e.claim)))));
  out.push(panel("Limitations", h("ul", { class: "plain" }, f.limitations.map(l => h("li", { class: "note" }, l)))));
  setTimeout(() => {
    const bars = view.querySelectorAll(".bar");
    bars.forEach((b, i) => { b.style.width = `${Math.round(Math.abs(sec[i]?.relative_3m_pp || 0) / maxAbs * 100)}%`; });
  });
  return out;
};

views.plan = async () => {
  const rep = await api("/api/research/latest");
  const out = [h("h1", {}, "Daily plan"),
    panel(null, h("form", { class: "inline" },
      h("label", {}, "Portfolio", h("input", { id: "pf", value: "main", size: 10 })),
      h("label", {}, "Shortlist", h("input", { id: "sl", value: "6", size: 3 })),
      jobButton("Run full research", () => post("/api/research", {
        portfolio: document.getElementById("pf").value, shortlist: Number(document.getElementById("sl").value) }),
        () => route()),
      h("a", { href: "/api/report/latest?fmt=html", target: "_blank" }, "Open printable report")),
      h("p", { class: "note" }, "A run refreshes data, screens the universe (today's scan is reused), researches holdings and the top names, and writes an audit trail. It can take several minutes."))];
  if (rep.status === "none") return [...out, msg(rep.reason)];
  out.push(h("p", { class: "note" }, `Data as of ${rep.data_as_of}; generated ${rep.generated_at}; run ${rep.run_id}.`));
  out.push(panel("What to do", h("ol", { class: "steps" }, rep.what_to_do.map(s => h("li", {}, s)))));
  const mv = rep.market_verdict || {};
  out.push(h("div", { class: "grid" }, card("Market", mv.regime || "unavailable"), card("Market risk", mv.market_risk || "unknown"),
    card("Cash available", inr(rep.capital_allocation?.available_cash)),
    card("Proposed investment", inr(rep.capital_allocation?.proposed_investment), `charges ${inr(rep.capital_allocation?.estimated_charges)}`)));
  out.push(panel("Proposed purchases", table([
    { t: "Stock", k: "symbol" }, { t: "Action", f: r => pill(r.action) }, { t: "Price (date)", f: r => `${fmt(r.price)} (${r.price_date})` },
    { t: "Entry range", f: r => r.entry_zone ? `${fmt(r.entry_zone[0])} to ${fmt(r.entry_zone[1])}` : "" },
    { t: "Max price", f: r => fmt(r.max_price), num: 1 }, { t: "Qty", k: "quantity", num: 1 },
    { t: "Amount", f: r => inr(r.value), num: 1 }, { t: "Charges", f: r => inr(r.charges), num: 1 },
    { t: "Invalidation", f: r => fmt(r.invalidation), num: 1 }, { t: "Review by", k: "review_date" }], rep.proposed_purchases)));
  out.push(panel("Proposed sales", table([
    { t: "Stock", k: "symbol" }, { t: "Action", f: r => pill(r.action) }, { t: "Qty", k: "quantity", num: 1 },
    { t: "Proceeds", f: r => inr(r.estimated_proceeds), num: 1 }, { t: "Charges", f: r => inr(r.charges), num: 1 },
    { t: "Est. tax", f: r => inr(r.estimated_tax?.estimated_tax), num: 1 }, { t: "Reason", k: "reason" }], rep.proposed_sales),
    h("p", { class: "note" }, "Sale proceeds settle T+1 and are never counted as cash available for purchases.")));
  out.push(panel("Existing holdings", table([
    { t: "Stock", k: "symbol" }, { t: "Qty", k: "quantity", num: 1 }, { t: "Avg cost", f: r => fmt(r.avg_cost), num: 1 },
    { t: "Price", f: r => fmt(r.price), num: 1 }, { t: "P/L", f: r => signed(r.pnl), num: 1 },
    { t: "Weight", f: r => fmt(r.weight_pct) + "%", num: 1 }, { t: "Recommendation", f: r => pill(r.recommendation) },
    { t: "Reason", k: "reason" }], rep.existing_portfolio?.rows || [])));
  out.push(panel("Best new opportunities", table([
    { t: "#", k: "rank", num: 1 }, { t: "Stock", k: "symbol" }, { t: "Sector", k: "industry" },
    { t: "Price", f: r => fmt(r.price), num: 1 }, { t: "P/E", f: r => fmt(r.pe, 1), num: 1 },
    { t: "Quality", f: r => fmt(r.quality, 0), num: 1 }, { t: "Trend", k: "stance" },
    { t: "Today", f: r => pill(r.recommendation) }], rep.best_new_opportunities || [])));
  out.push(panel("Every decision and its gates", table([
    { t: "Stock", k: "symbol" }, { t: "Action", f: r => pill(r.action) },
    { t: "Reasons", f: r => (r.downgraded_from ? `downgraded from ${r.downgraded_from}: ` : "") + r.reasons.join("; ") },
    { t: "Gates not met", f: r => Object.entries(r.gates).filter(([, g]) => g.passed === false).map(([k]) => k).join(", ") },
    { t: "Agents positive / negative", f: r => `${r.agreement.positive.length} / ${r.agreement.negative.length}` },
    { t: "Review", k: "review_date" }], rep.decisions)));
  const lim = rep.limitations || {};
  out.push(panel("Model and data limitations", h("ul", { class: "plain" },
    h("li", {}, `Screening coverage: ${lim.screening_coverage}`),
    h("li", {}, `Forecasts used: ${lim.forecasts_used ? "yes" : "no"} (${lim.models})`),
    h("li", {}, `Language-model narrative: ${lim.llm_used ? "used" : "not used"}`),
    (lim.notes || []).map(n => h("li", { class: "note" }, n))), h("p", { class: "note" }, lim.disclaimer)));
  if (rep.narrative?.status === "ok") out.push(panel("Narrative", h("p", { class: "note" }, rep.narrative.label), h("p", {}, rep.narrative.text)));
  return out;
};

views.discover = async () => {
  const run = await api("/api/scan/latest");
  const out = [h("h1", {}, "Discover"), panel(null, h("form", { class: "inline" },
    h("label", {}, "Universe", h("select", { id: "uni" }, ["nifty50", "nifty100", "nifty200", "nifty500", "niftymidcap150",
      "niftysmallcap250", "niftytotalmarket", "nse_all", "watchlist"].map(u => h("option", { value: u, selected: u === "nifty500" }, u)))),
    h("label", {}, "Strategy", h("select", { id: "str" }, ["qarp", "quality", "value", "growth", "garp", "momentum", "dividend",
      "turnaround", "earnings_acceleration", "low_volatility", "sector_rotation", "long_term_accumulation"].map(s => h("option", { value: s }, s)))),
    h("label", {}, "Limit (optional)", h("input", { id: "lim", size: 5 })),
    jobButton("Run scan", () => post("/api/scan", { universe: document.getElementById("uni").value,
      strategy: document.getElementById("str").value, limit: Number(document.getElementById("lim").value) || null }), () => route())),
    h("p", { class: "note" }, "A cold NIFTY 500 scan took about 8 minutes when measured; later scans reuse stored data."))];
  if (run.status === "none") return [...out, msg(run.reason)];
  out.push(msg(`${run.coverage?.statement}. Strategy ${run.strategy?.name}: ${run.strategy?.description}. Data as of ${run.data_as_of}.`));
  out.push(panel("Ranked opportunities", table([
    { t: "#", k: "rank", num: 1 }, { t: "Stock", f: r => h("a", { href: `#stock/${r.yahoo}` }, r.symbol) }, { t: "Sector", k: "industry" },
    { t: "Price", f: r => fmt(r.price), num: 1 }, { t: "Mcap cr", f: r => fmt(r.mcap_cr, 0), num: 1 },
    { t: "Score", f: r => fmt(r.composite, 1), num: 1 }, { t: "Quality", f: r => fmt(r.factors?.quality, 0), num: 1 },
    { t: "Value", f: r => fmt(r.factors?.value, 0), num: 1 }, { t: "Growth", f: r => fmt(r.factors?.growth, 0), num: 1 },
    { t: "Momentum", f: r => fmt(r.factors?.momentum, 0), num: 1 }, { t: "P/E", f: r => fmt(r.multiples?.pe, 1), num: 1 },
    { t: "Trend", k: "stance" }, { t: "Concerns", f: r => (r.concerns || []).slice(0, 2).join("; ") }], (run.top || []).slice(0, 60))));
  out.push(panel("Exclusions by stage", h("pre", {}, JSON.stringify(run.exclusions_by_stage, null, 1))));
  out.push(panel("Sector strength (median 6-month excess return)", table([{ t: "Industry", k: "industry" },
    { t: "Members", k: "members", num: 1 }, { t: "pp", f: r => signed(r.median_excess_6m_pp), num: 1 }], run.sector_strength || [])));
  if (run.failed?.length) out.push(panel(`Could not be analysed (${run.failed.length})`, table([{ t: "Stock", k: "symbol" },
    { t: "Stage", k: "stage" }, { t: "Reason", k: "reason" }], run.failed)));
  return out;
};

views.stock = async (arg) => {
  const box = h("input", { id: "sym", value: arg || "", placeholder: "e.g. TCS or TCS.NS", size: 16 });
  const out = [h("h1", {}, "Stock research"), panel(null, h("form", { class: "inline", onsubmit: (e) => {
    e.preventDefault(); location.hash = `#stock/${box.value.trim().toUpperCase()}`; } },
    h("label", {}, "Symbol", box), h("button", { type: "submit" }, "Look up")))];
  if (!arg) return out;
  const s = await api(`/api/stock/${encodeURIComponent(arg)}`);
  const inst = s.instrument || {};
  out.push(h("h2", {}, `${inst.name || s.symbol} (${s.symbol}), ${inst.industry || ""}`));
  out.push(panel("Price, 50-day and 200-day averages (adjusted)", lineChart(s.series, [
    { k: "c", color: "#1f5fbf", label: "close", w: 1.6 }, { k: "s50", color: "#9a6700", label: "50-day" },
    { k: "s200", color: "#b3261e", label: "200-day" }])));
  const t = s.technicals || {};
  if (t.status === "ok") {
    out.push(h("div", { class: "grid" }, card("Stance", t.stance), card("Technical score", fmt(t.score?.value, 0), t.score?.method),
      card("RSI 14", fmt(t.momentum?.rsi14, 1)), card("Volatility regime", t.volatility?.regime),
      card("Entry zone", t.levels ? `${fmt(t.levels.entry_zone[0])} to ${fmt(t.levels.entry_zone[1])}` : "n/a",
        t.levels ? `max ${fmt(t.levels.max_entry_price)}, invalid below ${fmt(t.levels.invalidation_price)}` : ""),
      card("vs NIFTY 6 months", t.relative?.nifty?.excess_6m_pp === undefined ? "n/a" : fmt(t.relative.nifty.excess_6m_pp) + " pp")));
  } else out.push(msg(`Technical analysis: ${t.reason || t.status}`, true));
  const f = s.fundamentals || {};
  if (f.status === "ok") {
    const sc = f.scores, v = f.valuation || {}, fv = v.fair_value_range;
    out.push(h("div", { class: "grid" }, card("Family", f.classification.family, f.classification.method),
      card("Quality", fmt(sc.quality.score, 0), `${sc.quality.criteria_available}/${sc.quality.criteria_total} criteria`),
      card("Growth", fmt(sc.growth.score, 0), `${sc.growth.criteria_available}/${sc.growth.criteria_total} criteria`),
      card("Valuation", fmt(sc.valuation?.score, 0)), card("Data quality", f.data_quality.grade, f.data_quality.freshness),
      fv ? card("Model value range", `${fmt(fv.low, 0)} / ${fmt(fv.base, 0)} / ${fmt(fv.high, 0)}`, `${fv.method}; ${fv.note}`) : null));
    out.push(panel("Metrics", table([{ t: "Metric", k: "n" }, { t: "Value", f: r => `${fmt(r.value)} ${r.unit}`, num: 1 },
      { t: "Period", k: "period" }, { t: "Method", k: "method" }],
      Object.entries(f.metrics.values).map(([n, m]) => ({ n, ...m })))));
    out.push(panel("Valuation multiples", table([{ t: "Multiple", k: "n" }, { t: "Value", f: r => fmt(r.value), num: 1 },
      { t: "Status", k: "status" }, { t: "Method or reason", f: r => r.method || r.reason }],
      Object.entries(v.multiples || {}).map(([n, m]) => ({ n, ...m })))));
    if (f.red_flags.length) out.push(panel("Red flags", h("ul", { class: "plain" }, f.red_flags.map(x => h("li", { class: x.severity === "high" ? "neg" : "warn" }, `${x.code}: ${x.detail}`)))));
    out.push(panel("Not available", h("ul", { class: "plain" }, Object.entries(f.metrics.absent).map(([n, a]) => h("li", { class: "note" }, `${n}: ${a.status}, ${a.reason}`)))));
  } else out.push(msg(`Fundamentals: ${f.reason || f.status}`, f.status !== "not_applicable"));
  const n = s.news || {};
  out.push(panel("Recent news", n.status === "ok" ? table([{ t: "Date", f: r => (r.published_at || "").slice(0, 10) },
    { t: "Headline", f: r => h("a", { href: r.link, target: "_blank", rel: "noopener noreferrer" }, r.title) },
    { t: "Source", k: "source" }, { t: "Sentiment", f: r => fmt(r.sentiment), num: 1 }, { t: "Events", f: r => (r.events || []).join(", ") }],
    n.headlines) : h("p", { class: "note" }, "No stored news for this company in the last three weeks."),
    h("p", { class: "note" }, n.method || "")));
  out.push(panel("Recommendation history", table([{ t: "Date", f: r => r.created_at.slice(0, 10) }, { t: "Action", f: r => pill(r.action) },
    { t: "Price then", f: r => fmt(r.price_at), num: 1 }, { t: "Entry", f: r => r.entry_low ? `${fmt(r.entry_low)} to ${fmt(r.entry_high)}` : "" },
    { t: "Review by", k: "review_date" }], s.recommendations)));
  out.push(panel("Full agent research", jobButton("Run every agent on this stock", () => post("/api/analyze", { symbol: s.symbol }),
    () => { location.hash = "#plan"; })));
  return out;
};

views.portfolio = async () => {
  const p = await api("/api/portfolio");
  const v = p.valuation, perf = p.performance || {};
  const out = [h("h1", {}, "Portfolio"), h("div", { class: "grid" },
    card("Market value", inr(v.market_value)), card("Cash", inr(v.cash.available), v.cash.confirmed ? `pending ${inr(v.cash.pending_settlement)}` : "not confirmed"),
    card("Unrealised P/L", inr(v.unrealised)), card("Realised P/L", inr(v.realised)),
    card("XIRR", perf.xirr_pct === undefined || perf.xirr_pct === null ? "n/a" : fmt(perf.xirr_pct) + "%",
      perf.benchmark_xirr_pct !== undefined && perf.benchmark_xirr_pct !== null ? `${perf.benchmark} on the same flows: ${fmt(perf.benchmark_xirr_pct)}%` : ""),
    card("Effective positions", fmt(v.concentration.effective_positions), `largest ${fmt(v.concentration.largest_position_pct)}%`))];
  for (const ca of v.unrecorded_corporate_actions || []) out.push(msg(`${ca.symbol}: ${ca.action}`, true));
  for (const c of p.consistency || []) out.push(msg(c, true));
  out.push(panel("Holdings", table([{ t: "Stock", f: r => h("a", { href: `#stock/${r.symbol}` }, r.symbol) }, { t: "Sector", k: "industry" },
    { t: "Qty", f: r => fmt(r.quantity, 0), num: 1 }, { t: "Avg cost", f: r => fmt(r.avg_cost), num: 1 },
    { t: "Price (date)", f: r => r.price ? `${fmt(r.price)} (${r.price_date})` : "unpriced" },
    { t: "Value", f: r => inr(r.market_value), num: 1 }, { t: "P/L", f: r => signed(r.unrealised), num: 1 },
    { t: "P/L %", f: r => signed(r.unrealised_pct, "%"), num: 1 }, { t: "Weight", f: r => fmt(r.weight_pct) + "%", num: 1 }], v.holdings)));
  out.push(panel("Sector allocation", table([{ t: "Sector", k: "s" }, { t: "Weight", f: r => fmt(r.w) + "%", num: 1 }],
    Object.entries(v.sector_allocation_pct).map(([s, w]) => ({ s, w })))));
  const cashAmt = h("input", { id: "cashamt", size: 10 });
  const cashAct = h("select", { id: "cashact" }, ["set", "deposit", "withdraw"].map(a => h("option", { value: a }, a)));
  const cashMsg = h("span", { class: "note" });
  out.push(panel("Cash", h("form", { class: "inline", onsubmit: async (e) => { e.preventDefault();
    try { await post("/api/cash", { action: cashAct.value, amount: Number(cashAmt.value) }); route(); } catch (err) { cashMsg.textContent = err.message; } } },
    h("label", {}, "Action", cashAct), h("label", {}, "Amount (Rs)", cashAmt), h("button", { type: "submit" }, "Save"), cashMsg),
    h("p", { class: "note" }, "Use 'set' to match the balance your broker shows. Unconfirmed cash is treated as zero in plans.")));
  const F = {};
  const field = (k, label, attrs = {}) => h("label", {}, label, F[k] = h("input", { size: 9, ...attrs }));
  const txMsg = h("span", { class: "note" });
  F.type = h("select", {}, ["BUY", "SELL", "DIVIDEND", "SPLIT", "BONUS"].map(x => h("option", { value: x }, x)));
  out.push(panel("Record a transaction you made", h("form", { class: "inline", onsubmit: async (e) => { e.preventDefault();
    const body = Object.fromEntries(Object.entries(F).map(([k, el]) => [k, el.value || null]));
    try { await post("/api/portfolio/transactions", body); route(); } catch (err) { txMsg.textContent = err.message; } } },
    field("date", "Date", { type: "date" }), field("symbol", "Symbol"), h("label", {}, "Type", F.type), field("quantity", "Qty"),
    field("price", "Price"), field("charges", "Charges"), field("amount", "Dividend amt"), field("ratio", "Ratio new:old"),
    h("button", { type: "submit" }, "Record"), txMsg)));
  const csvBox = h("textarea", { placeholder: "date,symbol,type,quantity,price,charges,amount,ratio,note,external_id" });
  const mapBox = h("input", { size: 50, placeholder: "optional mapping, e.g. Trade Date=date,Scrip=symbol" });
  const impOut = h("pre", { class: "note" });
  const doImport = async (dry) => { try { const r = await post("/api/portfolio/import", { csv: csvBox.value, mapping: mapBox.value || null, dry_run: dry });
    impOut.textContent = JSON.stringify(r, null, 1); if (!dry) route(); } catch (err) { impOut.textContent = err.message; } };
  out.push(panel("Import transactions (CSV)", csvBox, h("div", { class: "inline" }, mapBox,
    h("button", { type: "button", class: "ghost", onclick: () => doImport(true) }, "Check (dry run)"),
    h("button", { type: "button", onclick: () => doImport(false) }, "Import")), impOut));
  out.push(panel("Contribution to P/L", table([{ t: "Stock", k: "symbol" }, { t: "P/L", f: r => signed(r.pnl), num: 1 },
    { t: "Share", f: r => fmt(r.share_of_pnl_pct) + "%", num: 1 }], perf.contribution || []),
    h("ul", { class: "plain" }, (perf.notes || []).map(n => h("li", { class: "note" }, n)))));
  out.push(panel("Transactions", table([{ t: "Id", k: "id", num: 1 }, { t: "Date", k: "trade_date" }, { t: "Type", k: "kind" },
    { t: "Symbol", k: "symbol" }, { t: "Qty", f: r => fmt(r.quantity, 0), num: 1 }, { t: "Price", f: r => fmt(r.price), num: 1 },
    { t: "Charges", f: r => fmt(r.charges), num: 1 }, { t: "Note", k: "note" },
    { t: "", f: r => h("button", { type: "button", class: "ghost", onclick: async () => {
      try { await api(`/api/portfolio/transactions/${r.id}`, { method: "DELETE" }); route(); } catch (err) { txMsg.textContent = err.message; } } }, "Delete") }],
    [...p.transactions].reverse())));
  return out;
};

views.agents = async () => {
  const runs = await api("/api/research/runs");
  const out = [h("h1", {}, "Agent observatory")];
  if (!runs.length) return [...out, msg("No research runs yet. Start one from the Plan page.")];
  const sel = h("select", { onchange: () => load(sel.value) }, runs.map(r => h("option", { value: r.id }, `run ${r.id}: ${r.started_at} ${r.kind} ${r.status}`)));
  const holder = h("div");
  out.push(panel(null, h("label", {}, "Research run", sel)), holder);
  async function load(id) {
    const log = await api(`/api/research/${id}/agents`);
    holder.replaceChildren(panel(`${log.length} agent executions`, table([
      { t: "Agent", k: "agent" }, { t: "Subject", k: "subject" }, { t: "Status", f: r => pill(r.status) },
      { t: "Stance", f: r => pill(r.stance) }, { t: "Conclusion", k: "conclusion" },
      { t: "Tools used", f: r => (r.tools_used || []).join(", ") }, { t: "ms", k: "duration_ms", num: 1 },
      { t: "Evidence", f: r => h("details", {}, h("summary", {}, `${r.evidence.length} items`),
        h("ul", { class: "plain" }, r.evidence.map(e => h("li", {}, `${e.claim}  [${e.kind}; ${e.source}${e.as_of ? "; " + e.as_of : ""}]`)))) },
      { t: "Concerns", f: r => r.concerns.join("; ") }], log)));
  }
  await load(runs[0].id);
  return out;
};

views.quant = async () => {
  const m = await api("/api/models");
  const out = [h("h1", {}, "Quantitative research"), panel(null, jobButton("Train and backtest on stored prices",
    () => post("/api/models/train", { horizon: 6 }), () => route()),
    h("p", { class: "note" }, "Walk-forward validation with purging; only models that pass every promotion rule, including a point-in-time universe, are used in recommendations."))];
  out.push(panel("Model registry", table([{ t: "Id", k: "id", num: 1 }, { t: "Model", k: "name" }, { t: "Status", f: r => pill(r.status) },
    { t: "Horizon", f: r => `${r.horizon_days} days` }, { t: "AUC", f: r => fmt(r.summary?.auc_mean, 3), num: 1 },
    { t: "Rank IC", f: r => fmt(r.summary?.rank_ic_mean, 3), num: 1 }, { t: "Calibration error", f: r => fmt(r.summary?.ece, 3), num: 1 },
    { t: "Reasons", k: "reasons" }], m.models)));
  const lr = m.latest_research;
  if (!lr) return [...out, msg("No research report yet.")];
  out.push(panel("Baselines a model must beat", table([{ t: "Baseline", k: "n" }, { t: "AUC", f: r => fmt(r.auc_mean, 3), num: 1 },
    { t: "Brier", f: r => fmt(r.brier_mean, 4), num: 1 }, { t: "Rank IC", f: r => fmt(r.rank_ic_mean, 3), num: 1 }],
    Object.entries(lr.baselines || {}).map(([n, s]) => ({ n, ...s })))));
  const bt = lr.backtests;
  if (bt) {
    out.push(msg(bt.how_to_read));
    out.push(panel(`Backtests from ${bt.start}`, table([{ t: "Strategy", f: r => r.name || r.n },
      { t: "CAGR", f: r => pct(r.cagr), num: 1 }, { t: "vs equal-weight universe", f: r => pct(r.excess_cagr_vs_equal_weight_universe), num: 1 },
      { t: "Volatility", f: r => pct(r.volatility), num: 1 }, { t: "Max drawdown", f: r => pct(r.max_drawdown), num: 1 },
      { t: "Sharpe", f: r => fmt(r.sharpe), num: 1 }, { t: "Turnover / yr", f: r => fmt(r.annual_turnover), num: 1 },
      { t: "Costs paid", f: r => inr(r.costs_paid), num: 1 }, { t: "XIRR", f: r => r.xirr === undefined ? "" : pct(r.xirr), num: 1 }],
      Object.entries(bt.results).map(([n, r]) => ({ n, ...r })))));
  }
  out.push(panel("Known biases", h("ul", { class: "plain" }, (lr.biases || []).map(b => h("li", {}, b)))));
  return out;
};

views.settings = async () => {
  const [p, health, costs] = await Promise.all([api("/api/profile"), api("/api/health"), api("/api/costs")]);
  const prof = p.profile, schema = p.schema;
  const inputs = {};
  const rows = Object.entries(prof).filter(([k]) => !k.startsWith("allow_") && k !== "auto_execute").map(([k, val]) => {
    const el = Array.isArray(val) ? h("input", { value: val.join(","), size: 30 })
      : schema[k]?.enum ? h("select", {}, schema[k].enum.map(o => h("option", { value: o, selected: o === val }, o)))
      : h("input", { value: val, size: 14 });
    inputs[k] = [el, val];
    return h("label", {}, k.replaceAll("_", " "), el);
  });
  const status = h("span", { class: "note" });
  const out = [h("h1", {}, "Settings"), panel("Investment profile", h("form", { class: "inline", onsubmit: async (e) => {
    e.preventDefault();
    const body = {};
    for (const [k, [el, orig]] of Object.entries(inputs)) {
      const v = el.value;
      body[k] = Array.isArray(orig) ? v.split(",").map(s => s.trim()).filter(Boolean) : typeof orig === "number" ? Number(v) : v;
    }
    try { await api("/api/profile", { method: "PUT", body: JSON.stringify(body) }); status.textContent = "saved"; } catch (err) { status.textContent = err.message; }
  } }, rows, h("button", { type: "submit" }, "Save"), status),
    h("p", { class: "note" }, "Automatic execution, intraday, F&O, margin, MTF, leverage and short selling cannot be enabled: the profile schema refuses them."))];
  out.push(panel(`Charges and tax schedule (verified ${costs.schedule.verified_on})`,
    h("ul", { class: "plain" }, costs.schedule.caveats.map(c => h("li", { class: "note" }, c))),
    table([{ t: "Example", k: "n" }, { t: "Brokerage", f: r => inr(r.brokerage), num: 1 }, { t: "STT", f: r => inr(r.stt), num: 1 },
      { t: "Stamp", f: r => inr(r.stamp_duty), num: 1 }, { t: "DP", f: r => inr(r.dp), num: 1 }, { t: "GST", f: r => inr(r.gst), num: 1 },
      { t: "Total", f: r => inr(r.total), num: 1 }],
      [{ n: "Buy Rs 10,000", ...costs.example_buy_10000 }, { n: "Sell Rs 10,000", ...costs.example_sell_10000 }])));
  out.push(panel("System and data sources", h("p", {}, `Version ${health.version}; schema ${health.schema}; ${health.price_symbols} symbols stored, newest bar ${health.newest_bar}. Execution: ${health.execution}.`),
    table([{ t: "Source", k: "source" }, { t: "Official", f: r => r.official ? "yes" : "no" }, { t: "Requests", k: "requests", num: 1 },
      { t: "Cache hits", k: "cache_hits", num: 1 }, { t: "Failures", k: "failures", num: 1 },
      { t: "Circuit", f: r => r.circuit_open ? "open" : "closed" }, { t: "Notes", k: "notes" }], health.sources)));
  return out;
};

// ----------------------------------------------------------------- router

async function route() {
  const [name, ...rest] = (location.hash.slice(1) || "plan").split("/");
  const fn = views[name] || views.plan;
  document.querySelectorAll("#nav a").forEach(a => a.classList.toggle("on", a.getAttribute("href") === `#${name}`));
  view.replaceChildren(h("p", { class: "note" }, "Loading..."));
  try { view.replaceChildren(...(await fn(rest.join("/")))); }
  catch (e) { view.replaceChildren(msg(`Could not load: ${e.message}`, true)); }
}

document.getElementById("token-save").addEventListener("click", () => {
  token = document.getElementById("token-input").value;
  sessionStorage.setItem("iii-token", token);
  document.getElementById("token-bar").classList.add("hidden");
  route();
});
window.addEventListener("hashchange", route);
route();
