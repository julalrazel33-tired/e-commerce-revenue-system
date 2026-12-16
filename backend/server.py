"""
server.py
---------
Zero-dependency HTTP API + static frontend host for the E-Commerce Revenue
System. Built on Python's standard library (http.server + sqlite3) so it runs
with `python backend/server.py` and nothing to install.

API surface (JSON):
  GET  /api/meta                     reference data for filters/forms
  GET  /api/kpis                     headline revenue KPIs (+ period over period)
  GET  /api/timeseries               revenue trend (day|week|month)
  GET  /api/revenue-by-category      snowflake department -> category
  GET  /api/revenue-by-channel
  GET  /api/revenue-by-payment
  GET  /api/revenue-by-region        snowflake country -> region
  GET  /api/top-products
  GET  /api/top-customers
  GET  /api/orders                   paginated / filtered order list
  GET  /api/orders/{id}              order detail (items, refunds, payments)
  POST /api/orders                   create order  (ERP order-to-cash)
  POST /api/orders/{id}/refund       partial / full refund
  POST /api/orders/{id}/cancel       cancel a pending or paid order
  POST /api/orders/{id}/fulfill      settle + fulfill
  POST /api/refresh                  rebuild analytical star/snowflake layer
  GET  /api/schema                   table list, columns, FKs, row counts
  GET  /api/sample-queries           curated star/snowflake SQL
  POST /api/query                    read-only SELECT explorer
"""

from __future__ import annotations

import datetime as _dt
import json
import mimetypes
import os
import re
import sqlite3
import sys
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from database import DB_PATH, ensure_ready, get_conn, refresh_facts  # noqa: E402

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.normpath(os.path.join(os.path.dirname(BASE_DIR), "frontend"))
TAX_RATE = 0.08
STATUSES = ("pending", "paid", "fulfilled", "partially_refunded",
            "refunded", "canceled")


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- #
# SQL building blocks
# --------------------------------------------------------------------------- #
FILTER_JOINS = """
    FROM fact_order_items f
    JOIN dim_date d            ON d.date_key = f.date_key
    JOIN dim_product p         ON p.product_key = f.product_key
    JOIN dim_channel ch        ON ch.channel_key = f.channel_key
    JOIN dim_payment_method pm ON pm.payment_method_key = f.payment_method_key
    JOIN dim_customer c        ON c.customer_key = f.customer_key
"""


def qget(qs, key, default=None):
    vals = qs.get(key)
    return vals[0] if vals else default


def _as_int(value, field):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ApiError(f"'{field}' must be an integer")


def fact_filters(qs):
    """Build (joins, where, args) for the fact-based analytical queries."""
    where = ["f.order_status <> 'canceled'"]
    args: list = []

    def add(col, key, cast=str):
        val = qget(qs, key)
        if val in (None, ""):
            return
        where.append(f"{col} = ?")
        args.append(cast(val) if cast is int else val)

    start, end = qget(qs, "start"), qget(qs, "end")
    if start:
        where.append("d.full_date >= ?"); args.append(start)
    if end:
        where.append("d.full_date <= ?"); args.append(end)
    add("ch.channel_id", "channel", int)
    add("p.category", "category")
    add("pm.payment_method_id", "payment_method", int)
    add("c.segment", "segment")
    add("p.department", "department")
    add("c.country", "country")
    return FILTER_JOINS, " WHERE " + " AND ".join(where), args


def rows(conn, sql, args=()):
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def one(conn, sql, args=()):
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row else None


# --------------------------------------------------------------------------- #
# Analytical endpoint implementations
# --------------------------------------------------------------------------- #
def api_kpis(conn, qs):
    joins, where, args = fact_filters(qs)
    m = one(conn, f"""
        SELECT
            COALESCE(SUM(f.gross_amount),0)                       AS gross_revenue,
            COALESCE(SUM(f.discount_amount),0)                    AS discounts,
            COALESCE(SUM(f.shipping_amount),0)                    AS shipping,
            COALESCE(SUM(f.tax_amount),0)                         AS tax,
            COALESCE(SUM(f.net_amount - f.refunded_amount),0)     AS net_revenue,
            COALESCE(SUM(f.refunded_amount),0)                    AS refunds,
            COALESCE(SUM(f.recognized_amount),0)                  AS recognized_revenue,
            COALESCE(SUM(f.deferred_amount),0)                    AS deferred_revenue,
            COALESCE(SUM(f.quantity),0)                           AS units_sold,
            COUNT(DISTINCT f.order_id)                            AS order_count
        {joins}{where}
    """, args)
    oc = m["order_count"] or 0
    m["aov"] = round(m["net_revenue"] / oc, 2) if oc else 0.0
    m["refund_rate"] = round(m["refunds"] / m["gross_revenue"] * 100, 2) if m["gross_revenue"] else 0.0

    # Operational counts straight from the ERP order header.
    owhere = ["1=1"]; oargs: list = []
    if qget(qs, "start"):
        owhere.append("o.order_date >= ?"); oargs.append(qget(qs, "start"))
    if qget(qs, "end"):
        owhere.append("o.order_date <= ?"); oargs.append(qget(qs, "end"))
    if qget(qs, "channel"):
        owhere.append("o.channel_id = ?"); oargs.append(_as_int(qget(qs, "channel"), "channel"))
    oc2 = one(conn, f"""
        SELECT COUNT(*) AS total,
            SUM(CASE WHEN status='pending'  THEN 1 ELSE 0 END) AS pending_orders,
            SUM(CASE WHEN status='canceled' THEN 1 ELSE 0 END) AS canceled_orders,
            SUM(CASE WHEN status IN ('refunded','partially_refunded')
                     THEN 1 ELSE 0 END) AS orders_with_refunds
        FROM orders o WHERE {' AND '.join(owhere)}
    """, oargs)
    # Date-filtered gross/recognized still include pending; expose counts.
    m.update({k: (oc2[k] or 0) if oc2 else 0 for k in
              ("total", "pending_orders", "canceled_orders", "orders_with_refunds")})
    m["currency"] = "USD"
    return m


def api_timeseries(conn, qs):
    joins, where, args = fact_filters(qs)
    gran = (qget(qs, "granularity") or "month").lower()
    if gran == "day":
        period = "d.full_date"
        group = "d.full_date"
        order = "d.full_date"
    elif gran == "week":
        period = "strftime('%Y-W%W', d.full_date)"
        group = period
        order = "MIN(d.full_date)"
    else:
        period = "printf('%04d-%02d', d.year, d.month)"
        group = "d.year, d.month"
        order = "d.year, d.month"
    data = rows(conn, f"""
        SELECT {period} AS period,
            ROUND(SUM(f.gross_amount),2)                    AS gross,
            ROUND(SUM(f.net_amount - f.refunded_amount),2)  AS net,
            ROUND(SUM(f.recognized_amount),2)               AS recognized,
            ROUND(SUM(f.refunded_amount),2)                 AS refunds,
            ROUND(SUM(f.deferred_amount),2)                 AS deferred,
            COUNT(DISTINCT f.order_id)                      AS orders
        {joins}{where}
        GROUP BY {group}
        ORDER BY {order}
    """, args)
    return {"granularity": gran, "data": data}


def api_by_category(conn, qs):
    joins, where, args = fact_filters(qs)
    return {"data": rows(conn, f"""
        SELECT p.department, p.category,
            ROUND(SUM(f.gross_amount),2)                    AS gross,
            ROUND(SUM(f.net_amount - f.refunded_amount),2)  AS net,
            ROUND(SUM(f.refunded_amount),2)                 AS refunds,
            ROUND(SUM(f.recognized_amount),2)               AS recognized,
            SUM(f.quantity)                                 AS units
        {joins}{where}
        GROUP BY p.department, p.category
        ORDER BY net DESC
    """, args)}


def api_by_channel(conn, qs):
    joins, where, args = fact_filters(qs)
    return {"data": rows(conn, f"""
        SELECT ch.name AS channel, ch.sales_motion,
            ROUND(SUM(f.gross_amount),2)                    AS gross,
            ROUND(SUM(f.net_amount - f.refunded_amount),2)  AS net,
            ROUND(SUM(f.refunded_amount),2)                 AS refunds,
            COUNT(DISTINCT f.order_id)                      AS orders
        {joins}{where}
        GROUP BY ch.name, ch.sales_motion
        ORDER BY net DESC
    """, args)}


def api_by_payment(conn, qs):
    joins, where, args = fact_filters(qs)
    return {"data": rows(conn, f"""
        SELECT pm.name AS payment_method, pm.type,
            ROUND(SUM(f.gross_amount),2)                    AS gross,
            ROUND(SUM(f.net_amount - f.refunded_amount),2)  AS net,
            ROUND(SUM(f.refunded_amount),2)                 AS refunds,
            COUNT(DISTINCT f.order_id)                      AS orders
        {joins}{where}
        GROUP BY pm.name, pm.type
        ORDER BY net DESC
    """, args)}


def api_by_region(conn, qs):
    joins, where, args = fact_filters(qs)
    return {"data": rows(conn, f"""
        SELECT c.country, c.region,
            ROUND(SUM(f.gross_amount),2)                    AS gross,
            ROUND(SUM(f.net_amount - f.refunded_amount),2)  AS net,
            ROUND(SUM(f.refunded_amount),2)                 AS refunds,
            COUNT(DISTINCT f.order_id)                      AS orders
        {joins}{where}
        GROUP BY c.country, c.region
        ORDER BY net DESC
    """, args)}


def api_top_products(conn, qs):
    joins, where, args = fact_filters(qs)
    limit = _as_int(qget(qs, "limit", 8), "limit")
    limit = max(1, min(limit, 50))
    return {"data": rows(conn, f"""
        SELECT p.name, p.sku, p.category, p.department,
            ROUND(SUM(f.gross_amount),2)                    AS gross,
            ROUND(SUM(f.net_amount - f.refunded_amount),2)  AS net,
            ROUND(SUM(f.refunded_amount),2)                 AS refunds,
            SUM(f.quantity)                                 AS units
        {joins}{where}
        GROUP BY p.product_key
        ORDER BY net DESC
        LIMIT {limit}
    """, args)}


def api_top_customers(conn, qs):
    joins, where, args = fact_filters(qs)
    limit = _as_int(qget(qs, "limit", 8), "limit")
    limit = max(1, min(limit, 50))
    return {"data": rows(conn, f"""
        SELECT c.name, c.segment, c.segment_tier, c.country,
            ROUND(SUM(f.net_amount - f.refunded_amount),2)  AS net,
            ROUND(SUM(f.refunded_amount),2)                 AS refunds,
            COUNT(DISTINCT f.order_id)                      AS orders
        {joins}{where}
        GROUP BY c.customer_key
        ORDER BY net DESC
        LIMIT {limit}
    """, args)}


def api_meta(conn, _qs):
    return {
        "channels": rows(conn, "SELECT channel_id, name FROM channels ORDER BY channel_id"),
        "payment_methods": rows(conn, "SELECT payment_method_id, name, type FROM payment_methods ORDER BY payment_method_id"),
        "categories": rows(conn, """
            SELECT c.category_id, c.name AS category, d.name AS department
            FROM categories c JOIN departments d ON d.department_id = c.department_id
            ORDER BY d.name, c.name"""),
        "segments": rows(conn, "SELECT DISTINCT name AS segment, tier FROM segments ORDER BY name, tier"),
        "countries": rows(conn, "SELECT country_id, name FROM countries ORDER BY name"),
        "promotions": rows(conn, """
            SELECT promotion_id, code, name, discount_type, discount_value,
                   start_date, end_date FROM promotions ORDER BY promotion_id"""),
        "customers": rows(conn, "SELECT customer_id, name, email FROM customers ORDER BY customer_id"),
        "products": rows(conn, """
            SELECT p.product_id, p.sku, p.name, p.unit_price, p.inventory_qty,
                   cat.name AS category
            FROM products p JOIN categories cat ON cat.category_id = p.category_id
            WHERE p.is_active = 1 ORDER BY p.name"""),
        "statuses": list(STATUSES),
    }


# --------------------------------------------------------------------------- #
# Order reading / writing
# --------------------------------------------------------------------------- #
def get_order_detail(conn, order_id):
    order = one(conn, """
        SELECT o.*, c.name AS customer_name, c.email AS customer_email,
               s.name AS segment, s.tier AS segment_tier,
               ch.name AS channel, pm.name AS payment_method,
               pr.code AS promo_code, pr.name AS promo_name
        FROM orders o
        JOIN customers c ON c.customer_id = o.customer_id
        JOIN segments s  ON s.segment_id = c.segment_id
        JOIN channels ch ON ch.channel_id = o.channel_id
        JOIN payment_methods pm ON pm.payment_method_id = o.payment_method_id
        LEFT JOIN promotions pr ON pr.promotion_id = o.promotion_id
        WHERE o.order_id = ?
    """, (order_id,))
    if not order:
        raise ApiError("Order not found", 404)

    items = rows(conn, """
        SELECT oi.line_item_id, oi.product_id, oi.quantity, oi.unit_price,
               oi.discount_amount, oi.tax_amount, oi.line_status,
               oi.refunded_qty, oi.refunded_amount,
               p.name AS product_name, p.sku, cat.name AS category,
               dpt.name AS department
        FROM order_items oi
        JOIN products p ON p.product_id = oi.product_id
        JOIN categories cat ON cat.category_id = p.category_id
        JOIN departments dpt ON dpt.department_id = cat.department_id
        WHERE oi.order_id = ?
        ORDER BY oi.line_item_id
    """, (order_id,))

    refunds = rows(conn, """
        SELECT r.refund_id, r.line_item_id, r.refund_date, r.amount, r.reason,
               r.status, p.name AS product_name
        FROM refunds r
        LEFT JOIN order_items oi ON oi.line_item_id = r.line_item_id
        LEFT JOIN products p ON p.product_id = oi.product_id
        WHERE r.order_id = ?
        ORDER BY r.refund_date, r.refund_id
    """, (order_id,))

    payments = rows(conn, """
        SELECT payment_id, paid_at, amount, method, state
        FROM payments WHERE order_id = ? ORDER BY payment_id
    """, (order_id,))

    order_gross = round(sum(i["quantity"] * i["unit_price"] for i in items), 2) or 0.0
    order_discount = order["discount_amount"] or 0.0
    shipping = order["shipping_fee"] or 0.0
    tax = order["tax_amount"] or 0.0
    refunded = round(sum(i["refunded_amount"] for i in items), 2)
    status = order["status"]

    for i in items:
        g = i["quantity"] * i["unit_price"]
        share = (g / order_gross) if order_gross else 0.0
        i["line_gross"] = round(g, 2)
        i["line_discount"] = round(order_discount * share, 2)
        i["line_shipping"] = round(shipping * share, 2)
        i["line_net"] = round(g - i["line_discount"] + i["line_shipping"], 2)
        if status in ("pending", "canceled") or i["line_status"] == "canceled":
            i["line_recognized"] = 0.0
        else:
            i["line_recognized"] = round(max(i["line_net"] - i["refunded_amount"], 0.0), 2)
        i["line_deferred"] = round(i["line_net"], 2) if status == "pending" else 0.0
        i["remaining_qty"] = i["quantity"] - i["refunded_qty"]

    net = round(order_gross - order_discount + shipping - refunded, 2)
    if status == "pending":
        recognized = 0.0
        deferred = round(order_gross - order_discount + shipping, 2)
    elif status == "canceled":
        recognized = 0.0
        deferred = 0.0
    else:
        recognized = round(max(order_gross - order_discount + shipping - refunded, 0.0), 2)
        deferred = 0.0

    order.update({
        "items": items,
        "refunds": refunds,
        "payments": payments,
        "summary": {
            "gross": round(order_gross, 2),
            "discount": round(order_discount, 2),
            "shipping": round(shipping, 2),
            "tax": round(tax, 2),
            "net": net,
            "refunded": refunded,
            "recognized": recognized,
            "deferred": deferred,
            "order_total": round(order_gross - order_discount + shipping + tax, 2),
        },
    })
    return order


def api_orders_list(conn, qs):
    page = max(1, _as_int(qget(qs, "page", 1), "page"))
    size = max(1, min(_as_int(qget(qs, "page_size", 15), "page_size"), 100))
    where = ["1=1"]; args: list = []

    status = qget(qs, "status")
    if status and status != "all":
        where.append("o.status = ?"); args.append(status)
    channel = qget(qs, "channel")
    if channel:
        where.append("o.channel_id = ?"); args.append(_as_int(channel, "channel"))
    search = qget(qs, "search")
    if search:
        where.append("(o.order_number LIKE ? OR c.name LIKE ? OR c.email LIKE ?)")
        like = f"%{search}%"; args += [like, like, like]
    start, end = qget(qs, "start"), qget(qs, "end")
    if start:
        where.append("o.order_date >= ?"); args.append(start)
    if end:
        where.append("o.order_date <= ?"); args.append(end)

    wsql = " WHERE " + " AND ".join(where)
    total = conn.execute(
        f"SELECT COUNT(*) FROM orders o JOIN customers c ON c.customer_id=o.customer_id {wsql}",
        args,
    ).fetchone()[0]

    data = rows(conn, f"""
        SELECT o.order_id, o.order_number, o.order_date, o.status,
               c.name AS customer_name, c.email AS customer_email,
               ch.name AS channel, pm.name AS payment_method,
               agg.gross, agg.discount, o.shipping_fee AS shipping,
               o.tax_amount AS tax, agg.refunded,
               agg.units, agg.items,
               ROUND(agg.gross - o.discount_amount + o.shipping_fee
                     - agg.refunded, 2) AS net,
               ROUND(agg.gross - o.discount_amount + o.shipping_fee
                     + o.tax_amount, 2) AS order_total
        FROM orders o
        JOIN customers c ON c.customer_id = o.customer_id
        JOIN channels ch ON ch.channel_id = o.channel_id
        JOIN payment_methods pm ON pm.payment_method_id = o.payment_method_id
        JOIN (
            SELECT order_id,
                   SUM(quantity * unit_price) AS gross,
                   SUM(discount_amount)       AS discount,
                   SUM(refunded_amount)       AS refunded,
                   SUM(quantity)              AS units,
                   COUNT(*)                   AS items
            FROM order_items GROUP BY order_id
        ) agg ON agg.order_id = o.order_id
        {wsql}
        ORDER BY o.order_date DESC, o.order_id DESC
        LIMIT ? OFFSET ?
    """, args + [size, (page - 1) * size])
    return {"data": data, "total": total, "page": page, "page_size": size,
            "pages": max(1, (total + size - 1) // size)}


def _promo_discount(promo, gross):
    if not promo:
        return 0.0
    if promo["discount_type"] == "percent":
        return round(gross * promo["discount_value"] / 100.0, 2)
    return round(min(gross, float(promo["discount_value"])), 2)


def api_create_order(conn, body):
    customer_id = _as_int(body.get("customer_id"), "customer_id")
    channel_id = _as_int(body.get("channel_id"), "channel_id")
    pm_id = _as_int(body.get("payment_method_id"), "payment_method_id")
    items = body.get("items") or []
    if not items:
        raise ApiError("At least one line item is required")

    if not conn.execute("SELECT 1 FROM customers WHERE customer_id=?",
                        (customer_id,)).fetchone():
        raise ApiError("Unknown customer_id")
    if not conn.execute("SELECT 1 FROM channels WHERE channel_id=?",
                        (channel_id,)).fetchone():
        raise ApiError("Unknown channel_id")
    if not conn.execute("SELECT 1 FROM payment_methods WHERE payment_method_id=?",
                        (pm_id,)).fetchone():
        raise ApiError("Unknown payment_method_id")

    promo = None
    promo_id = body.get("promotion_id")
    if promo_id not in (None, "", 0, "0"):
        promo = one(conn, "SELECT * FROM promotions WHERE promotion_id=?",
                    (_as_int(promo_id, "promotion_id"),))
        if not promo:
            raise ApiError("Unknown promotion_id")

    status = (body.get("status") or "pending").lower()
    if status not in ("pending", "paid", "fulfilled"):
        raise ApiError("status must be pending, paid or fulfilled")

    # Resolve products & validate stock.
    resolved = []
    gross = 0.0
    for raw in items:
        pid = _as_int(raw.get("product_id"), "product_id")
        qty = _as_int(raw.get("quantity"), "quantity")
        if qty <= 0:
            raise ApiError("quantity must be positive")
        prod = one(conn, "SELECT * FROM products WHERE product_id=?", (pid,))
        if not prod:
            raise ApiError(f"Unknown product_id {pid}")
        if prod["inventory_qty"] < qty:
            raise ApiError(
                f"Insufficient stock for {prod['name']} "
                f"(requested {qty}, available {prod['inventory_qty']})")
        unit_price = float(raw.get("unit_price") or prod["unit_price"])
        line_gross = qty * unit_price
        gross += line_gross
        resolved.append({**prod, "quantity": qty, "unit_price": unit_price,
                         "line_gross": line_gross})

    order_date = body.get("order_date") or _dt.date.today().isoformat()
    shipping = body.get("shipping_fee")
    if shipping is None:
        shipping = 0.0 if (gross >= 100 or channel_id == 3) else 9.0
    shipping = float(shipping)
    discount = _promo_discount(promo, gross)
    tax = body.get("tax_amount")
    tax = float(tax) if tax is not None else round(
        TAX_RATE * (gross - discount + shipping), 2)
    total = round(gross - discount + shipping + tax, 2)

    next_id = conn.execute("SELECT COALESCE(MAX(order_id),0)+1 FROM orders").fetchone()[0]
    year = order_date[:4]
    order_number = f"SO-{year}-{next_id:05d}"
    conn.execute("""
        INSERT INTO orders (order_id, order_number, customer_id, channel_id,
            payment_method_id, promotion_id, order_date, status, shipping_fee,
            tax_amount, discount_amount, notes)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
    """, (next_id, order_number, customer_id, channel_id, pm_id,
          promo["promotion_id"] if promo else None, order_date, status,
          shipping, tax, discount, body.get("notes")))

    line_status = "pending" if status == "pending" else "fulfilled"
    for r in resolved:
        conn.execute("""
            INSERT INTO order_items (order_id, product_id, quantity, unit_price,
                discount_amount, tax_amount, line_status)
            VALUES (?,?,?,?,?,?,?)
        """, (next_id, r["product_id"], r["quantity"], r["unit_price"],
              0.0, 0.0, line_status))
        # Reserve stock immediately (ERP reservation policy).
        conn.execute("UPDATE products SET inventory_qty = inventory_qty - ? "
                     "WHERE product_id = ?", (r["quantity"], r["product_id"]))

    pstate = "settled" if status in ("paid", "fulfilled") else "authorized"
    paid_at = _dt.datetime.now().isoformat(timespec="seconds") \
        if status in ("paid", "fulfilled") else None
    conn.execute("""
        INSERT INTO payments (order_id, paid_at, amount, method, state)
        VALUES (?,?,?,?,?)
    """, (next_id, paid_at, total,
          conn.execute("SELECT name FROM payment_methods WHERE payment_method_id=?",
                       (pm_id,)).fetchone()[0], pstate))

    conn.commit()
    refresh_facts(conn)
    return get_order_detail(conn, next_id)


def api_refund(conn, order_id, body):
    order = one(conn, "SELECT * FROM orders WHERE order_id=?", (order_id,))
    if not order:
        raise ApiError("Order not found", 404)
    if order["status"] in ("pending", "canceled"):
        raise ApiError("Only paid or fulfilled orders can be refunded")
    if order["status"] == "refunded":
        raise ApiError("Order is already fully refunded")

    items = rows(conn, "SELECT * FROM order_items WHERE order_id=?", (order_id,))
    total_qty = sum(i["quantity"] for i in items)
    order_gross = sum(i["quantity"] * i["unit_price"] for i in items) or 1.0
    discount_rate = (order["discount_amount"] or 0.0) / order_gross

    line_id = body.get("line_item_id")
    if line_id not in (None, "", 0, "0"):
        line_id = _as_int(line_id, "line_item_id")
        target = next((i for i in items if i["line_item_id"] == line_id), None)
        if not target:
            raise ApiError("line_item_id does not belong to this order")
        targets = [target]
    else:
        targets = [i for i in items if i["quantity"] - i["refunded_qty"] > 0]
        if not targets:
            raise ApiError("Nothing left to refund")

    reason = body.get("reason") or "Customer refund"
    refund_date = body.get("refund_date") or _dt.date.today().isoformat()
    custom_amount = body.get("amount")
    created = []

    for it in targets:
        remaining = it["quantity"] - it["refunded_qty"]
        qty = body.get("quantity")
        qty = remaining if qty in (None, "", 0, "0") else _as_int(qty, "quantity")
        if qty < 1 or qty > remaining:
            raise ApiError(f"Refund quantity must be between 1 and {remaining}")

        if custom_amount is not None and len(targets) == 1:
            amount = round(float(custom_amount), 2)
            if amount <= 0:
                raise ApiError("Refund amount must be positive")
        else:
            unit_net = it["unit_price"] * (1 - discount_rate)
            amount = round(unit_net * qty, 2)

        cur = conn.execute("""
            INSERT INTO refunds (order_id, line_item_id, refund_date, amount,
                reason, status) VALUES (?,?,?,?,?, 'completed')
        """, (order_id, it["line_item_id"], refund_date, amount, reason))
        created.append(cur.lastrowid)

        new_qty = it["refunded_qty"] + qty
        new_amt = round(it["refunded_amount"] + amount, 2)
        line_status = "refunded" if new_qty >= it["quantity"] else "partially_refunded"
        conn.execute("""
            UPDATE order_items SET refunded_qty=?, refunded_amount=?, line_status=?
            WHERE line_item_id=?
        """, (new_qty, new_amt, line_status, it["line_item_id"]))
        # returned goods go back to stock
        conn.execute("UPDATE products SET inventory_qty = inventory_qty + ? "
                     "WHERE product_id = ?", (qty, it["product_id"]))

    items = rows(conn, "SELECT * FROM order_items WHERE order_id=?", (order_id,))
    total_ref = sum(i["refunded_qty"] for i in items)
    if total_ref >= total_qty:
        new_status = "refunded"
    elif total_ref > 0:
        new_status = "partially_refunded"
    else:
        new_status = order["status"]
    conn.execute("UPDATE orders SET status=?, updated_at=datetime('now') "
                 "WHERE order_id=?", (new_status, order_id))
    conn.commit()
    refresh_facts(conn)
    detail = get_order_detail(conn, order_id)
    detail["refund_ids"] = created
    return detail


def api_cancel(conn, order_id):
    order = one(conn, "SELECT * FROM orders WHERE order_id=?", (order_id,))
    if not order:
        raise ApiError("Order not found", 404)
    if order["status"] in ("fulfilled", "partially_refunded", "refunded"):
        raise ApiError("Fulfilled or refunded orders cannot be canceled")
    if order["status"] == "canceled":
        raise ApiError("Order is already canceled")
    refunded = conn.execute(
        "SELECT COALESCE(SUM(refunded_qty),0) FROM order_items WHERE order_id=?",
        (order_id,)).fetchone()[0]
    if refunded > 0:
        raise ApiError("Orders with refunds cannot be canceled")

    items = rows(conn, "SELECT * FROM order_items WHERE order_id=?", (order_id,))
    for it in items:
        conn.execute("UPDATE products SET inventory_qty = inventory_qty + ? "
                     "WHERE product_id=?", (it["quantity"], it["product_id"]))
    conn.execute("UPDATE order_items SET line_status='canceled' WHERE order_id=?",
                 (order_id,))
    conn.execute("UPDATE orders SET status='canceled', updated_at=datetime('now') "
                 "WHERE order_id=?", (order_id,))
    conn.execute("UPDATE payments SET state='voided', paid_at=NULL WHERE order_id=?",
                 (order_id,))
    conn.commit()
    refresh_facts(conn)
    return get_order_detail(conn, order_id)


def api_fulfill(conn, order_id):
    order = one(conn, "SELECT * FROM orders WHERE order_id=?", (order_id,))
    if not order:
        raise ApiError("Order not found", 404)
    if order["status"] not in ("pending", "paid"):
        raise ApiError("Only pending or paid orders can be fulfilled")
    conn.execute("UPDATE orders SET status='fulfilled', updated_at=datetime('now') "
                 "WHERE order_id=?", (order_id,))
    conn.execute("UPDATE order_items SET line_status='fulfilled' "
                 "WHERE order_id=? AND line_status IN ('pending')", (order_id,))
    conn.execute("""
        UPDATE payments SET state='settled',
            paid_at=COALESCE(paid_at, datetime('now'))
        WHERE order_id=? AND state IN ('authorized','captured')
    """, (order_id,))
    conn.commit()
    refresh_facts(conn)
    return get_order_detail(conn, order_id)


# --------------------------------------------------------------------------- #
# Schema / query explorer
# --------------------------------------------------------------------------- #
def api_schema(conn, _qs):
    tables = rows(conn, """
        SELECT name, type FROM sqlite_master
        WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'
        ORDER BY name
    """)
    out = []
    for t in tables:
        name = t["name"]
        cols = rows(conn, f'PRAGMA table_info("{name}")')
        fks = rows(conn, f'PRAGMA foreign_key_list("{name}")')
        idx = rows(conn, f'PRAGMA index_list("{name}")')
        count = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
        out.append({
            "name": name,
            "type": t["type"],
            "row_count": count,
            "columns": [{"name": c["name"], "type": c["type"],
                         "pk": bool(c["pk"]), "notnull": bool(c["notnull"])} for c in cols],
            "foreign_keys": [{"from": f["from"], "table": f["table"],
                              "to": f["to"]} for f in fks],
            "index_count": len(idx),
        })
    # classify into layers for the UI
    oltp = {"departments", "categories", "products", "countries", "regions",
            "cities", "segments", "customers", "channels", "payment_methods",
            "promotions", "orders", "order_items", "payments", "refunds"}
    dims = {t["name"] for t in out if t["name"].startswith("dim_")}
    facts = {t["name"] for t in out if t["name"].startswith("fact_")}
    for t in out:
        if t["name"] in facts:
            t["layer"] = "fact"
        elif t["name"] in dims:
            t["layer"] = "dimension"
        elif t["name"] in oltp:
            t["layer"] = "OLTP"
        else:
            t["layer"] = "meta"
    out.sort(key=lambda x: ({"dimension": 0, "fact": 1, "OLTP": 2, "meta": 3}[x["layer"]],
                            x["name"]))
    return {"tables": out,
            "summary": {"tables": len(out),
                        "fact_tables": len(facts),
                        "dimension_tables": len(dims)}}


SAMPLE_QUERIES = [
    {
        "title": "Monthly net vs recognized revenue",
        "sql": """-- Star schema: aggregate the line-item fact by dim_date
SELECT printf('%04d-%02d', d.year, d.month) AS month,
       ROUND(SUM(f.gross_amount), 2)                    AS gross_revenue,
       ROUND(SUM(f.net_amount - f.refunded_amount), 2)  AS net_revenue,
       ROUND(SUM(f.recognized_amount), 2)               AS recognized_revenue,
       ROUND(SUM(f.deferred_amount), 2)                 AS deferred_revenue
FROM fact_order_items f
JOIN dim_date d ON d.date_key = f.date_key
WHERE f.order_status <> 'canceled'
GROUP BY d.year, d.month
ORDER BY d.year, d.month;"""
    },
    {
        "title": "Revenue by department and category (snowflake)",
        "sql": """-- dim_product carries the department->category hierarchy
SELECT p.department, p.category,
       ROUND(SUM(f.net_amount - f.refunded_amount), 2) AS net_revenue,
       ROUND(SUM(f.refunded_amount), 2)                AS refunds
FROM fact_order_items f
JOIN dim_product p ON p.product_key = f.product_key
WHERE f.order_status <> 'canceled'
GROUP BY p.department, p.category
ORDER BY net_revenue DESC;"""
    },
    {
        "title": "Refund impact by channel",
        "sql": """SELECT ch.name AS channel,
       ROUND(SUM(f.refunded_amount), 2)                     AS refunds,
       ROUND(SUM(f.refunded_amount) / SUM(f.gross_amount) * 100, 2) AS refund_rate_pct
FROM fact_order_items f
JOIN dim_channel ch ON ch.channel_key = f.channel_key
WHERE f.order_status <> 'canceled'
GROUP BY ch.name
ORDER BY refunds DESC;"""
    },
    {
        "title": "Sales by country / region (snowflake customer)",
        "sql": """SELECT c.country, c.region,
       COUNT(DISTINCT f.order_id) AS orders,
       ROUND(SUM(f.net_amount - f.refunded_amount), 2) AS net_revenue
FROM fact_order_items f
JOIN dim_customer c ON c.customer_key = f.customer_key
WHERE f.order_status <> 'canceled'
GROUP BY c.country, c.region
ORDER BY net_revenue DESC;"""
    },
    {
        "title": "Top 10 products by net revenue",
        "sql": """SELECT p.name, p.category,
       SUM(f.quantity) AS units,
       ROUND(SUM(f.net_amount - f.refunded_amount), 2) AS net_revenue
FROM fact_order_items f
JOIN dim_product p ON p.product_key = f.product_key
WHERE f.order_status <> 'canceled'
GROUP BY p.product_key
ORDER BY net_revenue DESC
LIMIT 10;"""
    },
    {
        "title": "Daily pre-aggregated fact snapshot",
        "sql": """SELECT d.full_date, ch.name AS channel,
       fr.order_count, fr.units_sold,
       ROUND(fr.recognized_revenue, 2) AS recognized_revenue
FROM fact_revenue_daily fr
JOIN dim_date d ON d.date_key = fr.date_key
JOIN dim_channel ch ON ch.channel_key = fr.channel_key
ORDER BY d.full_date DESC, recognized_revenue DESC
LIMIT 25;"""
    },
    {
        "title": "Order-to-cash funnel by status",
        "sql": """SELECT status, COUNT(*) AS orders,
       ROUND(SUM(shipping_fee + tax_amount), 2) AS fees_and_tax
FROM orders
GROUP BY status
ORDER BY orders DESC;"""
    },
]


def api_sample_queries(_conn, _qs):
    return {"queries": SAMPLE_QUERIES}


def _assert_select_only(sql: str) -> None:
    stripped = sql.strip().rstrip(";")
    if ";" in stripped:
        raise ApiError("Only a single statement is allowed")
    # strip leading line/block comments
    cleaned = re.sub(r"(--[^\n]*\n)|(/\*.*?\*/)", "", stripped,
                     flags=re.S).strip().lower()
    if not (cleaned.startswith("select") or cleaned.startswith("with")):
        raise ApiError("Only read-only SELECT / WITH queries are allowed")


def api_query(_conn, body):
    sql = (body.get("sql") or "").strip()
    if not sql:
        raise ApiError("sql is required")
    _assert_select_only(sql)
    ro = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    ro.row_factory = sqlite3.Row
    try:
        cur = ro.execute(sql)
        fetched = cur.fetchmany(500)
        columns = [d[0] for d in cur.description] if cur.description else []
        data = [[r[c] for c in columns] for r in fetched]
        return {"columns": columns, "rows": data, "row_count": len(data),
                "truncated": len(data) == 500}
    except sqlite3.Error as exc:
        raise ApiError(f"SQL error: {exc}")
    finally:
        ro.close()


def api_refresh(conn, _qs):
    counts = refresh_facts(conn)
    return {"ok": True, **counts}


# --------------------------------------------------------------------------- #
# HTTP handler
# --------------------------------------------------------------------------- #
class Handler(BaseHTTPRequestHandler):
    server_version = "EcomRevenue/1.0"

    # -- helpers --------------------------------------------------------
    def _send(self, status, body: bytes, ctype):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, obj, status=200):
        body = json.dumps(obj, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def read_json(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw or b"{}")
        except json.JSONDecodeError as exc:
            raise ApiError(f"Invalid JSON body: {exc}")

    def serve_static(self, path):
        rel = urllib.parse.unquote(path).lstrip("/") or "index.html"
        full = os.path.normpath(os.path.join(FRONTEND_DIR, rel))
        if not full.startswith(FRONTEND_DIR):
            self._send(403, b"Forbidden", "text/plain")
            return
        if not os.path.isfile(full):
            self._send(404, b"Not found", "text/plain")
            return
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as fh:
            self._send(200, fh.read(), ctype)

    # -- dispatch -------------------------------------------------------
    def _handle(self, method):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if not path.startswith("/api/"):
            if method == "GET":
                self.serve_static(path)
            else:
                self._send(405, b"Method not allowed", "text/plain")
            return

        qs = urllib.parse.parse_qs(parsed.query)
        conn = get_conn()
        try:
            result, status = self._route(method, path, qs, conn)
        except ApiError as exc:
            result, status = {"error": str(exc)}, exc.status
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            result, status = {"error": f"Internal error: {exc}"}, 500
        finally:
            conn.close()
        self.send_json(result, status)

    def _route(self, method, path, qs, conn):
        # ---- GET ----
        if method == "GET":
            simple = {
                "/api/meta": api_meta,
                "/api/kpis": api_kpis,
                "/api/timeseries": api_timeseries,
                "/api/revenue-by-category": api_by_category,
                "/api/revenue-by-channel": api_by_channel,
                "/api/revenue-by-payment": api_by_payment,
                "/api/revenue-by-region": api_by_region,
                "/api/top-products": api_top_products,
                "/api/top-customers": api_top_customers,
                "/api/orders": api_orders_list,
                "/api/schema": api_schema,
                "/api/sample-queries": api_sample_queries,
            }
            if path in simple:
                return simple[path](conn, qs), 200
            m = re.fullmatch(r"/api/orders/(\d+)", path)
            if m:
                return get_order_detail(conn, int(m.group(1))), 200
            raise ApiError("Not found", 404)

        # ---- POST ----
        if method == "POST":
            body = self.read_json()
            if path == "/api/orders":
                return api_create_order(conn, body), 201
            if path == "/api/query":
                return api_query(conn, body), 200
            if path == "/api/refresh":
                return api_refresh(conn, qs), 200
            m = re.fullmatch(r"/api/orders/(\d+)/refund", path)
            if m:
                return api_refund(conn, int(m.group(1)), body), 200
            m = re.fullmatch(r"/api/orders/(\d+)/cancel", path)
            if m:
                return api_cancel(conn, int(m.group(1))), 200
            m = re.fullmatch(r"/api/orders/(\d+)/fulfill", path)
            if m:
                return api_fulfill(conn, int(m.group(1))), 200
            raise ApiError("Not found", 404)

        raise ApiError("Method not allowed", 405)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_HEAD(self):
        self._handle("GET")

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))


def main():
    ensure_ready()
    port = int(os.environ.get("PORT", 8000))
    httpd = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print("=" * 64)
    print(" E-Commerce Revenue System")
    print(f" Dashboard :  http://localhost:{port}/")
    print(f" API base  :  http://localhost:{port}/api")
    print(f" Database  :  {DB_PATH}")
    print(" Ctrl+C to stop")
    print("=" * 64)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        httpd.shutdown()


if __name__ == "__main__":
    main()
