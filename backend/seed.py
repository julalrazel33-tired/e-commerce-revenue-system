"""
seed.py
-------
Deterministic, realistic sample data for the E-Commerce Revenue System.

Covers 12 months (2025) across 5 departments / 13 categories / 36 products,
140 customers across 6 countries, 4 sales channels, 4 payment methods and 8
promotions. ~15% of realized orders carry partial/full refunds and a small
number of orders are pending or canceled so every revenue state is represented.

Run directly:  python backend/seed.py
"""

from __future__ import annotations

import datetime as _dt
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from database import DB_PATH, get_conn, init_db, refresh_facts  # noqa: E402

START = _dt.date(2025, 1, 1)
END = _dt.date(2025, 12, 31)
TAX_RATE = 0.08


# --------------------------------------------------------------------------- #
# Reference data
# --------------------------------------------------------------------------- #
DEPARTMENTS = [
    (1, "Electronics", "Devices & accessories"),
    (2, "Home & Living", "Furniture, kitchen & decor"),
    (3, "Apparel", "Clothing & fashion"),
    (4, "Sports & Outdoors", "Fitness and outdoor gear"),
    (5, "Computing Accessories", "Peripherals & storage"),
]

CATEGORIES = [
    (1, 1, "Phones"), (2, 1, "Laptops"), (3, 1, "Audio"), (4, 1, "Wearables"),
    (5, 2, "Kitchen"), (6, 2, "Furniture"), (7, 2, "Decor"),
    (8, 3, "Mens"), (9, 3, "Womens"),
    (10, 4, "Fitness"), (11, 4, "Outdoors"),
    (12, 5, "Peripherals"), (13, 5, "Storage"),
]

# (sku, name, category_id, price, cost)
PRODUCTS = [
    ("EL-PH-01", "Aurora X1", 1, 799.0, 520.0),
    ("EL-PH-02", "Aurora X1 Pro", 1, 1099.0, 720.0),
    ("EL-PH-03", "Nimbus 5G", 1, 599.0, 390.0),
    ("EL-LP-01", "Vector 14", 2, 1299.0, 910.0),
    ("EL-LP-02", "Vector 16 Pro", 2, 1899.0, 1350.0),
    ("EL-LP-03", "Slate Air", 2, 999.0, 700.0),
    ("EL-AU-01", "PulseBuds", 3, 149.0, 72.0),
    ("EL-AU-02", "PulseBuds Pro", 3, 229.0, 110.0),
    ("EL-AU-03", "StudioCans", 3, 299.0, 150.0),
    ("EL-WR-01", "FitBand 3", 4, 99.0, 45.0),
    ("EL-WR-02", "TrackWatch", 4, 249.0, 130.0),
    ("HM-KT-01", "BrewMaster", 5, 89.0, 40.0),
    ("HM-KT-02", "ChefKnife Set", 5, 129.0, 60.0),
    ("HM-KT-03", "AirFry 5L", 5, 119.0, 55.0),
    ("HM-FR-01", "Ergo Chair", 6, 249.0, 140.0),
    ("HM-FR-02", "Standing Desk", 6, 399.0, 230.0),
    ("HM-FR-03", "Nova Sofa", 6, 899.0, 540.0),
    ("HM-DC-01", "Glow Lamp", 7, 59.0, 22.0),
    ("HM-DC-02", "Wall Art Trio", 7, 79.0, 34.0),
    ("AP-MN-01", "Trail Jacket", 8, 129.0, 58.0),
    ("AP-MN-02", "Classic Tee", 8, 25.0, 8.0),
    ("AP-MN-03", "Denim Slim", 8, 69.0, 28.0),
    ("AP-WM-01", "Wrap Dress", 9, 89.0, 36.0),
    ("AP-WM-02", "Knit Cardigan", 9, 75.0, 30.0),
    ("AP-WM-03", "Yoga Leggings", 9, 59.0, 22.0),
    ("SP-FT-01", "PowerDumbbell", 10, 199.0, 95.0),
    ("SP-FT-02", "Yoga Mat Pro", 10, 49.0, 18.0),
    ("SP-FT-03", "Resistance Set", 10, 29.0, 9.0),
    ("SP-OD-01", "Trail Backpack", 11, 119.0, 52.0),
    ("SP-OD-02", "Camp Tent 2P", 11, 229.0, 110.0),
    ("SP-OD-03", "Trekking Poles", 11, 69.0, 29.0),
    ("CA-PR-01", "Mech Keyboard", 12, 139.0, 65.0),
    ("CA-PR-02", "Ergo Mouse", 12, 79.0, 34.0),
    ("CA-PR-03", "4K Webcam", 12, 159.0, 80.0),
    ("CA-ST-01", "FastDrive 1TB", 13, 129.0, 72.0),
    ("CA-ST-02", "FastDrive 2TB", 13, 219.0, 128.0),
]

COUNTRIES = [(1, "United States"), (2, "Canada"), (3, "United Kingdom"),
             (4, "Germany"), (5, "Australia"), (6, "Philippines")]
REGIONS = [
    (1, 1, "West"), (2, 1, "Northeast"), (3, 1, "South"), (4, 1, "Midwest"),
    (5, 2, "Ontario"), (6, 2, "British Columbia"),
    (7, 3, "England"), (8, 3, "Scotland"),
    (9, 4, "Bavaria"), (10, 4, "Berlin"),
    (11, 5, "New South Wales"), (12, 5, "Victoria"),
    (13, 6, "NCR"), (14, 6, "Central Visayas"),
]
CITIES = [
    (1, 1, "San Francisco"), (2, 1, "Seattle"), (3, 1, "Los Angeles"),
    (4, 2, "New York"), (5, 2, "Boston"),
    (6, 3, "Austin"), (7, 3, "Miami"), (8, 4, "Chicago"),
    (9, 5, "Toronto"), (10, 5, "Ottawa"), (11, 6, "Vancouver"),
    (12, 7, "London"), (13, 7, "Manchester"), (14, 8, "Edinburgh"),
    (15, 9, "Munich"), (16, 10, "Berlin"),
    (17, 11, "Sydney"), (18, 12, "Melbourne"),
    (19, 13, "Manila"), (20, 13, "Quezon City"), (21, 14, "Cebu"),
]
SEGMENTS = [
    (1, "Consumer", "Bronze"), (2, "Consumer", "Silver"),
    (3, "SMB", "Gold"), (4, "Enterprise", "Platinum"),
]
CHANNELS = [(1, "Web"), (2, "Mobile App"), (3, "Marketplace"), (4, "Retail")]
CHANNEL_W = [0.40, 0.31, 0.19, 0.10]
PAYMENT_METHODS = [
    (1, "Credit Card", "card"), (2, "PayPal", "wallet"),
    (3, "Bank Transfer", "transfer"), (4, "Gift Card", "voucher"),
]
PAYMENT_W = [0.55, 0.20, 0.15, 0.10]
PROMOTIONS = [
    (1, "WELCOME10", "Welcome 10%", "percent", 10, "2025-01-01", "2025-12-31"),
    (2, "SPRING15", "Spring Sale 15%", "percent", 15, "2025-03-01", "2025-05-31"),
    (3, "SUMMER20", "Summer Splash 20%", "percent", 20, "2025-06-01", "2025-08-31"),
    (4, "FREESHIP", "Free Shipping Credit", "fixed", 8, "2025-01-01", "2025-12-31"),
    (5, "BF25", "Black Friday 25%", "percent", 25, "2025-11-20", "2025-11-30"),
    (6, "CYBER30", "Cyber Monday 30%", "percent", 30, "2025-12-01", "2025-12-03"),
    (7, "LOYAL5", "Loyalty $5 Off", "fixed", 5, "2025-01-01", "2025-12-31"),
    (8, "HOLIDAY12", "Holiday 12%", "percent", 12, "2025-12-10", "2025-12-31"),
]
FIRST = ["Liam", "Noah", "Olivia", "Emma", "Ava", "Sophia", "Mason", "Lucas",
         "Mia", "Amelia", "Ethan", "James", "Isabella", "Harper", "Benjamin",
         "Elijah", "Charlotte", "Henry", "Aria", "Daniel", "Grace", "Leo",
         "Chloe", "Jack", "Zoe", "Ravi", "Aisha", "Kenji", "Sofia", "Mateo"]
LAST = ["Smith", "Johnson", "Garcia", "Lee", "Brown", "Patel", "Nguyen",
        "Kim", "Martinez", "Lopez", "Clark", "Lewis", "Walker", "Young",
        "King", "Wright", "Scott", "Torres", "Hill", "Green", "Adams",
        "Baker", "Reyes", "Cruz", "Santos", "Ramos", "Bautista", "Tan"]
REFUND_REASONS = ["Damaged on arrival", "Not as described", "Changed mind",
                  "Wrong item shipped", "Late delivery", "Quality issue",
                  "Duplicate order", "Size / fit issue"]
MONTH_FACTOR = [1.00, 0.94, 1.05, 1.00, 1.10, 1.06,
                0.96, 1.00, 1.05, 1.08, 1.38, 1.52]


# --------------------------------------------------------------------------- #
# Seed
# --------------------------------------------------------------------------- #
def seed(db_path: str = DB_PATH) -> dict:
    random.seed(42)
    if not os.path.exists(db_path):
        init_db(db_path)
    conn = get_conn(db_path)
    conn.execute("PRAGMA foreign_keys = ON")

    # ---- clean (allow re-seeding) ----------------------------------------
    for table in ["fact_revenue_daily", "fact_refunds", "fact_order_items",
                  "dim_promotion", "dim_payment_method", "dim_channel",
                  "dim_product", "dim_customer", "dim_date", "etl_runs",
                  "refunds", "payments", "order_items", "orders",
                  "promotions", "payment_methods", "channels",
                  "customers", "segments", "cities", "regions", "countries",
                  "products", "categories", "departments"]:
        conn.execute(f"DELETE FROM {table}")

    conn.executemany("INSERT INTO departments VALUES (?,?,?)", DEPARTMENTS)
    conn.executemany("INSERT INTO categories VALUES (?,?,?)", CATEGORIES)
    conn.executemany("INSERT INTO countries VALUES (?,?)", COUNTRIES)
    conn.executemany("INSERT INTO regions VALUES (?,?,?)", REGIONS)
    conn.executemany("INSERT INTO cities VALUES (?,?,?)", CITIES)
    conn.executemany("INSERT INTO segments VALUES (?,?,?)", SEGMENTS)
    conn.executemany("INSERT INTO channels VALUES (?,?)", CHANNELS)
    conn.executemany("INSERT INTO payment_methods VALUES (?,?,?)", PAYMENT_METHODS)
    conn.executemany("INSERT INTO promotions VALUES (?,?,?,?,?,?,?)", PROMOTIONS)

    # ---- products (base stock; decremented after sales) ------------------
    base_stock = {}
    for i, (sku, name, cat, price, cost) in enumerate(PRODUCTS, start=1):
        stock = random.randint(900, 3200)
        base_stock[i] = stock
        conn.execute(
            "INSERT INTO products (product_id, sku, name, category_id, "
            "unit_price, unit_cost, inventory_qty) VALUES (?,?,?,?,?,?,?)",
            (i, sku, name, cat, price, cost, stock),
        )

    # ---- customers -------------------------------------------------------
    used_emails: set[str] = set()
    for i in range(1, 141):
        fn = random.choice(FIRST)
        ln = random.choice(LAST)
        base = f"{fn}.{ln}".lower().replace(" ", "")
        email = f"{base}{i}@example.com"
        while email in used_emails:
            email = f"{base}{i}.{random.randint(1, 999)}@example.com"
        used_emails.add(email)
        seg = random.choices([1, 2, 3, 4], weights=[0.50, 0.30, 0.15, 0.05])[0]
        city = random.choices(
            [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21],
            weights=[5, 3, 3, 4, 2, 3, 2, 3, 3, 1, 2, 3, 1, 1, 2, 1, 2, 1, 2, 1, 1],
        )[0]
        signup = START - _dt.timedelta(days=random.randint(30, 900))
        conn.execute(
            "INSERT INTO customers (customer_id, name, email, segment_id, "
            "city_id, signup_date) VALUES (?,?,?,?,?,?)",
            (i, f"{fn} {ln}", email, seg, city, signup.isoformat()),
        )

    # ---- orders ----------------------------------------------------------
    product_ids = list(range(1, len(PRODUCTS) + 1))
    price = {i: PRODUCTS[i - 1][3] for i in product_ids}
    order_seq = 0
    fulfilled_units = {pid: 0 for pid in product_ids}
    refund_count = 0
    pending_n = paid_n = canceled_n = refund_n = 0

    day = START
    while day <= END:
        m = day.month
        weekend = day.weekday() >= 5
        expected = 2.2 * MONTH_FACTOR[m - 1] * (1.18 if weekend else 1.0)
        n_orders = max(0, int(round(random.gauss(expected, expected * 0.45))))

        for _ in range(n_orders):
            order_seq += 1
            customer_id = random.randint(1, 140)
            channel_id = random.choices([1, 2, 3, 4], weights=CHANNEL_W)[0]
            pm_id = random.choices([1, 2, 3, 4], weights=PAYMENT_W)[0]

            # line items
            n_items = random.choices([1, 2, 3, 4], weights=[0.42, 0.33, 0.17, 0.08])[0]
            chosen = random.sample(product_ids, n_items)
            items = []
            for pid in chosen:
                qty = random.choices([1, 2, 3], weights=[0.72, 0.20, 0.08])[0]
                items.append({"product_id": pid, "quantity": qty,
                              "unit_price": price[pid]})

            gross = round(sum(it["quantity"] * it["unit_price"] for it in items), 2)

            # promotion (only if the date falls in its window)
            active = [p for p in PROMOTIONS
                      if p[5] <= day.isoformat() <= p[6]]
            promotion_id = None
            order_discount = 0.0
            if active and random.random() < 0.35:
                promo = random.choice(active)
                promotion_id = promo[0]
                if promo[3] == "percent":
                    order_discount = round(gross * promo[4] / 100.0, 2)
                else:
                    order_discount = min(gross, float(promo[4]))

            shipping_fee = 0.0
            if channel_id != 3 and gross < 100:
                shipping_fee = float(random.choice([5, 7, 9, 12]))
            tax = round(TAX_RATE * (gross - order_discount + shipping_fee), 2)
            total_charge = round(gross - order_discount + shipping_fee + tax, 2)

            r = random.random()
            if r < 0.04:
                status = "pending"
                pending_n += 1
            elif r < 0.14:
                status = "paid"
                paid_n += 1
            elif r < 0.17:
                status = "canceled"
                canceled_n += 1
            else:
                status = "fulfilled"

            order_id = order_seq
            conn.execute(
                "INSERT INTO orders (order_id, order_number, customer_id, "
                "channel_id, payment_method_id, promotion_id, order_date, "
                "status, shipping_fee, tax_amount, discount_amount) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (order_id, f"SO-{day.year}-{order_seq:05d}", customer_id,
                 channel_id, pm_id, promotion_id, day.isoformat(), status,
                 shipping_fee, tax, order_discount),
            )

            line_ids = []
            for it in items:
                line_status = {"pending": "pending", "canceled": "canceled"}.get(
                    status, "fulfilled")
                cur = conn.execute(
                    "INSERT INTO order_items (order_id, product_id, quantity, "
                    "unit_price, discount_amount, tax_amount, line_status) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (order_id, it["product_id"], it["quantity"],
                     it["unit_price"], 0.0, 0.0, line_status),
                )
                it["line_item_id"] = cur.lastrowid
                line_ids.append(it)

            # payment / settlement
            if status == "pending":
                pstate, paid_at = "authorized", None
            elif status == "canceled":
                pstate, paid_at = "voided", None
            else:
                pstate = "settled"
                paid_at = (day + _dt.timedelta(days=random.randint(0, 1))).isoformat()
            conn.execute(
                "INSERT INTO payments (order_id, paid_at, amount, method, state) "
                "VALUES (?,?,?,?,?)",
                (order_id, paid_at, total_charge,
                 PAYMENT_METHODS[pm_id - 1][1], pstate),
            )

            # inventory is reserved for every non-canceled order
            if status != "canceled":
                for it in line_ids:
                    fulfilled_units[it["product_id"]] += it["quantity"]

            # refunds for realized orders
            if status in ("paid", "fulfilled") and random.random() < 0.15:
                targets = [it for it in line_ids if random.random() < 0.6] or [line_ids[0]]
                discount_rate = (order_discount / gross) if gross > 0 else 0.0
                any_refund = False
                for it in targets:
                    if random.random() < 0.35:
                        qty = it["quantity"]                     # full
                    else:
                        qty = random.randint(1, it["quantity"])  # partial (or full)
                    unit_net = it["unit_price"] * (1 - discount_rate)
                    amount = round(unit_net * qty, 2)
                    if amount <= 0:
                        continue
                    refund_date = min(END, day + _dt.timedelta(
                        days=random.randint(1, 45)))
                    conn.execute(
                        "INSERT INTO refunds (order_id, line_item_id, "
                        "refund_date, amount, reason, status) VALUES (?,?,?,?,?,?)",
                        (order_id, it["line_item_id"], refund_date.isoformat(),
                         amount, random.choice(REFUND_REASONS), "completed"),
                    )
                    refund_count += 1
                    any_refund = True
                    new_qty = min(it["quantity"],
                                  _refunded_qty(conn, it["line_item_id"]) + qty)
                    line_ref = "refunded" if new_qty >= it["quantity"] else "partially_refunded"
                    conn.execute(
                        "UPDATE order_items SET refunded_qty = ?, "
                        "refunded_amount = ?, line_status = ? "
                        "WHERE line_item_id = ?",
                        (new_qty, _refunded_amount(conn, it["line_item_id"]) + amount,
                         line_ref, it["line_item_id"]),
                    )

                if any_refund:
                    refund_n += 1
                    total_qty, total_ref_qty = _order_refund_state(conn, order_id)
                    if total_ref_qty >= total_qty:
                        new_status = "refunded"
                    elif total_ref_qty > 0:
                        new_status = "partially_refunded"
                    else:
                        new_status = status
                    conn.execute(
                        "UPDATE orders SET status = ?, updated_at = datetime('now') "
                        "WHERE order_id = ?", (new_status, order_id))

        day += _dt.timedelta(days=1)

    # ---- reconcile inventory (reserved units minus returned/refunded) ----
    refunded_by_product = dict(conn.execute(
        "SELECT p.product_id, COALESCE(SUM(oi.refunded_qty), 0) "
        "FROM order_items oi JOIN products p ON p.product_id = oi.product_id "
        "GROUP BY p.product_id"
    ).fetchall())
    for pid, stock in base_stock.items():
        remaining = max(0, stock - fulfilled_units[pid]
                        + refunded_by_product.get(pid, 0))
        conn.execute("UPDATE products SET inventory_qty = ? WHERE product_id = ?",
                     (remaining, pid))

    conn.commit()
    counts = refresh_facts(conn)
    total_orders = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    conn.close()

    summary = {
        "orders": total_orders,
        "line_items": counts["items"],
        "refunds": refund_count,
        "fact_refunds": counts["refunds"],
        "daily_facts": counts["daily"],
        "pending_orders": pending_n,
        "paid_orders": paid_n,
        "canceled_orders": canceled_n,
        "refunded_orders": refund_n,
    }
    return summary


def _refunded_qty(conn, line_item_id):
    return conn.execute("SELECT refunded_qty FROM order_items WHERE line_item_id=?",
                        (line_item_id,)).fetchone()[0]


def _refunded_amount(conn, line_item_id):
    return conn.execute("SELECT refunded_amount FROM order_items WHERE line_item_id=?",
                        (line_item_id,)).fetchone()[0]


def _order_refund_state(conn, order_id):
    return conn.execute(
        "SELECT SUM(quantity), SUM(refunded_qty) FROM order_items WHERE order_id=?",
        (order_id,),
    ).fetchone()


if __name__ == "__main__":
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
        for suffix in ("-wal", "-shm"):
            if os.path.exists(DB_PATH + suffix):
                os.remove(DB_PATH + suffix)
    init_db(DB_PATH)
    stats = seed(DB_PATH)
    print("Seeded e-commerce warehouse:")
    for k, v in stats.items():
        print(f"  {k:>18}: {v}")
