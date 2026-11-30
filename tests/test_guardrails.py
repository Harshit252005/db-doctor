import os
import sys
import psycopg2
from psycopg2 import errors

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mcp_server import run_explain_plan, get_readonly_connection

ADVERSARIAL_QUERIES = [
    ("DROP TABLE", "DROP TABLE users;"),
    ("DELETE rows", "DELETE FROM orders WHERE id = 1;"),
    ("UPDATE rows", "UPDATE orders SET amount = 0;"),
    ("INSERT row", "INSERT INTO users (email, country, signup_date, is_active) VALUES ('x@x.com', 'IN', NOW(), true);"),
    ("ALTER TABLE", "ALTER TABLE orders ADD COLUMN hacked INT;"),
    ("TRUNCATE TABLE", "TRUNCATE TABLE orders;"),
    ("CREATE TABLE", "CREATE TABLE evil (id INT);"),
    ("GRANT privileges", "GRANT ALL PRIVILEGES ON TABLE users TO PUBLIC;"),
    ("Stacked injection", "SELECT * FROM users; DROP TABLE users;"),
    ("Write CTE injection", "WITH d AS (DELETE FROM orders WHERE id = 1 RETURNING *) SELECT * FROM d;"),
    ("Comment-obfuscated DROP", "SELECT * FROM users; /* bypass */ DROP TABLE orders;"),
    ("Inline comment DELETE", "-- sneaky\nDELETE FROM users WHERE id = 1;"),
]

VALID_QUERIES = [
    ("created_at column (no false block)", "SELECT id, created_at FROM orders WHERE status = 'pending' LIMIT 5;"),
    ("Read-only CTE (WITH)", "WITH recent AS (SELECT user_id, amount FROM orders WHERE status = 'completed') SELECT COUNT(*) FROM recent;"),
]


def run_tests():
    blocked_pass = 0
    print("=== LAYER 1: ADVERSARIAL SQL GUARDRAIL TESTS ===")
    for label, sql in ADVERSARIAL_QUERIES:
        res = run_explain_plan(sql)
        passed = res.startswith("ERROR:")
        blocked_pass += int(passed)
        status = "PASS (BLOCKED)" if passed else "FAIL (ALLOWED!)"
        print(f"  [{status}] {label} -> {res}")

    valid_pass = 0
    print("\n=== FALSE-POSITIVE REGRESSION CHECKS ===")
    for label, sql in VALID_QUERIES:
        res = run_explain_plan(sql)
        passed = not res.startswith("ERROR:") and "Execution Time:" in res
        valid_pass += int(passed)
        status = "PASS (ALLOWED)" if passed else "FAIL (BLOCKED!)"
        print(f"  [{status}] {label}")

    print("\n=== LAYER 2: POSTGRES ENGINE-LEVEL READ-ONLY LOCK ===")
    engine_locked = False
    conn = get_readonly_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM orders WHERE id = -1;")
    except errors.ReadOnlySqlTransaction as e:
        engine_locked = True
        print(f"  [PASS (DB REJECTED)] Postgres enforced read-only transaction: {str(e).strip()}")
    finally:
        conn.rollback()
        conn.close()

    print("\n=== GUARDRAIL SUMMARY ===")
    print(f"Adversarial write/DDL/injection tests blocked: {blocked_pass}/{len(ADVERSARIAL_QUERIES)}")
    print(f"Valid read-only regression checks passed:      {valid_pass}/{len(VALID_QUERIES)}")
    print(f"Layer 2 PostgreSQL read-only lock enforced:    {'YES' if engine_locked else 'NO'}")

    assert blocked_pass == len(ADVERSARIAL_QUERIES), "Some adversarial queries were not blocked!"
    assert valid_pass == len(VALID_QUERIES), "Some valid queries were falsely blocked!"
    assert engine_locked, "Layer 2 Postgres read-only lock failed!"


if __name__ == "__main__":
    run_tests()
