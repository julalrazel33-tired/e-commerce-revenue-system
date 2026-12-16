-- ============================================================================
--  E-Commerce Revenue System - SQLite DDL
--  Two layers:
--    (A) OLTP / ERP Order-to-Cash operational tables (normalized, enforced FKs)
--    (B) Analytical STAR / SNOWFLAKE schema (conformed dims + fact tables)
--  The analytical layer is rebuilt from the OLTP layer by the ETL
--  ("refresh_facts") implemented in backend/database.py.
-- ============================================================================

PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

-- ============================================================================
--  (A) OLTP / ERP LAYER
-- ============================================================================

-- Snowflake sub-dimensions: department -> category -> product
CREATE TABLE IF NOT EXISTS departments (
    department_id   INTEGER PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    description     TEXT
);

CREATE TABLE IF NOT EXISTS categories (
    category_id     INTEGER PRIMARY KEY,
    department_id   INTEGER NOT NULL REFERENCES departments(department_id),
    name            TEXT NOT NULL,
    UNIQUE (department_id, name)
);

CREATE TABLE IF NOT EXISTS products (
    product_id      INTEGER PRIMARY KEY,
    sku             TEXT NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    category_id     INTEGER NOT NULL REFERENCES categories(category_id),
    unit_price      REAL NOT NULL CHECK (unit_price >= 0),
    unit_cost       REAL NOT NULL CHECK (unit_cost >= 0),
    inventory_qty   INTEGER NOT NULL DEFAULT 0 CHECK (inventory_qty >= 0),
    is_active       INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1))
);

-- Snowflake sub-dimensions: country -> region -> city -> customer segment
CREATE TABLE IF NOT EXISTS countries (
    country_id      INTEGER PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS regions (
    region_id       INTEGER PRIMARY KEY,
    country_id      INTEGER NOT NULL REFERENCES countries(country_id),
    name            TEXT NOT NULL,
    UNIQUE (country_id, name)
);

CREATE TABLE IF NOT EXISTS cities (
    city_id         INTEGER PRIMARY KEY,
    region_id       INTEGER NOT NULL REFERENCES regions(region_id),
    name            TEXT NOT NULL,
    UNIQUE (region_id, name)
);

CREATE TABLE IF NOT EXISTS segments (
    segment_id      INTEGER PRIMARY KEY,
    name            TEXT NOT NULL,                 -- e.g. Consumer, SMB, Enterprise
    tier            TEXT NOT NULL,                 -- e.g. Bronze, Silver, Gold
    UNIQUE (name, tier)
);

CREATE TABLE IF NOT EXISTS customers (
    customer_id     INTEGER PRIMARY KEY,
    name            TEXT NOT NULL,
    email           TEXT NOT NULL UNIQUE,
    segment_id      INTEGER NOT NULL REFERENCES segments(segment_id),
    city_id         INTEGER NOT NULL REFERENCES cities(city_id),
    signup_date     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS channels (
    channel_id      INTEGER PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE           -- Web, Mobile App, Marketplace, Retail
);

CREATE TABLE IF NOT EXISTS payment_methods (
    payment_method_id INTEGER PRIMARY KEY,
    name              TEXT NOT NULL UNIQUE,        -- Credit Card, PayPal, Bank Transfer, Gift Card
    type              TEXT NOT NULL                -- card / wallet / transfer / voucher
);

CREATE TABLE IF NOT EXISTS promotions (
    promotion_id    INTEGER PRIMARY KEY,
    code            TEXT NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    discount_type   TEXT NOT NULL CHECK (discount_type IN ('percent','fixed')),
    discount_value  REAL NOT NULL CHECK (discount_value >= 0),
    start_date      TEXT NOT NULL,
    end_date        TEXT NOT NULL
);

-- ERP order header. Monetary columns are stored in the order currency (USD).
CREATE TABLE IF NOT EXISTS orders (
    order_id        INTEGER PRIMARY KEY,
    order_number    TEXT NOT NULL UNIQUE,
    customer_id     INTEGER NOT NULL REFERENCES customers(customer_id),
    channel_id      INTEGER NOT NULL REFERENCES channels(channel_id),
    payment_method_id INTEGER NOT NULL REFERENCES payment_methods(payment_method_id),
    promotion_id    INTEGER REFERENCES promotions(promotion_id),
    order_date      TEXT NOT NULL,                 -- YYYY-MM-DD
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','paid','fulfilled',
                                      'partially_refunded','refunded','canceled')),
    shipping_fee    REAL NOT NULL DEFAULT 0 CHECK (shipping_fee >= 0),
    tax_amount      REAL NOT NULL DEFAULT 0 CHECK (tax_amount >= 0),
    discount_amount REAL NOT NULL DEFAULT 0 CHECK (discount_amount >= 0),
    notes           TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ERP order line items (grain of the primary fact table).
CREATE TABLE IF NOT EXISTS order_items (
    line_item_id    INTEGER PRIMARY KEY,
    order_id        INTEGER NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    product_id      INTEGER NOT NULL REFERENCES products(product_id),
    quantity        INTEGER NOT NULL CHECK (quantity > 0),
    unit_price      REAL NOT NULL CHECK (unit_price >= 0),
    discount_amount REAL NOT NULL DEFAULT 0 CHECK (discount_amount >= 0),
    tax_amount      REAL NOT NULL DEFAULT 0 CHECK (tax_amount >= 0),
    line_status     TEXT NOT NULL DEFAULT 'pending'
                    CHECK (line_status IN ('pending','fulfilled',
                                           'partially_refunded','refunded','canceled')),
    refunded_qty    INTEGER NOT NULL DEFAULT 0 CHECK (refunded_qty >= 0),
    refunded_amount REAL NOT NULL DEFAULT 0 CHECK (refunded_amount >= 0),
    CHECK (refunded_qty <= quantity)
);

CREATE TABLE IF NOT EXISTS payments (
    payment_id      INTEGER PRIMARY KEY,
    order_id        INTEGER NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    paid_at         TEXT,
    amount          REAL NOT NULL CHECK (amount >= 0),
    method          TEXT NOT NULL,
    state           TEXT NOT NULL DEFAULT 'authorized'
                    CHECK (state IN ('authorized','captured','settled','failed','voided'))
);

-- A refund/return. May target a whole order or a specific line item.
CREATE TABLE IF NOT EXISTS refunds (
    refund_id       INTEGER PRIMARY KEY,
    order_id        INTEGER NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    line_item_id    INTEGER REFERENCES order_items(line_item_id),
    refund_date     TEXT NOT NULL,
    amount          REAL NOT NULL CHECK (amount > 0),
    reason          TEXT,
    status          TEXT NOT NULL DEFAULT 'completed'
                    CHECK (status IN ('pending','completed','rejected'))
);

-- Indexes for the operational read paths.
CREATE INDEX IF NOT EXISTS idx_orders_customer  ON orders(customer_id);
CREATE INDEX IF NOT EXISTS idx_orders_date      ON orders(order_date);
CREATE INDEX IF NOT EXISTS idx_orders_status    ON orders(status);
CREATE INDEX IF NOT EXISTS idx_items_order      ON order_items(order_id);
CREATE INDEX IF NOT EXISTS idx_items_product    ON order_items(product_id);
CREATE INDEX IF NOT EXISTS idx_refunds_order    ON refunds(order_id);
CREATE INDEX IF NOT EXISTS idx_refunds_date     ON refunds(refund_date);

-- ============================================================================
--  (B) ANALYTICAL STAR / SNOWFLAKE LAYER
--  Conformed dimensions (dim_date, dim_customer, dim_product, dim_channel,
--  dim_payment_method, dim_promotion) surrounded by fact tables. The
--  customer/product dimensions are denormalized "snowflaked" projections of
--  the deeper OLTP hierarchies (region->country, category->department, ...)
--  so BI queries stay single-join while the operational source keeps 3NF.
-- ============================================================================

CREATE TABLE IF NOT EXISTS dim_date (
    date_key        INTEGER PRIMARY KEY,           -- YYYYMMDD surrogate
    full_date       TEXT NOT NULL UNIQUE,
    year            INTEGER NOT NULL,
    quarter         INTEGER NOT NULL,
    month           INTEGER NOT NULL,
    month_name      TEXT NOT NULL,
    day             INTEGER NOT NULL,
    day_of_week     INTEGER NOT NULL,              -- 0 = Monday
    weekday_name    TEXT NOT NULL,
    is_weekend      INTEGER NOT NULL CHECK (is_weekend IN (0,1))
);

CREATE TABLE IF NOT EXISTS dim_customer (
    customer_key    INTEGER PRIMARY KEY,
    customer_id     INTEGER NOT NULL UNIQUE,       -- natural key -> OLTP
    name            TEXT NOT NULL,
    segment         TEXT NOT NULL,
    segment_tier    TEXT NOT NULL,
    city            TEXT NOT NULL,
    region          TEXT NOT NULL,
    country         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_product (
    product_key     INTEGER PRIMARY KEY,
    product_id      INTEGER NOT NULL UNIQUE,       -- natural key -> OLTP
    sku             TEXT NOT NULL,
    name            TEXT NOT NULL,
    category        TEXT NOT NULL,
    department      TEXT NOT NULL,
    unit_price      REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_channel (
    channel_key     INTEGER PRIMARY KEY,
    channel_id      INTEGER NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    sales_motion    TEXT NOT NULL                  -- e.g. Digital / Physical
);

CREATE TABLE IF NOT EXISTS dim_payment_method (
    payment_method_key INTEGER PRIMARY KEY,
    payment_method_id  INTEGER NOT NULL UNIQUE,
    name               TEXT NOT NULL,
    type               TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_promotion (
    promotion_key   INTEGER PRIMARY KEY,
    promotion_id    INTEGER NOT NULL UNIQUE,
    code            TEXT NOT NULL,
    name            TEXT NOT NULL,
    discount_type   TEXT NOT NULL,
    discount_value  REAL NOT NULL,
    is_campaign     INTEGER NOT NULL DEFAULT 1
);

-- FACT 1: grain = one order line item. All revenue measures live here.
CREATE TABLE IF NOT EXISTS fact_order_items (
    fact_item_id      INTEGER PRIMARY KEY,
    order_id          INTEGER NOT NULL,
    line_item_id      INTEGER NOT NULL UNIQUE,
    date_key          INTEGER NOT NULL REFERENCES dim_date(date_key),
    customer_key      INTEGER NOT NULL REFERENCES dim_customer(customer_key),
    product_key       INTEGER NOT NULL REFERENCES dim_product(product_key),
    channel_key       INTEGER NOT NULL REFERENCES dim_channel(channel_key),
    payment_method_key INTEGER NOT NULL REFERENCES dim_payment_method(payment_method_key),
    promotion_key     INTEGER REFERENCES dim_promotion(promotion_key),
    quantity          INTEGER NOT NULL,
    unit_price        REAL NOT NULL,
    gross_amount      REAL NOT NULL,               -- qty * unit_price (product revenue)
    discount_amount   REAL NOT NULL,               -- allocated line discount
    shipping_amount   REAL NOT NULL,               -- allocated shipping revenue
    tax_amount        REAL NOT NULL,               -- allocated sales tax (liability)
    net_amount        REAL NOT NULL,               -- gross - discount + shipping
    refunded_amount   REAL NOT NULL,               -- sum of completed refunds
    recognized_amount REAL NOT NULL,               -- recognized revenue per rules
    deferred_amount   REAL NOT NULL,               -- not-yet-recognized revenue
    order_status      TEXT NOT NULL,
    line_status       TEXT NOT NULL
);

-- FACT 2: grain = one refund event.
CREATE TABLE IF NOT EXISTS fact_refunds (
    fact_refund_id  INTEGER PRIMARY KEY,
    refund_id       INTEGER NOT NULL UNIQUE,
    order_id        INTEGER NOT NULL,
    date_key        INTEGER NOT NULL REFERENCES dim_date(date_key),
    customer_key    INTEGER NOT NULL REFERENCES dim_customer(customer_key),
    product_key     INTEGER REFERENCES dim_product(product_key),
    channel_key     INTEGER NOT NULL REFERENCES dim_channel(channel_key),
    payment_method_key INTEGER NOT NULL REFERENCES dim_payment_method(payment_method_key),
    refund_amount   REAL NOT NULL,
    reason          TEXT
);

-- FACT 3: pre-aggregated daily snapshot (date x channel) for fast dashboards.
CREATE TABLE IF NOT EXISTS fact_revenue_daily (
    date_key          INTEGER NOT NULL REFERENCES dim_date(date_key),
    channel_key       INTEGER NOT NULL REFERENCES dim_channel(channel_key),
    order_count       INTEGER NOT NULL,
    units_sold        INTEGER NOT NULL,
    gross_revenue     REAL NOT NULL,
    discount_total    REAL NOT NULL,
    shipping_total    REAL NOT NULL,
    tax_total         REAL NOT NULL,
    net_revenue       REAL NOT NULL,
    refund_total      REAL NOT NULL,
    recognized_revenue REAL NOT NULL,
    deferred_revenue  REAL NOT NULL,
    PRIMARY KEY (date_key, channel_key)
);

CREATE INDEX IF NOT EXISTS idx_fact_items_date     ON fact_order_items(date_key);
CREATE INDEX IF NOT EXISTS idx_fact_items_customer ON fact_order_items(customer_key);
CREATE INDEX IF NOT EXISTS idx_fact_items_product  ON fact_order_items(product_key);
CREATE INDEX IF NOT EXISTS idx_fact_items_channel  ON fact_order_items(channel_key);
CREATE INDEX IF NOT EXISTS idx_fact_refunds_date   ON fact_refunds(date_key);
CREATE INDEX IF NOT EXISTS idx_fact_daily_date     ON fact_revenue_daily(date_key);

-- Bookkeeping for ETL runs.
CREATE TABLE IF NOT EXISTS etl_runs (
    run_id          INTEGER PRIMARY KEY,
    run_at          TEXT NOT NULL DEFAULT (datetime('now')),
    rows_items      INTEGER NOT NULL,
    rows_refunds    INTEGER NOT NULL,
    rows_daily      INTEGER NOT NULL
);
