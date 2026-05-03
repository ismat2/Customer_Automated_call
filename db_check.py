"""
db_check.py — Quick PostgreSQL connectivity and schema test.
"""

import psycopg2
import psycopg2.extras
from datetime import date, timedelta

DB_CONFIG = {
    "host":     "202.4.127.188",
    "port":     5432,
    "dbname":   "superset_analysis",
    "user":     "postgres",
    "password": "J@ntrik007#",
}

TABLE = "courier_delivery_list"


def main():
    print("Connecting to PostgreSQL …")
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        print("✅  Connected successfully!\n")
    except Exception as e:
        print(f"❌  Connection failed: {e}")
        return

    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    # 1. Show table columns
    cur.execute("""
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_name = 'courier_delivery_list'
        ORDER BY ordinal_position
    """)
    cols = cur.fetchall()
    print("Table columns:")
    for c in cols:
        print(f"  {c['column_name']:25} {c['data_type']}")

    # 2. Row count
    cur.execute(f"SELECT COUNT(*) AS cnt FROM {TABLE}")
    print(f"\nTotal rows: {cur.fetchone()['cnt']}")

    # 3. Today / yesterday pending
    today     = date.today()
    yesterday = today - timedelta(days=1)
    cur.execute(
        f"""SELECT * FROM {TABLE}
            WHERE delivery_date IN (%s, %s)
              AND (will_receive IS NULL OR will_receive = '')
            LIMIT 10""",
        (today, yesterday),
    )
    rows = cur.fetchall()
    print(f"\nPending deliveries (today/yesterday): {len(rows)} found")
    for r in rows:
        print(f"  Order {r['order_id']} | {r['customer_name']} | {r['customer_mobile']} | {r['delivery_date']}")

    # 4. Show all rows
    cur.execute(f"SELECT * FROM {TABLE} ORDER BY order_id")
    all_rows = cur.fetchall()
    print(f"\nAll rows ({len(all_rows)} total):")
    print(f"  {'ID':<5} {'Customer':<20} {'Mobile':<15} {'Price':<10} {'Delivery':<12} {'Will Receive'}")
    print(f"  {'─'*75}")
    for r in all_rows:
        print(f"  {r['order_id']:<5} {str(r['customer_name']):<20} {str(r['customer_mobile']):<15} "
              f"{str(r['item_price']):<10} {str(r['delivery_date']):<12} {r['will_receive']}")

    cur.close()
    conn.close()
    print("\n✅  DB check complete.")


if __name__ == "__main__":
    main()
