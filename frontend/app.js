/* =========================================================================
   Revenue ERP — frontend app (vanilla JS, no build step)
   Talks to the Python stdlib API in backend/server.py.
   ========================================================================= */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const PALETTE = ["#4cc2ff", "#7c8cff", "#38d39f", "#fbbf24", "#b085ff",
                 "#f472b6", "#f59e0b", "#34d399", "#60a5fa", "#a78bfa"];

const state = {
  meta: null,
  tab: "dashboard",
  granularity: "month",
  orders: { page: 1, pageSize: 15, status: "all", search: "" },
  currentOrder: null,
  samples: [],
};

/* ----------------------------- formatting ----------------------------- */
const money = (n) => "$" + Number(n || 0).toLocaleString("en-US",
  { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const money0 = (n) => "$" + Math.round(Number(n || 0)).toLocaleString("en-US");
const compact = (n) => {
  n = Number(n || 0);
  const a = Math.abs(n);
  if (a >= 1e6) return "$" + (n / 1e6).toFixed(2) + "M";
  if (a >= 1e3) return "$" + (n / 1e3).toFixed(1) + "k";
  return "$" + n.toFixed(0);
};
const num = (n) => Number(n || 0).toLocaleString("en-US");
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const statusBadge = (s) => `<span class="status ${esc(s)}">${esc(String(s).replace(/_/g, " "))}</span>`;

/* ------------------------------- helpers ------------------------------ */
async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  const res = await fetch(path, { ...opts, headers });
  let data = {};
  try { data = await res.json(); } catch (_) { /* ignore */ }
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

let toastTimer;
function toast(msg, kind = "") {
  const el = $("#toast");
  el.textContent = msg;
  el.className = "toast show " + kind;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = "toast"; }, 3200);
}

function openModal(id) { $("#" + id).classList.add("open"); }
function closeModal(id) { $("#" + id).classList.remove("open"); }

/* ------------------------------- filters ------------------------------ */
function currentFilters() {
  const map = { start: "fStart", end: "fEnd", channel: "fChannel",
                department: "fDepartment", segment: "fSegment", country: "fCountry" };
  const p = new URLSearchParams();
  for (const [key, id] of Object.entries(map)) {
    const v = $("#" + id).value;
    if (v) p.set(key, v);
  }
  return p;
}
function filterQS(extra = {}) {
  const p = currentFilters();
  for (const [k, v] of Object.entries(extra)) if (v != null && v !== "") p.set(k, v);
  return p.toString();
}

/* ============================ DASHBOARD ============================== */
async function loadDashboard() {
  const base = filterQS();
  try {
    const [kpis, ts, cat, chan, pay, region, tp, tc] = await Promise.all([
      api("/api/kpis?" + base),
      api("/api/timeseries?" + filterQS({ granularity: state.granularity })),
      api("/api/revenue-by-category?" + base),
      api("/api/revenue-by-channel?" + base),
      api("/api/revenue-by-payment?" + base),
      api("/api/revenue-by-region?" + base),
      api("/api/top-products?limit=8&" + base),
      api("/api/top-customers?limit=8&" + base),
    ]);
    renderKPIs(kpis);
    renderTrend(ts);
    renderBars($("#catBars"), cat.data, (d) =>
      `${esc(d.category)} <span class="tag">${esc(d.department)}</span>`, "net", PALETTE);
    renderDonut(chan.data);
    renderBars($("#payBars"), pay.data, (d) =>
      `${esc(d.payment_method)} <span class="tag">${esc(d.type)}</span>`, "net",
      ["#4cc2ff", "#7c8cff", "#38d39f", "#fbbf24"]);
    renderBars($("#regionBars"), region.data, (d) =>
      `${esc(d.region)} <span class="tag">${esc(d.country)}</span>`, "net", PALETTE);
    renderTopProducts(tp.data);
    renderTopCustomers(tc.data);
  } catch (err) {
    toast(err.message, "error");
  }
}

function renderKPIs(k) {
  const cards = [
    { label: "Gross Revenue", value: money0(k.gross_revenue), sub: `Discounts ${money0(k.discounts)}`, color: "#4cc2ff" },
    { label: "Net Revenue", value: money0(k.net_revenue), sub: "After discounts & refunds", color: "#38d39f", cls: "pos" },
    { label: "Refunds", value: money0(k.refunds), sub: `Refund rate ${k.refund_rate}%`, color: "#fb7185", cls: "neg" },
    { label: "Avg Order Value", value: money(k.aov), sub: `${num(k.order_count)} orders`, color: "#b085ff" },
    { label: "Recognized Revenue", value: money0(k.recognized_revenue), sub: "Settlement-aware", color: "#7c8cff" },
    { label: "Deferred Revenue", value: money0(k.deferred_revenue), sub: "Pending orders", color: "#fbbf24" },
    { label: "Orders", value: num(k.total), sub: `${num(k.pending_orders)} pending · ${num(k.canceled_orders)} canceled`, color: "#34d399" },
    { label: "Units Sold", value: num(k.units_sold), sub: `${num(k.orders_with_refunds)} with refunds`, color: "#f472b6" },
  ];
  $("#kpiGrid").innerHTML = cards.map((c) => `
    <div class="kpi" style="--kpi-color:${c.color}">
      <div class="kpi-label">${c.label}</div>
      <div class="kpi-value ${c.cls || ""}">${c.value}</div>
      <div class="kpi-sub">${c.sub}</div>
    </div>`).join("");
}

/* ------------------------------ charts -------------------------------- */
function renderTrend(ts) {
  const chart = $("#trendChart");
  const legend = $("#trendLegend");
  const data = ts.data || [];
  if (!data.length) {
    chart.innerHTML = `<div class="empty">No revenue in this range</div>`;
    legend.innerHTML = "";
    return;
  }
  const labels = data.map((d) => d.period);
  const series = [
    { name: "Gross", color: "#4cc2ff", values: data.map((d) => d.gross) },
    { name: "Net", color: "#38d39f", values: data.map((d) => d.net) },
    { name: "Recognized", color: "#b085ff", values: data.map((d) => d.recognized) },
    { name: "Refunds", color: "#fb7185", values: data.map((d) => d.refunds) },
  ];
  drawLineChart(chart, labels, series);
  legend.innerHTML = series.map((s) =>
    `<div class="item"><span class="swatch" style="background:${s.color}"></span>${s.name}</div>`
  ).join("");
}

function drawLineChart(chart, labels, series) {
  const W = 880, H = 330, pad = { l: 60, r: 18, t: 18, b: 38 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  let max = 0;
  series.forEach((s) => s.values.forEach((v) => { if (+v > max) max = +v; }));
  const niceMax = max <= 0 ? 1 : max * 1.12;
  const n = labels.length;
  const X = (i) => (n <= 1 ? pad.l + iw / 2 : pad.l + (iw * i) / (n - 1));
  const Y = (v) => pad.t + ih * (1 - +v / niceMax);
  let g = "";
  for (let k = 0; k <= 4; k++) {
    const gy = pad.t + (ih * k) / 4;
    g += `<line x1="${pad.l}" y1="${gy}" x2="${W - pad.r}" y2="${gy}" stroke="#1c2c44"/>`;
    g += `<text x="${pad.l - 10}" y="${gy + 4}" text-anchor="end" fill="#64809f" font-size="10">${compact(niceMax * (1 - k / 4))}</text>`;
  }
  const step = Math.max(1, Math.ceil(n / 10));
  for (let i = 0; i < n; i++) {
    if (i % step === 0 || i === n - 1) {
      g += `<text x="${X(i).toFixed(1)}" y="${H - 12}" text-anchor="middle" fill="#64809f" font-size="10">${esc(labels[i])}</text>`;
    }
  }
  if (n > 0) {
    const s0 = series[0];
    let d = `M ${X(0).toFixed(1)},${Y(s0.values[0]).toFixed(1)}`;
    for (let i = 1; i < n; i++) d += ` L ${X(i).toFixed(1)},${Y(s0.values[i]).toFixed(1)}`;
    d += ` L ${X(n - 1).toFixed(1)},${pad.t + ih} L ${X(0).toFixed(1)},${pad.t + ih} Z`;
    g += `<path d="${d}" fill="url(#areaGrad)" opacity="0.55"/>`;
  }
  series.forEach((s) => {
    const pts = s.values.map((v, i) => `${X(i).toFixed(1)},${Y(v).toFixed(1)}`).join(" ");
    g += `<polyline points="${pts}" fill="none" stroke="${s.color}" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>`;
    s.values.forEach((v, i) => {
      g += `<circle cx="${X(i).toFixed(1)}" cy="${Y(v).toFixed(1)}" r="8" fill="transparent"><title>${esc(labels[i])} · ${s.name}: ${money(v)}</title></circle>`;
    });
  });
  chart.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">
    <defs><linearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="${series[0].color}" stop-opacity="0.35"/>
      <stop offset="100%" stop-color="${series[0].color}" stop-opacity="0"/>
    </linearGradient></defs>${g}</svg>`;
}

function renderBars(el, data, labelFn, valueKey, colors) {
  if (!data || !data.length) { el.innerHTML = `<div class="empty">No data</div>`; return; }
  const max = Math.max(1, ...data.map((d) => Math.abs(Number(d[valueKey]) || 0)));
  el.innerHTML = data.map((d, i) => {
    const v = Number(d[valueKey]) || 0;
    const w = (Math.max(0, v) / max) * 100;
    const color = colors ? colors[i % colors.length] : "#4cc2ff";
    return `<div class="bar-row">
      <div class="bar-label">${labelFn(d)}</div>
      <div class="bar-value">${money0(v)}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${w}%;background:${color}"></div></div>
    </div>`;
  }).join("");
}

function renderDonut(data) {
  const el = $("#channelDonut"), legend = $("#channelLegend");
  const rows = (data || []).filter((d) => (d.net || 0) > 0);
  const total = rows.reduce((a, d) => a + d.net, 0);
  if (!rows.length) { el.innerHTML = `<div class="empty">No data</div>`; legend.innerHTML = ""; return; }
  const R = 70, C = 2 * Math.PI * R;
  let offset = 0, segs = "";
  rows.forEach((d, i) => {
    const frac = total ? d.net / total : 0;
    const len = C * frac;
    const color = PALETTE[i % PALETTE.length];
    segs += `<circle cx="100" cy="100" r="${R}" fill="none" stroke="${color}" stroke-width="26"
      stroke-dasharray="${len.toFixed(2)} ${(C - len).toFixed(2)}"
      stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 100 100)">
      <title>${esc(d.channel)}: ${money(d.net)}</title></circle>`;
    offset += len;
  });
  el.innerHTML = `<svg viewBox="0 0 200 200" width="190" height="190">${segs}
    <text x="100" y="95" text-anchor="middle" fill="#8ba0bd" font-size="10.5">Net Revenue</text>
    <text x="100" y="117" text-anchor="middle" fill="#e6edf7" font-size="17" font-weight="700">${compact(total)}</text></svg>`;
  legend.innerHTML = rows.map((d, i) => {
    const pct = total ? ((d.net / total) * 100).toFixed(1) : 0;
    return `<div class="item"><span class="swatch" style="background:${PALETTE[i % PALETTE.length]}"></span>${esc(d.channel)}<span class="val">${compact(d.net)} · ${pct}%</span></div>`;
  }).join("");
}

function renderTopProducts(data) {
  const el = $("#topProducts");
  if (!data || !data.length) { el.innerHTML = `<div class="empty">No data</div>`; return; }
  el.innerHTML = `<table class="data-table compact"><thead><tr>
      <th>Product</th><th>Category</th><th class="num">Units</th><th class="num">Net</th></tr></thead><tbody>
      ${data.map((d) => `<tr>
        <td>${esc(d.name)}<div class="muted-sub">${esc(d.sku)}</div></td>
        <td>${esc(d.category)}</td>
        <td class="num">${num(d.units)}</td>
        <td class="num">${money0(d.net)}</td></tr>`).join("")}
      </tbody></table>`;
}

function renderTopCustomers(data) {
  const el = $("#topCustomers");
  if (!data || !data.length) { el.innerHTML = `<div class="empty">No data</div>`; return; }
  el.innerHTML = `<table class="data-table compact"><thead><tr>
      <th>Customer</th><th>Segment</th><th>Country</th><th class="num">Orders</th><th class="num">Net</th></tr></thead><tbody>
      ${data.map((d) => `<tr>
        <td>${esc(d.name)}</td>
        <td>${esc(d.segment)} <span class="muted-sub">${esc(d.segment_tier)}</span></td>
        <td>${esc(d.country)}</td>
        <td class="num">${num(d.orders)}</td>
        <td class="num">${money0(d.net)}</td></tr>`).join("")}
      </tbody></table>`;
}

/* ============================ ORDERS ================================= */
async function loadOrders() {
  const o = state.orders;
  const p = new URLSearchParams({ page: o.page, page_size: o.pageSize, status: o.status });
  if (o.search) p.set("search", o.search);
  const ch = $("#orderChannel").value;
  if (ch) p.set("channel", ch);
  try {
    const res = await api("/api/orders?" + p.toString());
    renderOrdersTable(res);
  } catch (err) { toast(err.message, "error"); }
}

function renderOrdersTable(res) {
  const tbody = $("#ordersTable tbody");
  if (!res.data.length) {
    tbody.innerHTML = `<tr><td colspan="9"><div class="empty">No orders found</div></td></tr>`;
  } else {
    tbody.innerHTML = res.data.map((o) => `<tr class="clickable" data-order="${o.order_id}">
      <td class="mono">${esc(o.order_number)}</td>
      <td>${esc(o.order_date)}</td>
      <td>${esc(o.customer_name)}<div class="muted-sub">${esc(o.customer_email)}</div></td>
      <td>${esc(o.channel)}</td>
      <td>${statusBadge(o.status)}</td>
      <td class="num">${money0(o.gross)}</td>
      <td class="num">${money0(o.refunded)}</td>
      <td class="num">${money0(o.net)}</td>
      <td class="num">${money0(o.order_total)}</td>
    </tr>`).join("");
    $$("#ordersTable tbody tr[data-order]").forEach((tr) =>
      tr.addEventListener("click", () => openOrder(+tr.dataset.order)));
  }
  $("#ordersPager").innerHTML = `
    <span>Page ${res.page} of ${res.pages} · ${num(res.total)} orders</span>
    <button class="btn btn-ghost" ${res.page <= 1 ? "disabled" : ""} data-pg="prev">‹ Prev</button>
    <button class="btn btn-ghost" ${res.page >= res.pages ? "disabled" : ""} data-pg="next">Next ›</button>`;
  const prev = $("#ordersPager [data-pg='prev']");
  const next = $("#ordersPager [data-pg='next']");
  if (prev) prev.onclick = () => { state.orders.page--; loadOrders(); };
  if (next) next.onclick = () => { state.orders.page++; loadOrders(); };
}

async function openOrder(id) {
  try {
    const o = await api("/api/orders/" + id);
    state.currentOrder = o;
    renderOrderModal(o);
    openModal("orderModal");
  } catch (err) { toast(err.message, "error"); }
}

function renderOrderModal(o) {
  $("#orderModalTitle").innerHTML = `Order <span class="mono">${esc(o.order_number)}</span> ${statusBadge(o.status)}`;
  const s = o.summary;
  const canFulfill = ["pending", "paid"].includes(o.status);
  const canCancel = ["pending", "paid"].includes(o.status);
  const canRefund = !["pending", "canceled", "refunded"].includes(o.status);

  const stats = [
    ["Gross", money(s.gross), "#4cc2ff"], ["Discount", money(s.discount), "#fbbf24"],
    ["Shipping", money(s.shipping), "#38d39f"], ["Tax", money(s.tax), "#8ba0bd"],
    ["Refunded", money(s.refunded), "#fb7185"], ["Net", money(s.net), "#38d39f"],
    ["Recognized", money(s.recognized), "#b085ff"], ["Deferred", money(s.deferred), "#fbbf24"],
  ];

  const itemRows = o.items.map((it) => {
    const refundable = canRefund && it.remaining_qty > 0;
    return `<tr>
      <td>${esc(it.product_name)}<div class="muted-sub">${esc(it.sku)} · ${esc(it.category)}</div></td>
      <td class="num">${it.quantity}</td>
      <td class="num">${money(it.unit_price)}</td>
      <td class="num">${money(it.line_net)}</td>
      <td class="num">${money(it.refunded_amount)}</td>
      <td class="num">${money(it.line_recognized)}</td>
      <td class="num">${it.remaining_qty}</td>
      <td>${refundable ? `<button class="btn btn-danger line-refund" data-line="${it.line_item_id}" data-remaining="${it.remaining_qty}" style="padding:4px 10px;font-size:11px">Refund</button>` : statusBadge(it.line_status)}</td>
    </tr>`;
  }).join("");

  const refundRows = o.refunds.length ? o.refunds.map((r) => `<tr>
      <td>${esc(r.refund_date)}</td>
      <td>${esc(r.product_name || "—")}</td>
      <td>${money(r.amount)}</td>
      <td>${esc(r.reason)}</td>
      <td>${statusBadge(r.status)}</td></tr>`).join("") :
    `<tr><td colspan="5"><div class="empty">No refunds</div></td></tr>`;

  const payRows = o.payments.map((p) => `<tr>
      <td>${esc(p.method)}</td><td>${esc(p.state)}</td>
      <td class="num">${money(p.amount)}</td>
      <td>${esc(p.paid_at || "—")}</td></tr>`).join("") ||
    `<tr><td colspan="4"><div class="empty">No payments</div></td></tr>`;

  $("#orderModalBody").innerHTML = `
    <div class="detail-actions">
      ${canFulfill ? `<button class="btn btn-primary" data-action="fulfill">✓ Fulfill &amp; Settle</button>` : ""}
      ${canRefund ? `<button class="btn btn-danger" data-action="refund">↺ Refund</button>` : ""}
      ${canCancel ? `<button class="btn btn-ghost" data-action="cancel">✕ Cancel Order</button>` : ""}
    </div>
    <div class="order-meta">
      <b>${esc(o.customer_name)}</b> · ${esc(o.customer_email)} · ${esc(o.segment)} ${esc(o.segment_tier)}<br>
      ${esc(o.channel)} · ${esc(o.payment_method)} · ${esc(o.order_date)}
      ${o.promo_code ? `· promo <b>${esc(o.promo_code)}</b>` : ""}
    </div>
    <div class="detail-grid" style="margin-top:14px">
      ${stats.map(([l, v, c]) => `<div class="detail-stat"><div class="ds-label">${l}</div><div class="ds-value" style="color:${c}">${v}</div></div>`).join("")}
    </div>
    <div class="detail-section">
      <h4>Line Items &amp; Revenue Status</h4>
      <div class="table-wrap"><table class="data-table compact"><thead><tr>
        <th>Product</th><th class="num">Qty</th><th class="num">Unit</th>
        <th class="num">Net</th><th class="num">Refunded</th><th class="num">Recognized</th>
        <th class="num">Remaining</th><th></th></tr></thead><tbody>${itemRows}</tbody></table></div>
    </div>
    <div class="detail-section">
      <h4>Refunds</h4>
      <div class="table-wrap"><table class="data-table compact"><thead><tr>
        <th>Date</th><th>Product</th><th class="num">Amount</th><th>Reason</th><th>Status</th>
      </tr></thead><tbody>${refundRows}</tbody></table></div>
    </div>
    <div class="detail-section">
      <h4>Payments</h4>
      <div class="table-wrap"><table class="data-table compact"><thead><tr>
        <th>Method</th><th>State</th><th class="num">Amount</th><th>Paid at</th>
      </tr></thead><tbody>${payRows}</tbody></table></div>
    </div>`;

  $$("#orderModalBody [data-action]").forEach((btn) =>
    btn.addEventListener("click", () => orderAction(o.order_id, btn.dataset.action)));
  $$("#orderModalBody .line-refund").forEach((btn) =>
    btn.addEventListener("click", () => openRefundModal(o, +btn.dataset.line)));
}

async function orderAction(orderId, action) {
  try {
    if (action === "fulfill") {
      const o = await api(`/api/orders/${orderId}/fulfill`, { method: "POST", body: "{}" });
      state.currentOrder = o; renderOrderModal(o);
      toast("Order fulfilled & payment settled", "success");
    } else if (action === "cancel") {
      if (!confirm("Cancel this order? Reserved stock will be released.")) return;
      const o = await api(`/api/orders/${orderId}/cancel`, { method: "POST", body: "{}" });
      state.currentOrder = o; renderOrderModal(o);
      toast("Order canceled", "success");
    } else if (action === "refund") {
      openRefundModal(state.currentOrder);
      return;
    }
    await Promise.all([loadOrders(), loadDashboard()]);
  } catch (err) { toast(err.message, "error"); }
}

/* ---------------------------- refund modal --------------------------- */
function openRefundModal(order, lineItemId) {
  const form = $("#refundForm");
  form.reset();
  form.order_id.value = order.order_id;
  const select = form.line_item_id;
  const options = [`<option value="all">All remaining line items (full refund)</option>`];
  order.items.filter((it) => it.remaining_qty > 0).forEach((it) => {
    options.push(`<option value="${it.line_item_id}" data-remaining="${it.remaining_qty}">
      ${esc(it.product_name)} — ${it.remaining_qty} of ${it.quantity} available</option>`);
  });
  select.innerHTML = options.join("");
  if (lineItemId) select.value = String(lineItemId);
  syncRefundFields(order);
  select.onchange = () => syncRefundFields(order);
  openModal("refundModal");
}

function syncRefundFields(order) {
  const form = $("#refundForm");
  const isAll = form.line_item_id.value === "all";
  const opt = form.line_item_id.selectedOptions[0];
  const remaining = isAll ? null : +opt.dataset.remaining;
  form.quantity.disabled = isAll;
  form.amount.disabled = isAll;
  if (isAll) { form.quantity.value = ""; form.amount.value = ""; }
  else {
    form.quantity.max = remaining;
    form.quantity.value = remaining;
    form.amount.value = "";
  }
  $("#refundHint").textContent = isAll
    ? "Refunds every remaining unit across all lines. Amounts are calculated net of discounts."
    : `Remaining: ${remaining} unit(s). Leave amount blank to auto-calculate net refund.`;
}

async function submitRefund(e) {
  e.preventDefault();
  const form = e.target;
  const orderId = form.order_id.value;
  const body = { reason: form.reason.value };
  if (form.line_item_id.value !== "all") {
    body.line_item_id = +form.line_item_id.value;
    body.quantity = +form.quantity.value;
    if (form.amount.value) body.amount = +form.amount.value;
  }
  try {
    const o = await api(`/api/orders/${orderId}/refund`, {
      method: "POST", body: JSON.stringify(body),
    });
    closeModal("refundModal");
    state.currentOrder = o;
    renderOrderModal(o);
    openModal("orderModal");
    toast(`Refund processed — order is now ${o.status.replace(/_/g, " ")}`, "success");
    await Promise.all([loadOrders(), loadDashboard()]);
  } catch (err) { toast(err.message, "error"); }
}

/* ============================ NEW ORDER =============================== */
function fillSelect(select, items, valueFn, labelFn) {
  select.innerHTML = items.map((it) =>
    `<option value="${esc(valueFn(it))}">${esc(labelFn(it))}</option>`).join("");
}

function initNewOrderForm() {
  const m = state.meta;
  const f = $("#newOrderForm");
  fillSelect(f.customer_id, m.customers, (c) => c.customer_id,
    (c) => `${c.name} · ${c.email}`);
  fillSelect(f.channel_id, m.channels, (c) => c.channel_id, (c) => c.name);
  fillSelect(f.payment_method_id, m.payment_methods, (p) => p.payment_method_id,
    (p) => `${p.name} (${p.type})`);
  const promo = f.promotion_id;
  promo.innerHTML = `<option value="">None</option>` + m.promotions.map((p) =>
    `<option value="${p.promotion_id}">${esc(p.code)} — ${esc(p.name)}</option>`).join("");
  f.order_date.value = new Date().toISOString().slice(0, 10);
  $("#newOrderItems").innerHTML = "";
  addOrderItemRow();
  addOrderItemRow();
  f.oninput = updateOrderPreview;
  f.onchange = updateOrderPreview;
  f.onsubmit = submitNewOrder;
  $("#addItemBtn").onclick = () => addOrderItemRow();
}

function productOptions(selected) {
  return state.meta.products.map((p) =>
    `<option value="${p.product_id}" ${selected === p.product_id ? "selected" : ""}>
      ${esc(p.name)} — ${money(p.unit_price)} (stock ${p.inventory_qty})
    </option>`).join("");
}

function addOrderItemRow() {
  const wrap = $("#newOrderItems");
  const row = document.createElement("div");
  row.className = "order-item-row";
  row.innerHTML = `
    <select class="item-product">${productOptions()}</select>
    <input type="number" class="item-qty" min="1" value="1" />
    <button type="button" class="icon-btn remove" title="Remove">✕</button>`;
  row.querySelector(".remove").onclick = () => {
    if ($$("#newOrderItems .order-item-row").length > 1) { row.remove(); updateOrderPreview(); }
  };
  wrap.appendChild(row);
  updateOrderPreview();
}

function updateOrderPreview() {
  const f = $("#newOrderForm");
  const rows = $$("#newOrderItems .order-item-row");
  let gross = 0;
  rows.forEach((r) => {
    const pid = +r.querySelector(".item-product").value;
    const qty = +r.querySelector(".item-qty").value || 0;
    const prod = state.meta.products.find((p) => p.product_id === pid);
    if (prod) gross += prod.unit_price * qty;
  });
  const promoId = f.promotion_id.value;
  let discount = 0;
  if (promoId) {
    const promo = state.meta.promotions.find((p) => p.promotion_id === +promoId);
    if (promo) {
      discount = promo.discount_type === "percent"
        ? gross * promo.discount_value / 100
        : Math.min(gross, promo.discount_value);
    }
  }
  const channelId = +f.channel_id.value || 1;
  const shipping = (gross >= 100 || channelId === 3) ? 0 : 9;
  const tax = 0.08 * (gross - discount + shipping);
  const total = gross - discount + shipping + tax;
  $("#orderPreview").innerHTML = `
    <div class="pv"><span>Gross</span><span>${money(gross)}</span></div>
    <div class="pv"><span>Discount</span><span>-${money(discount)}</span></div>
    <div class="pv"><span>Shipping</span><span>${money(shipping)}</span></div>
    <div class="pv"><span>Tax (8%)</span><span>${money(tax)}</span></div>
    <div class="pv"><span>Order Total</span><span style="color:var(--green)">${money(total)}</span></div>`;
}

async function submitNewOrder(e) {
  e.preventDefault();
  const f = e.target;
  const items = $$("#newOrderItems .order-item-row").map((r) => ({
    product_id: +r.querySelector(".item-product").value,
    quantity: +r.querySelector(".item-qty").value,
  })).filter((i) => i.quantity > 0);
  if (!items.length) { toast("Add at least one line item", "error"); return; }
  const body = {
    customer_id: +f.customer_id.value,
    channel_id: +f.channel_id.value,
    payment_method_id: +f.payment_method_id.value,
    promotion_id: f.promotion_id.value ? +f.promotion_id.value : null,
    order_date: f.order_date.value,
    status: f.status.value,
    items,
  };
  try {
    const created = await api("/api/orders", { method: "POST", body: JSON.stringify(body) });
    closeModal("newOrderModal");
    toast(`Order ${created.order_number} created`, "success");
    await Promise.all([loadOrders(), loadDashboard()]);
    openOrder(created.order_id);
  } catch (err) { toast(err.message, "error"); }
}

/* =========================== EXPLORER ================================ */
async function loadSchema() {
  try {
    const s = await api("/api/schema");
    $("#schemaSummary").textContent =
      `${s.summary.tables} tables · ${s.summary.fact_tables} fact · ${s.summary.dimension_tables} dimensions`;
    const layers = [
      ["fact", "Fact Tables (measures)"],
      ["dimension", "Dimension Tables (star)"],
      ["OLTP", "Operational / ERP (OLTP)"],
      ["meta", "Warehouse Meta"],
    ];
    $("#schemaGroups").innerHTML = layers.map(([key, title]) => {
      const tables = s.tables.filter((t) => t.layer === key);
      if (!tables.length) return "";
      return `<div class="schema-group"><h4>${title} <span class="count">${tables.length}</span></h4>
        <div class="schema-grid">${tables.map((t) => `
          <div class="table-card-sm">
            <div class="tc-head">
              <span class="tc-name">${esc(t.name)}</span>
              <span class="tc-rows">${num(t.row_count)} rows</span>
            </div>
            <div class="tc-cols">${t.columns.map((c) =>
              `<span class="col-pill ${c.pk ? "pk" : ""}" title="${esc(c.type)}${c.pk ? " · primary key" : ""}">${esc(c.name)}</span>`).join("")}</div>
            ${t.foreign_keys.length ? `<div class="tc-fk">FK: ${t.foreign_keys.map((f) =>
              `${esc(f.from)}→${esc(f.table)}`).join(", ")}</div>` : ""}
            <div class="tc-actions"><button class="btn btn-ghost preview-table" data-table="${esc(t.name)}">Preview 25 rows</button></div>
          </div>`).join("")}</div></div>`;
    }).join("");
    $$(".preview-table").forEach((b) => b.onclick = () => {
      const tbl = b.dataset.table;
      $("#sqlInput").value = `SELECT * FROM "${tbl}" LIMIT 25;`;
      runQuery();
    });
  } catch (err) { toast(err.message, "error"); }
}

async function loadSamples() {
  try {
    const res = await api("/api/sample-queries");
    state.samples = res.queries;
    $("#sampleSelect").innerHTML = `<option value="">Load a sample query…</option>` +
      res.queries.map((q, i) => `<option value="${i}">${esc(q.title)}</option>`).join("");
    $("#sampleSelect").onchange = (e) => {
      const q = state.samples[+e.target.value];
      if (q) { $("#sqlInput").value = q.sql; runQuery(); }
    };
  } catch (err) { toast(err.message, "error"); }
}

async function runQuery() {
  const sql = $("#sqlInput").value.trim();
  if (!sql) return;
  const out = $("#queryResult");
  out.innerHTML = `<div class="loading">Running…</div>`;
  try {
    const res = await api("/api/query", { method: "POST", body: JSON.stringify({ sql }) });
    if (!res.columns.length) { out.innerHTML = `<div class="empty">Query returned no columns</div>`; return; }
    const head = res.columns.map((c) => `<th>${esc(c)}</th>`).join("");
    const body = res.rows.map((row) => `<tr>${row.map((v) =>
      v == null ? `<td class="muted-sub">NULL</td>`
        : typeof v === "number" ? `<td class="num">${v.toLocaleString("en-US", { maximumFractionDigits: 2 })}</td>`
          : `<td>${esc(v)}</td>`).join("")}</tr>`).join("");
    out.innerHTML = `<div class="muted-sub" style="margin-bottom:8px">${res.row_count} row(s)${res.truncated ? " · truncated to 500" : ""}</div>
      <table class="data-table compact"><thead><tr>${head}</tr></thead><tbody>${body ||
        `<tr><td colspan="${res.columns.length}"><div class="empty">No rows</div></td></tr>`}</tbody></table>`;
  } catch (err) {
    out.innerHTML = `<div class="empty" style="color:var(--red)">${esc(err.message)}</div>`;
    toast(err.message, "error");
  }
}

/* ============================ BINDINGS =============================== */
function switchTab(name) {
  state.tab = name;
  $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  $$(".view").forEach((v) => v.classList.add("hidden"));
  $("#view-" + name).classList.remove("hidden");
  if (name === "orders") loadOrders();
  if (name === "explorer") loadSchema();
  if (name === "dashboard") loadDashboard();
}

function bindEvents() {
  $$(".tab").forEach((t) => t.addEventListener("click", () => switchTab(t.dataset.tab)));

  $("#applyFilters").onclick = () => { state.orders.page = 1; loadDashboard(); };
  $("#clearFilters").onclick = () => {
    ["fStart", "fEnd"].forEach((id) => { $("#" + id).value = ""; });
    ["fChannel", "fDepartment", "fSegment", "fCountry"].forEach((id) => { $("#" + id).value = ""; });
    loadDashboard();
  };

  $$("#granularity button").forEach((b) => b.onclick = () => {
    state.granularity = b.dataset.gran;
    $$("#granularity button").forEach((x) => x.classList.toggle("active", x === b));
    loadDashboard();
  });

  let searchTimer;
  $("#orderSearch").oninput = (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.orders.search = e.target.value.trim();
      state.orders.page = 1;
      loadOrders();
    }, 280);
  };
  $("#orderStatus").onchange = (e) => {
    state.orders.status = e.target.value;
    state.orders.page = 1; loadOrders();
  };
  $("#orderChannel").onchange = () => { state.orders.page = 1; loadOrders(); };
  $("#newOrderBtn").onclick = () => { initNewOrderForm(); openModal("newOrderModal"); };
  $("#refreshBtn").onclick = async () => {
    try {
      await api("/api/refresh", { method: "POST", body: "{}" });
      await Promise.all([loadDashboard(), loadOrders()]);
      toast("Analytical star schema refreshed", "success");
    } catch (err) { toast(err.message, "error"); }
  };
  $("#runQuery").onclick = runQuery;
  $("#sqlInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); runQuery(); }
  });
  $("#refundForm").onsubmit = submitRefund;

  $$("[data-close]").forEach((b) => b.onclick = () => closeModal(b.dataset.close));
  $$(".modal").forEach((m) => m.addEventListener("click", (e) => {
    if (e.target === m) m.classList.remove("open");
  }));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") $$(".modal.open").forEach((m) => m.classList.remove("open"));
  });
}

function populateFilters() {
  const m = state.meta;
  const ch = $("#fChannel"), och = $("#orderChannel");
  ch.insertAdjacentHTML("beforeend", m.channels.map((c) =>
    `<option value="${c.channel_id}">${esc(c.name)}</option>`).join(""));
  och.insertAdjacentHTML("beforeend", m.channels.map((c) =>
    `<option value="${c.channel_id}">${esc(c.name)}</option>`).join(""));

  const depts = [...new Set(m.categories.map((c) => c.department))];
  $("#fDepartment").insertAdjacentHTML("beforeend", depts.map((d) =>
    `<option value="${esc(d)}">${esc(d)}</option>`).join(""));

  const segs = [...new Set(m.segments.map((s) => s.segment))];
  $("#fSegment").insertAdjacentHTML("beforeend", segs.map((s) =>
    `<option value="${esc(s)}">${esc(s)}</option>`).join(""));

  $("#fCountry").insertAdjacentHTML("beforeend", m.countries.map((c) =>
    `<option value="${esc(c.name)}">${esc(c.name)}</option>`).join(""));
}

/* ============================= INIT ================================== */
async function init() {
  bindEvents();
  try {
    state.meta = await api("/api/meta");
    populateFilters();
    await Promise.all([loadDashboard(), loadSamples()]);
  } catch (err) {
    toast("Failed to load: " + err.message, "error");
  }
}

document.addEventListener("DOMContentLoaded", init);
