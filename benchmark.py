import os
import re
import statistics
import psycopg2
from dotenv import load_dotenv
from mcp_server import run_explain_plan

load_dotenv()

BENCHMARK_QUERIES = [
    (
        "Q1: Point lookup (users.email)",
        "SELECT * FROM users WHERE email = 'user_15432@example.com';",
        "CREATE INDEX idx_bench_users_email ON users (email);",
        "idx_bench_users_email",
    ),
    (
        "Q2: Composite equality+range (orders)",
        "SELECT * FROM orders WHERE status = 'pending' AND created_at > NOW() - INTERVAL '30 days';",
        "CREATE INDEX idx_bench_orders_status_created ON orders (status, created_at);",
        "idx_bench_orders_status_created",
    ),
    (
        "Q3: Foreign-key filter (orders.user_id)",
        "SELECT * FROM orders WHERE user_id = 4250;",
        "CREATE INDEX idx_bench_orders_user_id ON orders (user_id);",
        "idx_bench_orders_user_id",
    ),
    (
        "Q4: Join orders + users by email",
        "SELECT o.id, o.amount, o.status FROM orders o JOIN users u ON o.user_id = u.id WHERE u.email = 'user_9001@example.com';",
        None,  # Reuses idx_bench_users_email + idx_bench_orders_user_id
        None,
    ),
    (
        "Q5: Filtered Top-N sort (orders)",
        "SELECT id, user_id, amount, created_at FROM orders WHERE status = 'completed' ORDER BY amount DESC LIMIT 20;",
        "CREATE INDEX idx_bench_orders_status_amount ON orders (status, amount DESC);",
        "idx_bench_orders_status_amount",
    ),
    (
        "Q6: Filtered count (users country+active)",
        "SELECT COUNT(*) FROM users WHERE country = 'IN' AND is_active = false;",
        "CREATE INDEX idx_bench_users_country_active ON users (country, is_active);",
        "idx_bench_users_country_active",
    ),
]


def parse_exec_ms(plan: str) -> float:
    match = re.search(r"Execution Time:\s+([0-9.]+)\s+ms", plan)
    if not match:
        raise ValueError(f"Could not parse Execution Time from plan:\n{plan}")
    return float(match.group(1))


def parse_top_scan(plan: str) -> str:
    for line in plan.splitlines():
        for scan in ("Index Only Scan", "Bitmap Heap Scan", "Index Scan", "Seq Scan"):
            if scan in line:
                return scan
    return "Other"


def measure_warm_avg(sql: str, runs: int = 3) -> tuple[float, str]:
    # 1 warmup run to avoid cold-cache vs warm-cache bias
    run_explain_plan(sql)
    times = []
    scan_type = ""
    for _ in range(runs):
        plan = run_explain_plan(sql)
        times.append(parse_exec_ms(plan))
        scan_type = parse_top_scan(plan)
    return statistics.mean(times), scan_type


def main():
    conn = psycopg2.connect(os.getenv("DATABASE_URL"))
    conn.autocommit = True
    cur = conn.cursor()

    # Ensure clean unindexed state before baseline
    for _, _, _, idx_name in BENCHMARK_QUERIES:
        if idx_name:
            cur.execute(f"DROP INDEX IF EXISTS {idx_name};")
    cur.execute("ANALYZE users; ANALYZE orders;")

    print("1/3 Running BEFORE-index baseline (1 warmup + 3 warm runs per query)...")
    before_results = []
    for name, sql, _, _ in BENCHMARK_QUERIES:
        avg_ms, scan = measure_warm_avg(sql)
        before_results.append((avg_ms, scan))
        print(f"  {name}: {avg_ms:.3f} ms ({scan})")

    print("\n2/3 Applying recommended B-tree indexes + ANALYZE...")
    for _, _, ddl, _ in BENCHMARK_QUERIES:
        if ddl:
            cur.execute(ddl)
    cur.execute("ANALYZE users; ANALYZE orders;")

    print("3/3 Running AFTER-index benchmark (1 warmup + 3 warm runs per query)...")
    after_results = []
    for name, sql, _, _ in BENCHMARK_QUERIES:
        avg_ms, scan = measure_warm_avg(sql)
        after_results.append((avg_ms, scan))
        print(f"  {name}: {avg_ms:.3f} ms ({scan})")

    # Clean up indexes so DB remains unindexed for live demos
    for _, _, _, idx_name in BENCHMARK_QUERIES:
        if idx_name:
            cur.execute(f"DROP INDEX IF EXISTS {idx_name};")
    cur.execute("ANALYZE users; ANALYZE orders;")
    cur.close()
    conn.close()

    print("\n=== FINAL VERIFIED BENCHMARK TABLE (120,000 rows: 20k users, 100k orders) ===")
    print("| Query | Before (ms) | Before Scan | After (ms) | After Scan | Reduction |")
    print("| :--- | ---: | :--- | ---: | :--- | ---: |")
    reductions = []
    for (name, _, _, _), (b_ms, b_scan), (a_ms, a_scan) in zip(
        BENCHMARK_QUERIES, before_results, after_results
    ):
        pct = ((b_ms - a_ms) / b_ms) * 100
        reductions.append(pct)
        print(f"| {name} | {b_ms:.3f} | {b_scan} | {a_ms:.3f} | {a_scan} | {pct:.1f}% |")

    print(f"\nMedian execution time reduction: {statistics.median(reductions):.1f}%")
    print(f"Mean execution time reduction:   {statistics.mean(reductions):.1f}%")


if __name__ == "__main__":
    main()
