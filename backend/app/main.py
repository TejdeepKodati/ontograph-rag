"""FastAPI server exposing OntoGraph RAG ontology, SPARQL, BM25 runbooks, and LangGraph agent APIs."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.app.agent_graph import OntoGraphAgent
from backend.app.doc_retriever import DocRetriever
from backend.app.kg_store import KGStore

kg_store = KGStore()
doc_retriever = DocRetriever()
agent = OntoGraphAgent(kg_store=kg_store, doc_retriever=doc_retriever)

CURATED_SCENARIOS = [
    {
        "id": "blast-radius-redis",
        "title": "Session Redis Failure Blast Radius",
        "category": "Dependency Blast Radius",
        "question": (
            "If Session Redis Cluster fails in ap-south-1, which microservices, "
            "owning teams, and compliance controls are in the blast radius?"
        ),
        "description": "Traverses reverse ent:dependsOn edges across 3 hops from SessionRedis and merges runbook failover behavior.",
    },
    {
        "id": "compliance-pci-soc2",
        "title": "PCI-DSS & SOC2 Control Audit",
        "category": "Compliance Audit",
        "question": (
            "Which services are subject to PCI-DSS Req 3 or SOC2-CC6, "
            "what engineering teams own them, and what key rotation or encryption rules apply?"
        ),
        "description": "Joins RDF ent:subjectTo and ent:ownedBy triples with the compliance policy matrix and billing SLA runbooks.",
    },
    {
        "id": "incident-041-cascade",
        "title": "INC-2026-041 Root Cause & Mitigation",
        "category": "Incident Root Cause",
        "question": (
            "What caused INC-2026-041, which services were affected, "
            "and which compliance control mitigates recurrence?"
        ),
        "description": "Connects the INC_2026_041 incident entity to affected services, postmortem remediation steps, and ISO27001-A12.",
    },
    {
        "id": "settlement-jwt-hybrid",
        "title": "Transitive Settlement & JWT Key Drift",
        "category": "Multi-Hop Hybrid",
        "question": (
            "How does Nightly Settlement Worker depend on Auth Token Gateway, "
            "and what happens during INC-2026-058 stale JWT signing key events?"
        ),
        "description": "Combines transitive service dependency chains with INC-2026-058 JWKS cache findings.",
    },
]


class TripleCreateRequest(BaseModel):
    subject: str = Field(..., min_length=1, description="Subject URI or local ID (e.g., ent:FraudEngine)")
    predicate: str = Field(..., min_length=1, description="Predicate URI or local ID (e.g., ent:dependsOn)")
    object: str = Field(..., min_length=1, description="Object URI, local ID, or literal value")
    obj_is_literal: bool = Field(default=False, description="True if object should be stored as an RDF literal")


class SparqlRequest(BaseModel):
    query: str = Field(..., min_length=1, description="Read-only SPARQL SELECT query")


class NoteCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, description="Note title")
    content: str = Field(..., min_length=1, description="Markdown note content")
    section: str = Field(default="Engineering Note", description="Optional section heading")


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=1, description="Natural language question for the LangGraph agent")
    openai_api_key: Optional[str] = Field(default=None, description="Optional OpenAI-compatible API key")
    openai_base_url: Optional[str] = Field(default=None, description="Optional OpenAI-compatible base URL")
    openai_model: Optional[str] = Field(default=None, description="Optional model name")


app = FastAPI(
    title="OntoGraph RAG API",
    description="Ontology-grounded Enterprise Knowledge Graph + LangGraph RAG Workbench",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health_check() -> dict:
    """Service health and corpus readiness check."""
    return {
        "status": "ok",
        "service": "ontograph-rag",
        "triple_count": len(kg_store.graph),
        "doc_chunks": len(doc_retriever.chunks),
        "llm_configured": bool(os.getenv("OPENAI_API_KEY", "").strip()),
    }


@app.get("/api/scenarios")
def get_scenarios() -> dict:
    """Return curated multi-hop semantic reasoning scenarios."""
    return {"scenarios": CURATED_SCENARIOS}


@app.get("/api/graph")
def get_graph(kind: Optional[str] = Query(default=None, description="Optional class filter")) -> dict:
    """Return RDF knowledge graph nodes, edges, ontology classes, and triple count."""
    return kg_store.get_graph_summary(kind_filter=kind)


@app.post("/api/triples")
def add_triple(payload: TripleCreateRequest) -> dict:
    """Add a custom RDF triple into the in-memory knowledge graph."""
    try:
        return kg_store.add_triple(
            subject=payload.subject,
            predicate=payload.predicate,
            obj=payload.object,
            obj_is_literal=payload.obj_is_literal,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/sparql")
def execute_sparql(payload: SparqlRequest) -> dict:
    """Execute a read-only SPARQL SELECT query against the RDF graph."""
    try:
        return kg_store.run_sparql(payload.query)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/docs")
def list_docs() -> dict:
    """List indexed markdown runbook chunks and runtime engineering notes."""
    chunks = doc_retriever.list_chunks()
    return {"chunks": chunks, "total_chunks": len(chunks)}


@app.post("/api/docs")
def add_doc_note(payload: NoteCreateRequest) -> dict:
    """Add an in-memory engineering note to the BM25 corpus."""
    try:
        return doc_retriever.add_note(
            title=payload.title,
            content=payload.content,
            section=payload.section,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/query")
def run_agent_query(
    payload: QueryRequest,
    x_openai_key: Optional[str] = Header(default=None),
) -> dict:
    """Run the 4-node LangGraph workflow combining SPARQL/BFS KG retrieval and BM25 runbook RAG."""
    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    api_key = (payload.openai_api_key or x_openai_key or "").strip()
    base_url = (payload.openai_base_url or "").strip()
    model = (payload.openai_model or "").strip()
    return agent.run(
        question=question,
        openai_api_key=api_key,
        openai_base_url=base_url,
        openai_model=model,
    )


# Serve built Angular production bundle in unified container / local production mode
FRONTEND_DIST_DIR = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist" / "frontend" / "browser"
if FRONTEND_DIST_DIR.exists():
    assets_dir = FRONTEND_DIST_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found.")
        candidate = (FRONTEND_DIST_DIR / full_path).resolve()
        if full_path and candidate.is_file() and FRONTEND_DIST_DIR.resolve() in candidate.parents:
            return FileResponse(str(candidate))
        index_file = FRONTEND_DIST_DIR / "index.html"
        if index_file.exists():
            return FileResponse(str(index_file))
        raise HTTPException(status_code=404, detail="Frontend bundle not found.")
