# DB-Doctor — Autonomous PostgreSQL Diagnostics Agent

DB-Doctor is a production-oriented PostgreSQL query diagnostic agent built with **LangGraph**, **Model Context Protocol (FastMCP)**, **ChromaDB RAG**, **FastAPI (SSE)**, and **Google Gemini**. It executes live `EXPLAIN (ANALYZE, BUFFERS)` plans against PostgreSQL, inspects table schemas and existing indexes to prevent duplicate recommendations, grounds its advice in official PostgreSQL documentation, and enforces two-layer read-only database guardrails.

## Architecture

1. **Diagnostics Node (5 FastMCP Tools):** Runs `run_explain_plan`, `inspect_schema`, `list_table_indexes`, `get_table_stats`, and `list_tables` against a live Neon PostgreSQL instance.
2. **Security Router:** Immediately halts execution if Layer 1 SQL validation or Layer 2 database locks block the query.
3. **Agentic RAG Node (ChromaDB):** Queries **139 indexed chunks** scraped from official PostgreSQL documentation (`using-explain`, `indexes-types`, `indexes-multicolumn`, `indexes-partial`, `indexes-index-only-scans`) using both the SQL query and live execution plan signals.
4. **Cyclic Optimizer Node (Multi-Model Gemini Fallback):** Synthesizes actionable `CREATE INDEX` recommendations with automatic model fallback (`gemini-3.7-flash` -> `gemini-3.5-flash` -> `gemini-3.5-flash-lite` -> `gemini-3.8-flash`) and a self-validation retry edge.
5. **Async FastAPI + SSE Backend (`app.py`):** Exposes `/diagnose`, `/api/v1/agent/invoke`, and `/api/v1/agent/stream` to stream real-time LangGraph node transitions over Server-Sent Events.

## Security Guardrails (12/12 Verified)

* **Layer 1 (SQL Validation):** Strips inline/block SQL comments, rejects stacked multi-statement queries (`;`), enforces word-boundary DDL/DML blocking (preventing false positives on columns like `created_at`), and restricts execution to `SELECT` / `WITH` statements.
* **Layer 2 (Database Engine Lock):** Enforces `conn.set_session(readonly=True, autocommit=False)`, a `5000ms` local statement timeout, and guaranteed `rollback()` in `finally` blocks.
* **Verification (`python tests/test_guardrails.py`):** 12/12 adversarial write, DDL, CTE-delete, and comment-obfuscated injection cases blocked; 2/2 valid read-only queries allowed; PostgreSQL engine-level `ReadOnlySqlTransaction` verified directly.

## Verified Benchmarks (120,000 Rows — Neon PostgreSQL)

Measured via `python benchmark.py` across **20,000 `users`** and **100,000 `orders`** rows (1 warmup pass + 3 warm `EXPLAIN (ANALYZE, BUFFERS)` averages per query):

| Query | Before (ms) | Before Scan | After (ms) | After Scan | Reduction |
| :--- | ---: | :--- | ---: | :--- | ---: |
| Q1: Point lookup (`users.email`) | 0.861 | Seq Scan | 0.043 | Index Scan | 95.0% |
| Q2: Composite equality+range (`orders`) | 7.851 | Seq Scan | 1.093 | Bitmap Heap Scan | 86.1% |
| Q3: Foreign-key filter (`orders.user_id`) | 3.466 | Seq Scan | 0.055 | Bitmap Heap Scan | 98.4% |
| Q4: Join `orders` + `users` by email | 12.995 | Seq Scan | 0.062 | Index Scan | 99.5% |
| Q5: Filtered Top-N sort (`orders`) | 8.667 | Seq Scan | 0.079 | Index Scan | 99.1% |
| Q6: Filtered count (`users` country+active) | 0.951 | Seq Scan | 0.132 | Index Only Scan | 86.1% |

* **Median execution time reduction:** **96.7%**
* **Mean execution time reduction:** **94.0%**

## Reproducing Locally

~~~bash
pip install -r requirements.txt
# Configure GOOGLE_API_KEY and DATABASE_URL in .env

python seed_db.py                  # Seed 120,000 rows into PostgreSQL
python scrape_docs.py              # Index 139 official PostgreSQL doc chunks into ChromaDB
python tests/test_guardrails.py    # Run 12 adversarial + 2 regression + Layer 2 DB lock tests
python benchmark.py                # Reproduce before/after EXPLAIN (ANALYZE, BUFFERS) benchmarks
uvicorn main:app --reload           # Start FastAPI server with SSE streaming
~~~
