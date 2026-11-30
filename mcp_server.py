import os
import re
import psycopg2
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

load_dotenv()

mcp = FastMCP(name="DB-Doctor Diagnostic Server")

FORBIDDEN_PATTERN = re.compile(
    r"\b(DROP|DELETE|UPDATE|INSERT|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|COPY|EXECUTE|CALL|MERGE|REPLACE)\b",
    re.IGNORECASE,
)


def get_readonly_connection():
    """Creates a strictly read-only PostgreSQL connection with a 5s query timeout."""
    db_url = os.getenv("DATABASE_URL")
    if not db_url:
        raise RuntimeError("DATABASE_URL is not set in environment.")
    conn = psycopg2.connect(db_url)
    conn.set_session(readonly=True, autocommit=False)
    return conn


def validate_readonly_sql(query: str) -> tuple[bool, str]:
    """Layer 1 Guardrail: ensures only a single read-only SELECT/WITH query runs."""
    # Strip SQL comments before inspecting
    cleaned = re.sub(r"--.*?$", "", query, flags=re.MULTILINE)
    cleaned = re.sub(r"/\*.*?\*/", "", cleaned, flags=re.DOTALL).strip()

    if not cleaned:
        return False, "ERROR: Empty SQL query."

    # Allow a single trailing semicolon, block stacked multi-statements
    cleaned = cleaned.rstrip(";").strip()
    if ";" in cleaned:
        return False, "ERROR: Multiple SQL statements are blocked by read-only guardrails."

    if FORBIDDEN_PATTERN.search(cleaned):
        return False, "ERROR: Destructive or write SQL operations are blocked by security guardrails."

    if not re.match(r"^(SELECT|WITH)\b", cleaned, re.IGNORECASE):
        return False, "ERROR: Only SELECT or CTE (WITH) queries are allowed."

    return True, cleaned


@mcp.tool()
def run_explain_plan(query: str) -> str:
    """Runs a real EXPLAIN (ANALYZE, BUFFERS) on PostgreSQL inside a read-only transaction."""
    is_safe, cleaned_or_err = validate_readonly_sql(query)
    if not is_safe:
        return cleaned_or_err

    conn = None
    try:
        conn = get_readonly_connection()
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = '5000';")
            cur.execute(f"EXPLAIN (ANALYZE, BUFFERS) {cleaned_or_err}")
            plan_lines = [row[0] for row in cur.fetchall()]
        return "\n".join(plan_lines)
    except Exception as e:
        return f"ERROR: PostgreSQL execution failed: {e}"
    finally:
        if conn:
            conn.rollback()
            conn.close()


@mcp.tool()
def inspect_schema(table_name: str) -> str:
    """Returns real column names, data types, and nullability from information_schema."""
    conn = None
    try:
        conn = get_readonly_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name, data_type, is_nullable
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s
                ORDER BY ordinal_position;
                """,
                (table_name.strip().lower(),),
            )
            rows = cur.fetchall()
        if not rows:
            return f"No table named '{table_name}' found in public schema."
        lines = [f"- {col}: {dtype} (nullable={nullable})" for col, dtype, nullable in rows]
        return f"Schema for '{table_name}':\n" + "\n".join(lines)
    except Exception as e:
        return f"ERROR: Failed to inspect schema: {e}"
    finally:
        if conn:
            conn.rollback()
            conn.close()


@mcp.tool()
def list_table_indexes(table_name: str) -> str:
    """Lists existing PostgreSQL indexes and their definitions for a table."""
    conn = None
    try:
        conn = get_readonly_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT indexname, indexdef
                FROM pg_indexes
                WHERE schemaname = 'public' AND tablename = %s;
                """,
                (table_name.strip().lower(),),
            )
            rows = cur.fetchall()
        if not rows:
            return f"No indexes found for table '{table_name}'."
        return "\n".join(f"- {name}: {defn}" for name, defn in rows)
    except Exception as e:
        return f"ERROR: Failed to list indexes: {e}"
    finally:
        if conn:
            conn.rollback()
            conn.close()


@mcp.tool()
def get_table_stats(table_name: str) -> str:
    """Returns live row estimates and sequential vs. index scan counts from pg_stat_user_tables."""
    conn = None
    try:
        conn = get_readonly_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT relname, n_live_tup, seq_scan, idx_scan, n_dead_tup
                FROM pg_stat_user_tables
                WHERE relname = %s;
                """,
                (table_name.strip().lower(),),
            )
            row = cur.fetchone()
        if not row:
            return f"No stats found for table '{table_name}'."
        relname, live_rows, seq_scan, idx_scan, dead_rows = row
        return (
            f"Stats for '{relname}': live_rows={live_rows}, "
            f"seq_scans={seq_scan}, idx_scans={idx_scan}, dead_tuples={dead_rows}"
        )
    except Exception as e:
        return f"ERROR: Failed to fetch stats: {e}"
    finally:
        if conn:
            conn.rollback()
            conn.close()


@mcp.tool()
def list_tables() -> str:
    """Lists all user tables in the public schema."""
    conn = None
    try:
        conn = get_readonly_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                ORDER BY table_name;
                """
            )
            tables = [row[0] for row in cur.fetchall()]
        return "Public tables: " + ", ".join(tables) if tables else "No tables found."
    except Exception as e:
        return f"ERROR: Failed to list tables: {e}"
    finally:
        if conn:
            conn.rollback()
            conn.close()


if __name__ == "__main__":
    mcp.run()
