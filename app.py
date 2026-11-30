import json
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from langchain_core.messages import HumanMessage

from agents.graph import db_doctor_graph

app = FastAPI(title="DB-Doctor API", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class QueryRequest(BaseModel):
    query: str


def _build_initial_state(query: str) -> dict:
    return {
        "messages": [HumanMessage(content=query)],
        "query_plan": "",
        "schema_info": "",
        "error_state": False,
        "context": "",
        "sources": [],
        "attempts": 0,
    }


@app.get("/")
@app.head("/")
@app.get("/health")
def health_check():
    return {"status": "ok", "message": "DB-Doctor API is active"}


@app.post("/diagnose")
@app.post("/api/v1/agent/invoke")
async def run_diagnostics(request: QueryRequest):
    try:
        final_state = await db_doctor_graph.ainvoke(_build_initial_state(request.query))
        ai_response = final_state["messages"][-1].content
        return {
            "input_query": request.query,
            "execution_plan": final_state.get("query_plan", ""),
            "schema_info": final_state.get("schema_info", ""),
            "error_blocked": final_state.get("error_state", False),
            "sources": final_state.get("sources", []),
            "recommendation": ai_response,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/v1/agent/stream")
async def stream_diagnostics(request: QueryRequest):
    """Streams real-time LangGraph node transitions over Server-Sent Events (SSE)."""
    async def event_generator():
        try:
            async for event in db_doctor_graph.astream(
                _build_initial_state(request.query), stream_mode="updates"
            ):
                for node_name, node_output in event.items():
                    payload = {"node": node_name}
                    if "query_plan" in node_output:
                        payload["query_plan"] = node_output["query_plan"]
                    if "error_state" in node_output:
                        payload["error_blocked"] = node_output["error_state"]
                    if "sources" in node_output:
                        payload["sources"] = node_output["sources"]
                    if "messages" in node_output and node_output["messages"]:
                        payload["recommendation"] = node_output["messages"][-1].content
                    yield f"data: {json.dumps(payload)}\n\n"
            yield "data: {\"node\": \"complete\"}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'node': 'error', 'detail': str(e)})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")
