"""
database.py
-----------
SQLite connection management, schema bootstrap, and the ETL that rebuilds the
analytical star / snowflake layer from the operational ERP (OLTP) tables.

Revenue-recognition rules are centralised here (see ``RECOGNITION_SQL``) so the
API, the dashboard and the fact tables all agree on one definition.
"""

from __future__ import annotations

import datetime as _dt
import os
import sqlite3
from typing import Dict

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)
DB_PATH = os.path.join(PROJECT_ROOT, "data", "ecommerce.db")
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")


# --------------------------------------------------------------------------- #
# Connection / bootstrap
# --------------------------------------------------------------------------- #
def get_conn(db_path: str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: str = DB_PATH) -> None:
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = get_conn(db_path)
    try:
        with open(SCHEMA_PATH, "r", encoding="utf-8") as fh:
            conn.executescript(fh.read())
        conn.commit()
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Date dimension helper
# --------------------------------------------------------------------------- #
_MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
_WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
             "Saturday", "Sunday"]


def _date_key(d: _dt.date) -> int:
    return d.year * 10000 + d.month * 100 + d.day


def _date_rows(start: _dt.date, end: _dt.date):
    d = start
    while d <= end:
        yield (
            _date_key(d),
            d.isoformat(),
            d.year,
            (d.month - 1) // 3 + 1,
            d.month,
            _MONTHS[d.month - 1],
            d.day,
            d.weekday(),
            _WEEKDAYS[d.weekday()],
            1 if d.weekday() >= 5 else 0,
        )
        d += _dt.timedelta(days=1)


# --------------------------------------------------------------------------- #
# Revenue recognition
# --------------------------------------------------------------------------- #
# Recognized revenue:
#   * pending order  -> 0 (revenue is DEFERRED until cash is captured/fulfilled)
#   * canceled order -> 0 (never recognized)
#   * otherwise      -> net sales (gross - discounts + shipping) minus refunds
# Deferred revenue: pending orders' net sales (not yet recognized).
RECOGNITION_SQL = """
    CASE
        WHEN order_status = 'pending'  THEN 0.0
        WHEN order_status = 'canceled' THEN 0.0
        WHEN line_status  = 'canceled' THEN 0.0
        ELSE MAX(net_amount - refunded_amount, 0.0)
    END
"""

DEFERRED_SQL = """
    CASE WHEN order_status = 'pending' THEN net_amount ELSE 0.0 END
"""


# --------------------------------------------------------------------------- #
# ETL: rebuild the analytical layer
# --------------------------------------------------------------------------- #
def refresh_facts(conn: sqlite3.Connection) -> Dict[str, int]:
    """Rebuild every dimension + fact table from the OLTP source of truth."""
    cur = conn.cursor()

    # ---- date range that the warehouse must cover -------------------------
    row = cur.execute(
        """
        SELECT MIN(d) AS lo, MAX(d) AS hi FROM (
            SELECT MIN(order_date)  AS d FROM orders
            UNION ALL SELECT MAX(order_date)  FROM orders
            UNION ALL SELECT MIN(refund_date) FROM refunds
            UNION ALL SELECT MAX(refund_date) FROM refunds
        ) WHERE d IS NOT NULL
        """
    ).fetchone()
    if not row or not row["lo"]:
        # No data yet: nothing to build.
        conn.commit()
        return {"items": 0, "refunds": 0, "daily": 0}

    lo = _dt.date.fromisoformat(row["lo"])
    hi = _dt.date.fromisoformat(row["hi"])
    # Pad so month/quarter grouping always has full context in the current year.
    lo = min(lo, _dt.date(lo.year, 1, 1))
    hi = max(hi, _dt.date(hi.year, 12, 31))

    cur.execute("DELETE FROM fact_order_items")
    cur.execute("DELETE FROM fact_refunds")
    cur.execute("DELETE FROM fact_revenue_daily")

    # ---- dimensions -------------------------------------------------------
    cur.execute("DELETE FROM dim_date")
    cur.executemany(
        "INSERT INTO dim_date (date_key, full_date, year, quarter, month, "
        "month_name, day, day_of_week, weekday_name, is_weekend) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        _date_rows(lo, hi),
    )

    cur.execute("DELETE FROM dim_customer")
    cur.execute(
        """
        INSERT INTO dim_customer
            (customer_key, customer_id, name, segment, segment_tier,
             city, region, country)
        SELECT c.customer_id, c.customer_id, c.name, s.name, s.tier,
               ci.name, r.name, co.name
        FROM customers c
        JOIN segments s  ON s.segment_id = c.segment_id
        JOIN cities   ci ON ci.city_id = c.city_id
        JOIN regions  r  ON r.region_id = ci.region_id
        JOIN countries co ON co.country_id = r.country_id
        """
    )

    cur.execute("DELETE FROM dim_product")
    cur.execute(
        """
        INSERT INTO dim_product
            (product_key, product_id, sku, name, category, department, unit_price)
        SELECT p.product_id, p.product_id, p.sku, p.name,
               cat.name, d.name, p.unit_price
        FROM products p
        JOIN categories  cat ON cat.category_id = p.category_id
        JOIN departments d   ON d.department_id = cat.department_id
        """
    )

    cur.execute("DELETE FROM dim_channel")
    cur.execute(
        """
        INSERT INTO dim_channel (channel_key, channel_id, name, sales_motion)
        SELECT channel_id, channel_id, name,
               CASE WHEN name = 'Retail' THEN 'Physical' ELSE 'Digital' END
        FROM channels
        """
    )

    cur.execute("DELETE FROM dim_payment_method")
    cur.execute(
        """
        INSERT INTO dim_payment_method
            (payment_method_key, payment_method_id, name, type)
        SELECT payment_method_id, payment_method_id, name, type
        FROM payment_methods
        """
    )

    cur.execute("DELETE FROM dim_promotion")
    cur.execute(
        """
        INSERT INTO dim_promotion
            (promotion_key, promotion_id, code, name, discount_type,
             discount_value, is_campaign)
        SELECT promotion_id, promotion_id, code, name, discount_type,
               discount_value, 1
        FROM promotions
        """
    )

    # ---- FACT 1: fact_order_items (grain = order line) --------------------
    # Line gross = qty*price. Order-level discount / shipping / tax are
    # allocated pro-rata by line gross so the fact stays additive at line grain.
    cur.execute(
        f"""
        WITH linebase AS (
            SELECT
                oi.line_item_id, oi.order_id, oi.product_id, oi.quantity,
                oi.unit_price, oi.line_status, oi.refunded_amount,
                oi.discount_amount AS item_discount,
                oi.quantity * oi.unit_price AS line_gross,
                o.customer_id, o.channel_id, o.payment_method_id,
                o.promotion_id, o.order_date, o.status AS order_status,
                o.shipping_fee, o.tax_amount AS order_tax,
                o.discount_amount AS order_discount,
                SUM(oi.quantity * oi.unit_price) OVER (PARTITION BY oi.order_id)
                    AS order_gross
            FROM order_items oi
            JOIN orders o ON o.order_id = oi.order_id
        ),
        calc AS (
            SELECT lb.*,
                CASE WHEN order_gross > 0
                     THEN line_gross / order_gross ELSE 0.0 END AS w
            FROM linebase lb
        ),
        amounts AS (
            SELECT c.*,
                c.item_discount + c.order_discount * c.w AS discount_alloc,
                c.shipping_fee * c.w                      AS shipping_alloc,
                c.order_tax * c.w                         AS tax_alloc
            FROM calc c
        ),
        final AS (
            SELECT a.*,
                a.line_gross - a.discount_alloc + a.shipping_alloc AS net_amount
            FROM amounts a
        )
        INSERT INTO fact_order_items (
            order_id, line_item_id, date_key, customer_key, product_key,
            channel_key, payment_method_key, promotion_key, quantity,
            unit_price, gross_amount, discount_amount, shipping_amount,
            tax_amount, net_amount, refunded_amount, recognized_amount,
            deferred_amount, order_status, line_status)
        SELECT
            f.order_id, f.line_item_id,
            CAST(strftime('%Y%m%d', f.order_date) AS INTEGER),
            f.customer_id, f.product_id, f.channel_id, f.payment_method_id,
            f.promotion_id, f.quantity, f.unit_price,
            f.line_gross, f.discount_alloc, f.shipping_alloc, f.tax_alloc,
            f.net_amount, f.refunded_amount,
            {RECOGNITION_SQL}, {DEFERRED_SQL},
            f.order_status, f.line_status
        FROM final f
        """
    )

    # ---- FACT 2: fact_refunds (grain = refund event) ----------------------
    cur.execute(
        """
        INSERT INTO fact_refunds (
            refund_id, order_id, date_key, customer_key, product_key,
            channel_key, payment_method_key, refund_amount, reason)
        SELECT
            r.refund_id, r.order_id,
            CAST(strftime('%Y%m%d', r.refund_date) AS INTEGER),
            o.customer_id,
            oi.product_id,
            o.channel_id, o.payment_method_id,
            r.amount, r.reason
        FROM refunds r
        JOIN orders o       ON o.order_id = r.order_id
        LEFT JOIN order_items oi ON oi.line_item_id = r.line_item_id
        WHERE r.status = 'completed'
        """
    )

    # ---- FACT 3: fact_revenue_daily (date x channel snapshot) -------------
    cur.execute(
        """
        INSERT INTO fact_revenue_daily (
            date_key, channel_key, order_count, units_sold, gross_revenue,
            discount_total, shipping_total, tax_total, net_revenue,
            refund_total, recognized_revenue, deferred_revenue)
        SELECT
            date_key, channel_key,
            COUNT(DISTINCT order_id),
            SUM(quantity),
            SUM(gross_amount),
            SUM(discount_amount),
            SUM(shipping_amount),
            SUM(tax_amount),
            SUM(net_amount - refunded_amount),
            SUM(refunded_amount),
            SUM(recognized_amount),
            SUM(deferred_amount)
        FROM fact_order_items
        WHERE order_status <> 'canceled'
        GROUP BY date_key, channel_key
        """
    )

    counts = {
        "items": cur.execute("SELECT COUNT(*) FROM fact_order_items").fetchone()[0],
        "refunds": cur.execute("SELECT COUNT(*) FROM fact_refunds").fetchone()[0],
        "daily": cur.execute("SELECT COUNT(*) FROM fact_revenue_daily").fetchone()[0],
    }
    cur.execute(
        "INSERT INTO etl_runs (rows_items, rows_refunds, rows_daily) VALUES (?,?,?)",
        (counts["items"], counts["refunds"], counts["daily"]),
    )
    conn.commit()
    return counts


def ensure_ready(db_path: str = DB_PATH) -> None:
    """Create + seed the database on first run, then refresh facts."""
    if not os.path.exists(db_path):
        init_db(db_path)
        from seed import seed  # local import to avoid cycles
        seed(db_path)
    else:
        conn = get_conn(db_path)
        try:
            has_data = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] > 0
            has_facts = conn.execute(
                "SELECT COUNT(*) FROM fact_order_items"
            ).fetchone()[0] > 0
            if has_data and not has_facts:
                refresh_facts(conn)
        finally:
            conn.close()


if __name__ == "__main__":
    init_db()
    conn = get_conn()
    try:
        print("ETL:", refresh_facts(conn))
    finally:
        conn.close()
