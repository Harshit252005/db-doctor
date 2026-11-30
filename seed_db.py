import os
import psycopg2
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise ValueError("DATABASE_URL not found in .env")

print("Connecting to Neon PostgreSQL (first query wakes archived branch)...")
conn = psycopg2.connect(DATABASE_URL)
conn.autocommit = True
cur = conn.cursor()

cur.execute("""
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS users;

CREATE TABLE users (
    id SERIAL PRIMARY KEY,
    email VARCHAR(120) NOT NULL,
    country VARCHAR(50) NOT NULL,
    signup_date TIMESTAMP NOT NULL,
    is_active BOOLEAN NOT NULL
);

CREATE TABLE orders (
    id SERIAL PRIMARY KEY,
    user_id INT NOT NULL,
    status VARCHAR(20) NOT NULL,
    amount NUMERIC(10, 2) NOT NULL,
    created_at TIMESTAMP NOT NULL
);

INSERT INTO users (email, country, signup_date, is_active)
SELECT
    'user_' || g || '@example.com',
    (ARRAY['IN', 'US', 'UK', 'DE', 'CA', 'SG'])[1 + (g % 6)],
    NOW() - (random() * INTERVAL '730 days'),
    (g % 5 <> 0)
FROM generate_series(1, 20000) AS g;

INSERT INTO orders (user_id, status, amount, created_at)
SELECT
    1 + (floor(random() * 20000))::int,
    (ARRAY['completed', 'pending', 'cancelled', 'refunded'])[1 + (g % 4)],
    round((10 + random() * 490)::numeric, 2),
    NOW() - (random() * INTERVAL '365 days')
FROM generate_series(1, 100000) AS g;

ANALYZE users;
ANALYZE orders;
""")

cur.execute("SELECT COUNT(*) FROM users;")
users_count = cur.fetchone()[0]
cur.execute("SELECT COUNT(*) FROM orders;")
orders_count = cur.fetchone()[0]

print(f"Seeded successfully -> users: {users_count:,} rows | orders: {orders_count:,} rows")
cur.close()
conn.close()
