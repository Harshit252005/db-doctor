import os
import re
from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
from langgraph.graph import StateGraph, START, END

from agents.rag import search_postgres_docs
from agents.state import AgentState
from mcp_server import (
    run_explain_plan,
    inspect_schema,
    list_table_indexes,
    get_table_stats,
)

load_dotenv()


def _build_llm():
    """Builds primary Gemini LLM with automatic fallback models for 503/rate-limit resilience."""
    api_key = os.getenv("GOOGLE_API_KEY")
    primary_name = os.getenv("GEMINI_MODEL", "gemini-3.7-flash")
    fallback_names = [
        m for m in ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash"]
        if m != primary_name
    ]

    primary = ChatGoogleGenerativeAI(
        model=primary_name,
        temperature=0,
        max_retries=1,
        google_api_key=api_key,
    )
    fallbacks = [
        ChatGoogleGenerativeAI(
            model=name,
            temperature=0,
            max_retries=1,
            google_api_key=api_key,
        )
        for name in fallback_names
    ]
    return primary.with_fallbacks(fallbacks)


llm = _build_llm()


def _extract_tables(sql: str) -> list[str]:
    """Extracts table names referenced in FROM / JOIN clauses."""
    matches = re.findall(r"\b(?:FROM|JOIN)\s+([a-zA-Z_][a-zA-Z0-9_]*)", sql, re.IGNORECASE)
    return list(dict.fromkeys(m.lower() for m in matches))


def _content_to_text(content) -> str:
    """Normalizes Gemini response content (str or content-block list) to plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and "text" in item:
                parts.append(item["text"])
            else:
                parts.append(str(item))
        return "\n".join(parts)
    return str(content)


# --- NODE 1: Run Real PostgreSQL Diagnostics via MCP Tools ---
def run_diagnostics_node(state: AgentState):
    """Runs EXPLAIN (ANALYZE, BUFFERS) and inspects schema, indexes, and table stats."""
    print("-> [NODE] Running Diagnostics...")
    user_query = state["messages"][0].content

    plan_output = run_explain_plan(user_query)

    if plan_output.startswith("ERROR:"):
        return {
            "query_plan": plan_output,
            "schema_info": "",
            "error_state": True,
            "messages": [AIMessage(content=f"Security Alert: {plan_output}")],
        }

    schema_blocks = []
    for table in _extract_tables(user_query):
        schema_blocks.append(inspect_schema(table))
        schema_blocks.append(f"Existing Indexes for '{table}':\n{list_table_indexes(table)}")
        schema_blocks.append(get_table_stats(table))

    return {
        "query_plan": plan_output,
        "schema_info": "\n\n".join(schema_blocks) if schema_blocks else "No tables inspected.",
        "error_state": False,
    }


# --- NODE 2: Retrieve Relevant PostgreSQL Docs (RAG) ---
def retrieve_documentation_node(state: AgentState):
    """Searches ChromaDB using both the SQL query and execution plan signals."""
    print("-> [NODE] Retrieving Documentation...")
    user_query = state["messages"][0].content
    plan_output = state.get("query_plan", "")

    rag_query = f"PostgreSQL query optimization:\n{user_query}\nExecution Plan:\n{plan_output[:500]}"
    results = search_postgres_docs(rag_query, k=4)

    docs_content = "\n\n---\n\n".join(doc.page_content for doc in results)
    sources = list(dict.fromkeys(
        doc.metadata.get("source", "local") for doc in results if doc.metadata
    ))

    return {"context": docs_content, "sources": sources}


# --- NODE 3: Generate Optimization Plan ---
def generate_optimization_node(state: AgentState):
    """Uses Gemini + live plan + schema/indexes + retrieved docs to recommend fixes."""
    attempts = state.get("attempts", 0) + 1
    print(f"-> [NODE] Generating Optimization with Gemini (attempt {attempts})...")

    user_query = state["messages"][0].content
    execution_plan = state.get("query_plan", "")
    schema_info = state.get("schema_info", "")
    context = state.get("context", "No external documentation retrieved.")

    retry_hint = ""
    if attempts > 1:
        retry_hint = (
            "\nIMPORTANT: Your previous draft missed concrete SQL. "
            "You MUST include an exact `CREATE INDEX` statement (or explain why existing indexes are optimal)."
        )

    system_prompt = (
        "You are DB-Doctor, a Senior PostgreSQL Database Administrator.\n"
        "Analyze the user's SQL query, live EXPLAIN (ANALYZE, BUFFERS) output, schema/existing indexes, "
        "and the retrieved official PostgreSQL documentation.\n"
        "Respond concisely in 3 sections:\n"
        "1. Bottleneck Analysis (cite actual scan type, rows removed, buffers, and execution time).\n"
        "2. Recommended SQL Fix (exact `CREATE INDEX` statement considering column order for equality vs range filters; "
        "do not suggest indexes that already exist).\n"
        "3. Why This Works (grounded in the PostgreSQL docs provided).\n"
        f"{retry_hint}\n\n"
        f"Retrieved PostgreSQL Documentation:\n{context}"
    )

    prompt_messages = [
        SystemMessage(content=system_prompt),
        HumanMessage(
            content=(
                f"SQL Query:\n{user_query}\n\n"
                f"Live Execution Plan:\n{execution_plan}\n\n"
                f"Schema, Existing Indexes & Table Stats:\n{schema_info}"
            )
        ),
    ]

    response = llm.invoke(prompt_messages)
    clean_text = _content_to_text(response.content)
    return {"messages": [AIMessage(content=clean_text)], "attempts": attempts}


# --- ROUTERS ---
def check_security_router(state: AgentState) -> str:
    if state.get("error_state") is True:
        return "blocked"
    return "safe"


def validate_output_router(state: AgentState) -> str:
    """Cyclic self-check: retry once if response lacks actionable SQL/plan analysis."""
    attempts = state.get("attempts", 0)
    last_text = _content_to_text(state["messages"][-1].content).upper()
    has_actionable = any(tok in last_text for tok in ("CREATE INDEX", "INDEX SCAN", "SEQ SCAN", "OPTIMAL"))

    if not has_actionable and attempts < 2:
        print("-> [ROUTER] Output lacked concrete SQL/analysis; retrying optimizer...")
        return "retry"
    return "done"


# --- BUILD THE CYCLIC GRAPH ---
workflow = StateGraph(AgentState)

workflow.add_node("diagnostics", run_diagnostics_node)
workflow.add_node("retriever", retrieve_documentation_node)
workflow.add_node("optimizer", generate_optimization_node)

workflow.add_edge(START, "diagnostics")
workflow.add_conditional_edges(
    "diagnostics",
    check_security_router,
    {"safe": "retriever", "blocked": END},
)
workflow.add_edge("retriever", "optimizer")
workflow.add_conditional_edges(
    "optimizer",
    validate_output_router,
    {"retry": "optimizer", "done": END},
)

db_doctor_graph = workflow.compile()
