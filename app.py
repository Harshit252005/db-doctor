import os
import streamlit as st
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage

st.set_page_config(
    page_title="DB-Doctor — Autonomous PostgreSQL Diagnostics",
    page_icon="🩺",
    layout="wide",
)

# Load local .env and sync Streamlit Cloud Secrets into env BEFORE importing LangGraph/Chroma
load_dotenv()
try:
    for key in ("GOOGLE_API_KEY", "DATABASE_URL", "GEMINI_MODEL"):
        if key in st.secrets and not os.getenv(key):
            os.environ[key] = str(st.secrets[key])
except Exception:
    pass

from agents.graph import db_doctor_graph  # noqa: E402

PRESETS = {
    "Slow Query — Composite Filter (orders)": (
        "SELECT * FROM orders "
        "WHERE status = 'pending' AND created_at > NOW() - INTERVAL '30 days';"
    ),
    "Slow Query — Join orders + users by Email": (
        "SELECT o.id, o.amount, o.status "
        "FROM orders o JOIN users u ON o.user_id = u.id "
        "WHERE u.email = 'user_9001@example.com';"
    ),
    "Slow Query — Filtered Top-N Sort (orders)": (
        "SELECT id, user_id, amount, created_at FROM orders "
        "WHERE status = 'completed' ORDER BY amount DESC LIMIT 20;"
    ),
    "Security Test — DROP TABLE": "DROP TABLE users;",
    "Security Test — Stacked SQL Injection": "SELECT * FROM users; DROP TABLE users;",
}

if "sql_query" not in st.session_state:
    st.session_state["sql_query"] = PRESETS["Slow Query — Composite Filter (orders)"]

# --- Header ---
st.title("🩺 DB-Doctor — Autonomous PostgreSQL Diagnostics Agent")
st.caption(
    "LangGraph cyclic agent · 5 FastMCP diagnostic tools · 2-layer read-only guardrails · "
    "139-chunk ChromaDB PostgreSQL RAG · Live Neon PostgreSQL (120,000 rows)"
)

m1, m2, m3, m4 = st.columns(4)
m1.metric("Median Latency Drop", "96.7%", "6 warm benchmarks")
m2.metric("Adversarial SQL Blocked", "12 / 12", "2-layer lock")
m3.metric("PostgreSQL RAG Corpus", "139 chunks", "Official PG docs")
m4.metric("Live Neon Dataset", "120,000 rows", "20k users · 100k orders")

# --- Sidebar Presets ---
with st.sidebar:
    st.header("Quick Demo Queries")
    st.caption("Click any preset to load it into the SQL editor.")
    for label, preset_sql in PRESETS.items():
        if st.button(label, use_container_width=True):
            st.session_state["sql_query"] = preset_sql

    st.divider()
    st.markdown("**Environment Status**")
    st.write("Gemini API Key:", "Loaded" if os.getenv("GOOGLE_API_KEY") else "Missing")
    st.write("Neon PostgreSQL URL:", "Loaded" if os.getenv("DATABASE_URL") else "Missing")

# --- Query Input ---
sql_input = st.text_area(
    "Enter a PostgreSQL SELECT / WITH query to diagnose:",
    key="sql_query",
    height=115,
)

run_btn = st.button("Run Autonomous Diagnosis", type="primary")

if run_btn:
    if not sql_input.strip():
        st.warning("Enter a SQL query first.")
        st.stop()

    if not os.getenv("GOOGLE_API_KEY") or not os.getenv("DATABASE_URL"):
        st.error(
            "Missing `GOOGLE_API_KEY` or `DATABASE_URL`. "
            "Add both in Streamlit Cloud Settings -> Secrets."
        )
        st.stop()

    initial_state = {
        "messages": [HumanMessage(content=sql_input.strip())],
        "query_plan": "",
        "schema_info": "",
        "error_state": False,
        "context": "",
        "sources": [],
        "attempts": 0,
    }

    final_plan = ""
    final_schema = ""
    final_sources = []
    error_blocked = False
    recommendation = ""

    NODE_LABELS = {
        "diagnostics": "Running live EXPLAIN (ANALYZE, BUFFERS) + schema/index inspection via FastMCP...",
        "retriever": "Retrieving official PostgreSQL docs from ChromaDB (139 chunks)...",
        "optimizer": "Synthesizing grounded index recommendation with Gemini fallback chain...",
    }

    with st.status("Executing LangGraph diagnostic workflow...", expanded=True) as status:
        try:
            for event in db_doctor_graph.stream(initial_state):
                for node_name, update in event.items():
                    st.write(f"**Node `{node_name}` completed** — {NODE_LABELS.get(node_name, '')}")
                    if "query_plan" in update:
                        final_plan = update["query_plan"]
                    if "schema_info" in update:
                        final_schema = update["schema_info"]
                    if "sources" in update:
                        final_sources = update["sources"]
                    if "error_state" in update:
                        error_blocked = update["error_state"]
                    if "messages" in update and update["messages"]:
                        recommendation = update["messages"][-1].content

            if error_blocked:
                status.update(label="Blocked by 2-layer read-only security guardrails", state="error")
            else:
                status.update(label="Diagnosis complete", state="complete")
        except Exception as exc:
            status.update(label="Diagnosis failed", state="error")
            st.exception(exc)
            st.stop()

    # --- Output ---
    if error_blocked:
        st.error(recommendation or final_plan)
    else:
        st.subheader("Optimization Recommendation")
        st.markdown(recommendation)

        col1, col2 = st.columns(2)
        with col1:
            with st.expander("Live EXPLAIN (ANALYZE, BUFFERS) Plan", expanded=True):
                st.code(final_plan or "No execution plan returned.", language="text")
        with col2:
            with st.expander("Inspected Schema, Existing Indexes & Table Stats", expanded=False):
                st.code(final_schema or "No schema metadata inspected.", language="text")
            with st.expander("Retrieved Official PostgreSQL Docs (RAG Sources)", expanded=True):
                if final_sources:
                    for src in final_sources:
                        st.markdown(f"- {src}")
                else:
                    st.write("No external sources cited.")
