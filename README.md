# E-Commerce Revenue System

An end-to-end **ERP order-to-cash + revenue analytics** demo. Operational order
lifecycle logic (orders, line items, pricing, inventory, payments, refunds) is
kept in a normalized OLTP layer, then projected into an **analytical star /
snowflake schema** with fact and dimension tables. A polished single-page
frontend puts a revenue dashboard, an ERP operations console, and a schema/SQL
explorer on top of it.

Everything runs on **Python's standard library** — no `pip install`, no build
step, no external database server. Just `python`.

---

## Highlights

- **ERP order-to-cash workflow** — create orders, fulfill/settle, cancel,
  partial or full refunds, inventory reservation & restock.
- **Revenue recognition rules** — pending is *deferred*, paid/fulfilled is
  *recognized*, refunds adjust recognized revenue; canceled never recognizes.
- **Star / snowflake warehouse in SQLite** — `fact_order_items`,
  `fact_refunds`, `fact_revenue_daily` surrounded by `dim_date`,
  `dim_customer`, `dim_product`, `dim_channel`, `dim_payment_method`,
  `dim_promotion` with snowflaked hierarchies (department→category,
  country→region→city, segment→tier).
- **Interactive dashboard** — KPI cards, gross/net/recognized revenue trend,
  revenue by category, channel (donut), payment method, region, top products
  and customers, with date/channel/department/segment/country filters.
- **ERP operations view** — searchable, filterable, paginated order list with a
  detail drawer to fulfill, cancel, or refund line items and watch the analytics
  recompute instantly.
- **Schema & SQL explorer** — table inventory with row counts, columns and
  foreign keys, plus a guarded read-only SQL runner with curated sample queries.
- **Realistic seed data** — 12 months (2025), ~950 orders, ~1,800 line items,
  140 customers, 36 products, 196 refunds, holiday seasonality, and every
  order/refund state represented.

---

## Quick start

```powershell
# from the project root (itd100/)
python backend/seed.py      # (re)build data/ecommerce.db + analytical facts
python backend/server.py    # serve API + frontend on http://localhost:8000
```

Open **http://localhost:8000**.

- First run: the server auto-seeds if `data/ecommerce.db` is missing.
- Reset the warehouse: delete `data/ecommerce.db` (and `-wal`/`-shm`) and run
  `python backend/seed.py` again.
- Change the port with the `PORT` env var: `$env:PORT=9000; python backend/server.py`.

Requires **Python 3.9+** (developed/tested on 3.12). No third-party packages.

---

## Project structure

```
itd100/
├─ backend/
│  ├─ schema.sql      # DDL: OLTP/ERP tables + star & snowflake warehouse
│  ├─ database.py     # connection, schema bootstrap, ETL (refresh_facts)
│  ├─ seed.py         # deterministic realistic data generator
│  └─ server.py       # stdlib HTTP API + static file host
├─ frontend/
│  ├─ index.html      # dashboard / ERP ops / explorer shell
│  ├─ styles.css      # responsive dark theme
│  └─ app.js          # app logic, hand-rolled SVG charts, fetch calls
├─ data/
│  └─ ecommerce.db    # generated SQLite database
└─ README.md
```

---

## Database architecture

Two layers live in the same SQLite file.

### (A) Operational / ERP layer (normalized, 3NF-ish)

| Table | Purpose |
|---|---|
| `departments` → `categories` → `products` | product hierarchy, price, cost, **inventory_qty** |
| `countries` → `regions` → `cities` | geography hierarchy |
| `segments` | customer segment + tier (`Consumer/Silver`, `SMB/Gold`, …) |
| `customers` | buyer master data |
| `channels`, `payment_methods` | sales channel & payment reference data |
| `promotions` | promo codes (percent / fixed) with validity windows |
| `orders` | order header: status, shipping, tax, discount, dates |
| `order_items` | line items: qty, unit price, line status, refunded qty/amount |
| `payments` | settlement state: authorized → captured → settled / voided |
| `refunds` | refund events (whole order or specific line) |

Foreign keys, `CHECK` constraints (e.g. `refunded_qty <= quantity`,
status domains, non-negative money), and read-path indexes are enforced via
`PRAGMA foreign_keys = ON`.

### (B) Analytical star / snowflake layer

```
                         ┌──────────────┐
        ┌───────────────▶│   dim_date   │◀───────────────┐
        │                └──────────────┘                │
        │                                                │
┌───────────────┐   ┌──────────────────────┐   ┌──────────────────┐
│ dim_customer  │──▶│  fact_order_items    │◀──│   dim_product    │
│ (snowflaked:  │   │  grain = order line  │   │ (snowflaked:     │
│  country→     │   │  measures: gross,    │   │  department→     │
│  region→city, │   │  discount, shipping, │   │  category)       │
│  segment→tier)│   │  tax, net, refunded, │   └──────────────────┘
└───────────────┘   │  recognized, deferred│
                    └──────────┬───────────┘
   ┌───────────────┐           │           ┌──────────────────────┐
   │ dim_channel   │───────────┤───────────│ dim_payment_method   │
   └───────────────┘           │           └──────────────────────┘
                    ┌──────────▼───────────┐   ┌──────────────────┐
                    │   fact_refunds       │   │  dim_promotion   │
                    │  grain = refund event│   └──────────────────┘
                    └──────────────────────┘
                    ┌──────────────────────┐
                    │ fact_revenue_daily   │  grain = date × channel
                    │ (pre-aggregated)     │  for fast KPI reads
                    └──────────────────────┘
```

**Why star + snowflake?**
- All dimensions are *conformed* and centered on `fact_order_items`, giving the
  classic star for fast BI aggregation with a single join per dimension.
- The deeper operational hierarchies (department→category, country→region→city,
  segment→tier) are **flattened into the dimension** as descriptive attributes.
  This is the practical snowflake compromise: the OLTP source stays normalized,
  while the warehouse dimension is denormalized enough to keep queries simple
  (`SELECT ... FROM fact f JOIN dim_product p`). The raw hierarchies remain
  queryable in the OLTP layer for drill-through.

### Measures & additive grain
`fact_order_items` is at **order-line grain**. Order-level charges (header
discount, shipping fee, sales tax) are **allocated pro-rata by line gross** in
the ETL, so every measure (gross, discount, shipping, tax, net, refunded,
recognized, deferred) is additive across any dimension slice.

The ETL (`database.refresh_facts`) rebuilds all dimensions and facts from the
OLTP source inside one transaction and logs each run to `etl_runs`.

---

## Revenue recognition rules

Definitions are centralized in `backend/database.py` (`RECOGNITION_SQL`,
`DEFERRED_SQL`) and reused by the fact build, order detail, and query explorer.

| Order status | Line recognized revenue | Deferred revenue |
|---|---|---|
| `pending` | **0** (not yet earned) | `net − refunds` held as deferred |
| `paid` | `max(net − refunds, 0)` | 0 |
| `fulfilled` | `max(net − refunds, 0)` | 0 |
| `partially_refunded` | `max(net − refunds, 0)` | 0 |
| `refunded` | 0 (fully returned) | 0 |
| `canceled` | **0** | 0 |

Per-line **net** is computed as:

```
gross        = quantity × unit_price
discount     = item discount + (order discount × line_gross / order_gross)
shipping     = order shipping_fee × line_gross / order_gross
tax          = order tax_amount × line_gross / order_gross   (liability, not revenue)
net          = gross − discount + shipping
recognized   = 0 if pending/canceled else max(net − refunded, 0)
deferred     = net if pending else 0
```

### KPI formulas (dashboard)

| KPI | Formula |
|---|---|
| **Gross Revenue** | `Σ gross` over non-canceled lines (before discounts/refunds) |
| **Net Revenue** | `Σ (net − refunded)` over non-canceled lines (after discounts & returns) |
| **Recognized Revenue** | `Σ recognized` (settlement-aware; pending deferred) |
| **Deferred Revenue** | `Σ deferred` (pending orders) |
| **Refunds** | `Σ refunded` (completed refunds) |
| **AOV** | `Net Revenue / distinct non-canceled orders` |
| **Refund Rate** | `Refunds / Gross Revenue × 100` |
| **Units Sold** | `Σ quantity` over non-canceled lines |

### Refund / return rules
- Refunds are allowed on **paid or fulfilled** orders (not `pending`/`canceled`,
  and not once fully `refunded`).
- Refund amount is auto-calculated as **product value net of discount**
  (`unit_price × (1 − discount_rate) × qty`); shipping and tax are not refunded.
  A manual amount override is allowed for single-line refunds.
- Refunding every remaining unit flips the order to `refunded`; a partial one
  flips it to `partially_refunded`.
- Returned units are **restocked** (`products.inventory_qty += qty`).

### Order-to-cash state machine
```
              fulfill                 refund (partial|full)
 pending ───────────────▶ fulfilled ──────────▶ partially_refunded ──▶ refunded
    │  (deferred)          (recognized)              (adjusted)
    │
    ├── cancel ──▶ canceled   (releases reserved stock, voids payment)
    │
 paid ── fulfil ──▶ fulfilled
 paid ── cancel ──▶ canceled
```
Inventory is **reserved at order creation** and restored on cancel/refund.

---

## API reference

All responses are JSON. Base URL `http://localhost:8000/api`.

### Reads
| Method | Path | Description |
|---|---|---|
| GET | `/meta` | customers, products, channels, payment methods, promotions, segments, countries, statuses |
| GET | `/kpis` | headline KPIs (+ pending/canceled/refunded counts) |
| GET | `/timeseries?granularity=day\|week\|month` | gross/net/recognized/refunds trend |
| GET | `/revenue-by-category` | department → category breakdown |
| GET | `/revenue-by-channel` | channel breakdown |
| GET | `/revenue-by-payment` | payment-method breakdown |
| GET | `/revenue-by-region` | country → region breakdown |
| GET | `/top-products?limit=n` | best products by net revenue |
| GET | `/top-customers?limit=n` | best customers by net revenue |
| GET | `/orders?page=&page_size=&status=&channel=&search=&start=&end=` | paginated order list |
| GET | `/orders/{id}` | order detail: items, refunds, payments, revenue summary |
| GET | `/schema` | tables, columns, FKs, row counts (grouped by layer) |
| GET | `/sample-queries` | curated star/snowflake SQL |

Dashboard endpoints accept filters: `start`, `end`, `channel` (id),
`department`, `category`, `payment_method` (id), `segment`, `country`.

### Writes
| Method | Path | Body |
|---|---|---|
| POST | `/orders` | `{customer_id, channel_id, payment_method_id, promotion_id?, order_date, status, items:[{product_id, quantity, unit_price?}]}` |
| POST | `/orders/{id}/fulfill` | `{}` — settle payment + recognize |
| POST | `/orders/{id}/cancel` | `{}` — release stock + void payment |
| POST | `/orders/{id}/refund` | `{line_item_id?, quantity?, amount?, reason?, refund_date?}` — omit line/qty to refund all remaining |
| POST | `/refresh` | `{}` — rebuild dimensions + facts (ETL) |
| POST | `/query` | `{sql}` — read-only `SELECT`/`WITH`, max 500 rows |

---

## Frontend guide

- **Revenue Dashboard** — filter bar + KPI cards + trend chart
  (gross/net/recognized/refunds, day/week/month) + category/channel/payment/
  region breakdowns + top products & customers. Charts are hand-drawn SVG
  (no charting library, no CDN).
- **ERP Operations** — search/status/channel filter, paginated order table.
  Click any order to open the detail drawer: revenue summary, per-line
  net/recognized/refunded, and **Fulfill / Cancel / Refund** actions. Use
  **+ New Order** to simulate an order (live discount/tax/total preview) and
  watch revenue recognition update.
- **Schema & SQL Explorer** — table inventory grouped into facts, dimensions,
  OLTP and meta with row counts, columns, and FKs; **Preview 25 rows** per
  table. The SQL runner includes ready-made star/snowflake queries.

---

## Sample analytical queries

Monthly net vs recognized revenue:

```sql
SELECT printf('%04d-%02d', d.year, d.month) AS month,
       ROUND(SUM(f.net_amount - f.refunded_amount), 2) AS net_revenue,
       ROUND(SUM(f.recognized_amount), 2)              AS recognized_revenue,
       ROUND(SUM(f.deferred_amount), 2)                AS deferred_revenue
FROM fact_order_items f
JOIN dim_date d ON d.date_key = f.date_key
WHERE f.order_status <> 'canceled'
GROUP BY d.year, d.month
ORDER BY d.year, d.month;
```

Snowflake drill-down (department → category) with refund impact:

```sql
SELECT p.department, p.category,
       ROUND(SUM(f.net_amount - f.refunded_amount), 2) AS net_revenue,
       ROUND(SUM(f.refunded_amount), 2)                AS refunds
FROM fact_order_items f
JOIN dim_product p ON p.product_key = f.product_key
WHERE f.order_status <> 'canceled'
GROUP BY p.department, p.category
ORDER BY net_revenue DESC;
```

More are available in `/api/sample-queries` and the Explorer tab.

---

## Design notes & assumptions

- **Currency** is USD; tax is a flat 8% generated at order time and modeled as a
  pass-through liability (reported as `tax_amount`, never inside net/recognized
  revenue).
- **Shipping revenue** is folded into net/recognized revenue (it is a charge to
  the customer), but is not refunded by the refund flow.
- **Net Revenue includes pending orders** (gross-basis accrual), while
  **Recognized Revenue is settlement-aware** (pending is deferred). This is why
  Net Revenue can exceed Recognized Revenue; the gap is deferred revenue plus
  not-yet-refunded realized orders.
- **Canceled orders** are excluded from all revenue KPIs in the warehouse but
  remain visible in the ERP order list for audit.
- `fact_revenue_daily` is a pre-aggregated date × channel snapshot populated by
  the ETL; the API computes flexible slices directly from `fact_order_items`
  while the daily fact is available for fast/illustrative queries.
- The guard on `/api/query` blocks anything that is not a single `SELECT`/`WITH`
  and opens a `mode=ro` connection, so the explorer cannot mutate data.

---

## Verification

A quick end-to-end check of the revenue math (run after seeding):

```powershell
python -c "import sqlite3; c=sqlite3.connect('data/ecommerce.db'); print(c.execute('SELECT status, COUNT(*) FROM orders GROUP BY status').fetchall())"
```

The demo was exercised end-to-end: KPI math reconciles
(`net = gross − discounts + shipping − refunds`), recognized never goes
negative, refunds never exceed net, and the create → fulfill → partial refund →
full refund → cancel flows mutate inventory, payment state, and analytics
consistently.
```
