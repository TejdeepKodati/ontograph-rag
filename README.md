# OntoGraph RAG

An **Ontology-Grounded Knowledge Graph + RAG Workbench** combining an RDF/OWL knowledge graph (`rdflib`), read-only SPARQL + multi-hop BFS traversal, a pure-Python Okapi BM25 markdown retriever, and a 4-node **LangGraph** (`StateGraph`) verification pipeline paired with an Angular standalone frontend styled as an *Editorial Knowledge Atlas*.

---

## Architecture

```mermaid
flowchart LR
    UI["Angular 22 Workbench\n(Ask & Trace | Knowledge Graph | SPARQL & Docs)"]
    API["FastAPI Backend (/api/*)"]
    LG["LangGraph StateGraph\n1. plan_query\n2. retrieve_kg\n3. retrieve_docs\n4. verify_and_synthesize"]
    KG["RDF/OWL Store (rdflib)\nenterprise_kg.ttl + BFS + Read-Only SPARQL"]
    DOC["Okapi BM25 Retriever\nMarkdown Runbooks + Runtime Notes"]
    LLM["Optional OpenAI-Compatible Chat API"]

    UI -->|/api/query, /api/graph, /api/sparql, /api/docs| API
    API --> LG
    LG --> KG
    LG --> DOC
    LG -. optional enhancement .-> LLM
```

---

## Core Capabilities

- **4-Node LangGraph `StateGraph` Pipeline**:
  1. `plan_query` — Classifies intent (`dependency_blast_radius`, `compliance_audit`, `incident_root_cause`, `general_hybrid`), resolves live KG entities, and compiles targeted SPARQL `SELECT` + runbook search queries. Works deterministically with zero API keys, and optionally upgrades planning/synthesis when `OPENAI_API_KEY` is provided.
  2. `retrieve_kg` — Executes read-only SPARQL `SELECT` queries alongside semantic multi-hop BFS (`dependsOn`, `affectedService`, `subjectTo`, `ownedBy`, `mitigatedBy`) to map downstream blast radius and compliance obligations.
  3. `retrieve_docs` — Chunks engineering markdown runbooks by section and ranks passages with pure-Python Okapi BM25.
  4. `verify_and_synthesize` — Cross-corroborates RDF triples against retrieved passages, computes a transparent `grounding_score` (`0.0` to `1.0`), flags ungrounded entities, and emits inline `[RDF]` and `[DOC: chunk_id]` citations plus a step-by-step execution trace.
- **Interactive SVG Ontology Explorer**: Filter by ontology class (`Service`, `Database`, `Team`, `ComplianceControl`, `Incident`), inspect connected incoming/outgoing triples, and assert new RDF triples in-memory.
- **Read-Only SPARQL & Corpus Workbench**: Run live `SELECT` queries with mutation guards (`UPDATE`, `DELETE`, `INSERT`, `LOAD`, `DROP`, `CLEAR`, `CREATE` blocked with HTTP 400), browse markdown runbook chunks, and index runtime engineering notes into BM25 in-memory.

---

## Local Setup

### 1. Backend (Python 3.12)

```powershell
# Activate existing venv or create one
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt uvicorn pytest

# Optional: copy .env.example to .env if using an OpenAI-compatible key
copy .env.example .env

# Run FastAPI server on port 8000
uvicorn backend.app.main:app --reload --port 8000
```

### 2. Frontend (Angular 22)

```powershell
cd frontend
npm install
npm start
```

The Angular dev server proxies `/api/*` requests to `http://127.0.0.1:8000` via `frontend/proxy.conf.json`. Open `http://localhost:4200`.

### 3. Production Frontend Build

```powershell
cd frontend
npm run build
```

Production assets output to `frontend/dist/frontend/browser`.

---

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Covers RDF/OWL loading, read-only SPARQL guard enforcement, 3-hop BFS impact traversal, in-memory triple mutations, BM25 runbook chunking & runtime notes, 4-node LangGraph execution & grounding scores, and all FastAPI endpoints.

---

## Docker

Build and serve the compiled Angular SPA and FastAPI backend in a single container:

```bash
docker compose up --build
```

Then visit `http://localhost:8000`.

---

## Vercel Deployment

The repository includes `api/index.py`, root `package.json`, and `vercel.json`:

- **Static SPA**: Built from `frontend/` into `frontend/dist/frontend/browser`.
- **Serverless Python API**: Requests matching `/api/(.*)` route to `/api/index.py` (exposing `backend.app.main:app`).
- **Stateless Serverless Safety**: All runtime RDF triple assertions and engineering note additions remain in-memory so read-only serverless filesystems never fail.
