"""LangGraph 4-node semantic ontology + RAG workflow (plan -> KG -> docs -> verify & synthesize)."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, TypedDict

import httpx
from langgraph.graph import END, START, StateGraph

from backend.app.doc_retriever import DocRetriever, tokenize
from backend.app.kg_store import KGStore

ENTITY_ALIASES: dict[str, list[str]] = {
    "SessionRedis": ["redis", "session redis", "session cluster"],
    "LedgerPostgres": ["postgres", "postgresql", "ledger db", "ledger postgres"],
    "AuditWarehouse": ["warehouse", "audit warehouse", "audit event"],
    "ApiGateway": ["api gateway", "api edge", "edge gateway", "apigateway"],
    "AuthGateway": ["auth gateway", "auth token", "jwt", "jwks", "token gateway", "authgateway"],
    "RateLimiter": ["rate limiter", "ratelimiter", "rate limit"],
    "BillingService": ["billing", "invoicing", "billingservice"],
    "SettlementWorker": ["settlement", "nightly settlement", "settlementworker"],
    "ComplianceReporter": ["compliance reporter", "audit reporter", "compliancereporter"],
    "IdentityTeam": ["identity team", "identity platform", "#oncall-identity"],
    "PaymentsTeam": ["payments team", "payments core", "#oncall-payments"],
    "PlatformInfraTeam": ["infra team", "platform infra", "platform infrastructure", "#oncall-infra"],
    "SOC2_CC6": ["soc2", "soc2-cc6", "cc6", "token rotation", "access review"],
    "PCI_DSS_3": ["pci", "pci-dss", "req 3", "ledger encryption"],
    "ISO27001_A12": ["iso27001", "iso-27001", "a12", "failover & backup", "chaos drill"],
    "INC_2026_041": ["inc-2026-041", "inc_2026_041", "041", "failover stall"],
    "INC_2026_058": ["inc-2026-058", "inc_2026_058", "058", "stale jwt", "signing key"],
}


class AgentState(TypedDict):
    """Typed state flowing across the 4 LangGraph reasoning nodes."""

    question: str
    openai_api_key: str
    openai_base_url: str
    openai_model: str
    intent: str
    target_entities: list[str]
    sparql_query: str
    doc_query: str
    sparql_result: dict[str, Any]
    bfs_result: dict[str, Any]
    kg_triples: list[dict[str, Any]]
    retrieved_chunks: list[dict[str, Any]]
    verified_triples: list[dict[str, Any]]
    unverified_claims: list[str]
    grounding_score: float
    answer: str
    mode: str
    trace_steps: list[dict[str, Any]]


def _extract_candidate_proper_terms(question: str) -> list[str]:
    """Identify capitalized or code-like entity mentions in the question for gap detection."""
    candidates: list[str] = []
    patterns = [
        r"\bINC[-_]\d{4}[-_]\d+\b",
        r"\b[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+\b",
        r"\b(?:SOC2[-_]?CC\d+|PCI[-_]?DSS(?:[-_\s]Req\s*\d+)?|ISO27001[-_]?A\d+)\b",
    ]
    for pat in patterns:
        for match in re.findall(pat, question):
            if match not in candidates:
                candidates.append(match)
    return candidates


class OntoGraphAgent:
    """Compiled LangGraph 4-node hybrid RDF + BM25 reasoning pipeline."""

    def __init__(self, kg_store: KGStore, doc_retriever: DocRetriever) -> None:
        self.kg_store = kg_store
        self.doc_retriever = doc_retriever
        self.graph = self._build_graph()

    def _build_graph(self):
        builder = StateGraph(AgentState)
        builder.add_node("plan_query", self._plan_query_node)
        builder.add_node("retrieve_kg", self._retrieve_kg_node)
        builder.add_node("retrieve_docs", self._retrieve_docs_node)
        builder.add_node("verify_and_synthesize", self._verify_and_synthesize_node)

        builder.add_edge(START, "plan_query")
        builder.add_edge("plan_query", "retrieve_kg")
        builder.add_edge("retrieve_kg", "retrieve_docs")
        builder.add_edge("retrieve_docs", "verify_and_synthesize")
        builder.add_edge("verify_and_synthesize", END)
        return builder.compile()

    def _detect_entities_and_intent(self, question: str) -> tuple[str, list[str], dict[str, dict[str, str]]]:
        q_lower = question.lower()
        catalog = self.kg_store.list_entity_catalog()
        catalog_by_id = {item["id"]: item for item in catalog}

        matched_ids: list[str] = []

        # 1. Exact ID or label substring match against live KG catalog
        for item in catalog:
            eid = item["id"]
            label = item["label"]
            eid_norm = eid.lower().replace("_", "-")
            if (
                re.search(rf"\b{re.escape(eid.lower())}\b", q_lower)
                or re.search(rf"\b{re.escape(eid_norm)}\b", q_lower)
                or (len(label) > 3 and label.lower() in q_lower)
            ):
                if eid not in matched_ids:
                    matched_ids.append(eid)

        # 2. Alias hints for common shorthand terms
        for eid, aliases in ENTITY_ALIASES.items():
            if eid not in catalog_by_id:
                continue
            for alias in aliases:
                if alias in q_lower and eid not in matched_ids:
                    matched_ids.append(eid)
                    break

        # 3. Intent classification
        has_incident = bool(re.search(r"\binc[-_]\d{4}[-_]\d+\b", q_lower)) or any(
            kw in q_lower
            for kw in ["incident", "postmortem", "root cause", "caused", "sev-1", "sev-2", "remediation", "stale jwt", "failover stall"]
        )
        has_compliance = any(
            kw in q_lower
            for kw in ["compliance", "audit", "soc2", "pci", "iso27001", "control", "encryption", "rotation", "subject to", "regulatory"]
        )
        has_blast = any(
            kw in q_lower
            for kw in ["blast radius", "fail", "fails", "impact", "depend", "downstream", "upstream", "cascade", "transitive", "degrade"]
        )

        if has_incident and not ("blast radius" in q_lower and "inc" not in q_lower):
            intent = "incident_root_cause"
        elif has_compliance and not has_blast:
            intent = "compliance_audit"
        elif has_blast:
            intent = "dependency_blast_radius"
        elif has_compliance:
            intent = "compliance_audit"
        else:
            intent = "general_hybrid"

        return intent, matched_ids, catalog_by_id

    def _build_sparql_query(
        self,
        intent: str,
        target_entities: list[str],
        catalog_by_id: dict[str, dict[str, str]],
        unknown_terms: list[str] | None = None,
    ) -> str:
        prefix = "PREFIX ent: <http://example.org/enterprise#>\nPREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
        valid_targets = [eid for eid in target_entities if eid in catalog_by_id]
        if not valid_targets and unknown_terms:
            safe_unknowns = [re.sub(r"[^A-Za-z0-9_]", "_", term) for term in unknown_terms]
            valid_targets = safe_unknowns
        values_clause = (
            "VALUES ?target { " + " ".join(f"ent:{eid}" for eid in valid_targets) + " }"
            if valid_targets
            else ""
        )

        if intent == "incident_root_cause":
            filter_block = (
                f"{values_clause}\n  FILTER(?incident = ?target || ?service = ?target || ?control = ?target)"
                if values_clause
                else ""
            )
            return (
                prefix
                + "SELECT DISTINCT ?incident ?incidentLabel ?severity ?serviceLabel ?controlLabel ?teamLabel\n"
                + "WHERE {\n"
                + "  ?incident a ent:Incident ;\n"
                + "            rdfs:label ?incidentLabel ;\n"
                + "            ent:affectedService ?service .\n"
                + "  ?service rdfs:label ?serviceLabel .\n"
                + "  OPTIONAL { ?incident ent:severity ?severity . }\n"
                + "  OPTIONAL { ?incident ent:mitigatedBy ?control . ?control rdfs:label ?controlLabel . }\n"
                + "  OPTIONAL { ?service ent:ownedBy ?team . ?team rdfs:label ?teamLabel . }\n"
                + (f"  {filter_block}\n" if filter_block else "")
                + "} ORDER BY ?incidentLabel ?serviceLabel"
            )

        if intent == "compliance_audit":
            filter_block = (
                f"{values_clause}\n  FILTER(?control = ?target || ?service = ?target || ?team = ?target)"
                if values_clause
                else ""
            )
            return (
                prefix
                + "SELECT DISTINCT ?control ?controlLabel ?auditFrequency ?serviceLabel ?teamLabel ?oncallChannel\n"
                + "WHERE {\n"
                + "  ?service ent:subjectTo ?control .\n"
                + "  ?service rdfs:label ?serviceLabel .\n"
                + "  ?control rdfs:label ?controlLabel .\n"
                + "  OPTIONAL { ?control ent:auditFrequency ?auditFrequency . }\n"
                + "  OPTIONAL {\n"
                + "    ?service ent:ownedBy ?team .\n"
                + "    ?team rdfs:label ?teamLabel .\n"
                + "    OPTIONAL { ?team ent:oncallChannel ?oncallChannel . }\n"
                + "  }\n"
                + (f"  {filter_block}\n" if filter_block else "")
                + "} ORDER BY ?controlLabel ?serviceLabel"
            )

        if intent == "dependency_blast_radius":
            if values_clause:
                return (
                    prefix
                    + "SELECT DISTINCT ?targetLabel ?dependentLabel ?teamLabel ?controlLabel\n"
                    + "WHERE {\n"
                    + f"  {values_clause}\n"
                    + "  ?target rdfs:label ?targetLabel .\n"
                    + "  {\n"
                    + "    ?dependent ent:dependsOn+ ?target .\n"
                    + "  } UNION {\n"
                    + "    ?target ent:dependsOn+ ?dependent .\n"
                    + "  }\n"
                    + "  ?dependent rdfs:label ?dependentLabel .\n"
                    + "  OPTIONAL { ?dependent ent:ownedBy ?team . ?team rdfs:label ?teamLabel . }\n"
                    + "  OPTIONAL { ?dependent ent:subjectTo ?control . ?control rdfs:label ?controlLabel . }\n"
                    + "} ORDER BY ?targetLabel ?dependentLabel"
                )
            return (
                prefix
                + "SELECT DISTINCT ?serviceLabel ?dependsOnLabel ?teamLabel ?controlLabel\n"
                + "WHERE {\n"
                + "  ?service ent:dependsOn ?dep .\n"
                + "  ?service rdfs:label ?serviceLabel .\n"
                + "  ?dep rdfs:label ?dependsOnLabel .\n"
                + "  OPTIONAL { ?service ent:ownedBy ?team . ?team rdfs:label ?teamLabel . }\n"
                + "  OPTIONAL { ?service ent:subjectTo ?control . ?control rdfs:label ?controlLabel . }\n"
                + "} ORDER BY ?serviceLabel ?dependsOnLabel"
            )

        # general_hybrid
        if values_clause:
            return (
                prefix
                + "SELECT DISTINCT ?subjectLabel ?predicateLabel ?objectLabel\n"
                + "WHERE {\n"
                + f"  {values_clause}\n"
                + "  {\n"
                + "    ?target ?pred ?obj .\n"
                + "    ?target rdfs:label ?subjectLabel .\n"
                + "    ?obj rdfs:label ?objectLabel .\n"
                + "  } UNION {\n"
                + "    ?subj ?pred ?target .\n"
                + "    ?subj rdfs:label ?subjectLabel .\n"
                + "    ?target rdfs:label ?objectLabel .\n"
                + "  }\n"
                + "  OPTIONAL { ?pred rdfs:label ?pLabel . }\n"
                + "  BIND(COALESCE(?pLabel, STRAFTER(STR(?pred), \"#\")) AS ?predicateLabel)\n"
                + "  FILTER(?pred != rdf:type && ?pred != rdfs:label)\n"
                + "} ORDER BY ?subjectLabel ?predicateLabel"
            )

        return (
            prefix
            + "SELECT DISTINCT ?serviceLabel ?tier ?teamLabel ?controlLabel\n"
            + "WHERE {\n"
            + "  ?service a ent:Service ;\n"
            + "           rdfs:label ?serviceLabel .\n"
            + "  OPTIONAL { ?service ent:tier ?tier . }\n"
            + "  OPTIONAL { ?service ent:ownedBy ?team . ?team rdfs:label ?teamLabel . }\n"
            + "  OPTIONAL { ?service ent:subjectTo ?control . ?control rdfs:label ?controlLabel . }\n"
            + "} ORDER BY ?tier ?serviceLabel"
        )

    def _call_openai_chat(
        self,
        api_key: str,
        base_url: str,
        model: str,
        messages: list[dict[str, str]],
        temperature: float = 0.1,
    ) -> str | None:
        """Optional OpenAI-compatible chat completion helper with safe fallback."""
        if not api_key:
            return None
        endpoint = base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model or "gpt-4o-mini",
            "messages": messages,
            "temperature": temperature,
        }
        try:
            with httpx.Client(timeout=12.0) as client:
                resp = client.post(endpoint, headers=headers, json=payload)
                if resp.status_code != 200:
                    return None
                data = resp.json()
                return data["choices"][0]["message"]["content"].strip()
        except Exception:
            return None

    def _plan_query_node(self, state: AgentState) -> dict[str, Any]:
        start = time.perf_counter()
        question = state["question"].strip()
        intent, target_entities, catalog_by_id = self._detect_entities_and_intent(question)
        unknown_terms = [] if target_entities else _extract_candidate_proper_terms(question)
        sparql_query = self._build_sparql_query(intent, target_entities, catalog_by_id, unknown_terms)

        entity_labels = [catalog_by_id[eid]["label"] for eid in target_entities if eid in catalog_by_id]
        doc_query = f"{question} {' '.join(entity_labels)}".strip()

        mode = "deterministic"
        llm_note = "Deterministic semantic planner"
        api_key = state.get("openai_api_key") or os.getenv("OPENAI_API_KEY", "").strip()
        base_url = state.get("openai_base_url") or os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
        model = state.get("openai_model") or os.getenv("OPENAI_MODEL", "gpt-4o-mini")

        if api_key:
            catalog_preview = ", ".join(f"{c['id']} ({c['kind']})" for c in catalog_by_id.values())
            plan_prompt = (
                "You are a query planner for an enterprise RDF knowledge graph.\n"
                f"Entities: {catalog_preview}\n"
                "Return strict JSON with keys: intent (one of dependency_blast_radius, compliance_audit, "
                "incident_root_cause, general_hybrid), doc_query (search keywords), sparql_query (optional read-only SELECT).\n"
                f"Question: {question}"
            )
            llm_raw = self._call_openai_chat(
                api_key,
                base_url,
                model,
                [{"role": "user", "content": plan_prompt}],
            )
            if llm_raw:
                try:
                    cleaned_json = re.sub(r"^```(?:json)?|```$", "", llm_raw.strip(), flags=re.MULTILINE).strip()
                    parsed = json.loads(cleaned_json)
                    if parsed.get("intent") in {
                        "dependency_blast_radius",
                        "compliance_audit",
                        "incident_root_cause",
                        "general_hybrid",
                    }:
                        intent = parsed["intent"]
                    if isinstance(parsed.get("doc_query"), str) and parsed["doc_query"].strip():
                        doc_query = parsed["doc_query"].strip()
                    candidate_sparql = parsed.get("sparql_query")
                    if isinstance(candidate_sparql, str) and candidate_sparql.strip():
                        self.kg_store.validate_readonly_sparql(candidate_sparql)
                        sparql_query = candidate_sparql.strip()
                    mode = "llm_enhanced"
                    llm_note = f"LLM-assisted query plan ({model})"
                except Exception:
                    llm_note = "LLM unavailable or invalid plan; deterministic fallback active"

        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        trace_step = {
            "node": "plan_query",
            "status": "completed",
            "duration_ms": duration_ms,
            "summary": f"Intent='{intent}', targets={target_entities or ['<auto>']} ({llm_note})",
            "details": {
                "intent": intent,
                "target_entities": target_entities,
                "doc_query": doc_query,
                "mode": mode,
            },
        }
        return {
            "intent": intent,
            "target_entities": target_entities,
            "sparql_query": sparql_query,
            "doc_query": doc_query,
            "mode": mode,
            "trace_steps": list(state.get("trace_steps", [])) + [trace_step],
        }

    def _retrieve_kg_node(self, state: AgentState) -> dict[str, Any]:
        start = time.perf_counter()
        sparql_query = state["sparql_query"]
        try:
            sparql_result = self.kg_store.run_sparql(sparql_query)
        except ValueError as exc:
            sparql_result = {"columns": [], "rows": [], "row_count": 0, "elapsed_ms": 0.0, "error": str(exc)}

        target_entities = list(state.get("target_entities", []))
        unknown_terms = [] if target_entities else _extract_candidate_proper_terms(state["question"])
        # If no explicit entity matched and no unknown proper entity was asked, infer from SPARQL rows
        if not target_entities and not unknown_terms and sparql_result.get("rows"):
            catalog_ids = {item["id"] for item in self.kg_store.list_entity_catalog()}
            for row in sparql_result["rows"][:4]:
                for val in row.values():
                    short = val.replace("ent:", "")
                    if short in catalog_ids and short not in target_entities:
                        target_entities.append(short)

        # Fallback: if user question mentioned an unknown term (like QuantumDB) and no targets exist, keep empty!
        bfs_merged: dict[str, Any] = {
            "start_nodes": [],
            "visited_nodes": [],
            "triples": [],
            "paths": [],
            "impacted_services": [],
            "compliance_obligations": [],
            "owning_teams": [],
            "related_incidents": [],
        }
        seen_nodes: set[str] = set()
        seen_triples: set[tuple[str, str, str]] = set()
        seen_paths: set[str] = set()
        bucket_seen: dict[str, set[str]] = {
            "impacted_services": set(),
            "compliance_obligations": set(),
            "owning_teams": set(),
            "related_incidents": set(),
        }

        for eid in target_entities[:3]:
            try:
                bfs = self.kg_store.bfs_impact_paths(eid, max_hops=3)
            except ValueError:
                continue
            bfs_merged["start_nodes"].append(bfs["start_node"])
            for node in bfs["visited_nodes"]:
                if node["id"] not in seen_nodes:
                    seen_nodes.add(node["id"])
                    bfs_merged["visited_nodes"].append(node)
            for t in bfs["triples"]:
                key = (t["subject"], t["predicate"], t["object"])
                if key not in seen_triples:
                    seen_triples.add(key)
                    bfs_merged["triples"].append(t)
            for p in bfs["paths"]:
                if p not in seen_paths:
                    seen_paths.add(p)
                    bfs_merged["paths"].append(p)
            for bucket in bucket_seen:
                for item in bfs[bucket]:
                    if item["id"] not in bucket_seen[bucket]:
                        bucket_seen[bucket].add(item["id"])
                        bfs_merged[bucket].append(item)

        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        trace_step = {
            "node": "retrieve_kg",
            "status": "completed",
            "duration_ms": duration_ms,
            "summary": (
                f"SPARQL returned {sparql_result.get('row_count', 0)} rows; "
                f"BFS traversed {len(bfs_merged['triples'])} RDF triples across {len(bfs_merged['visited_nodes'])} nodes."
            ),
            "details": {
                "sparql_rows": sparql_result.get("row_count", 0),
                "bfs_triples": len(bfs_merged["triples"]),
                "visited_nodes": [n["id"] for n in bfs_merged["visited_nodes"]],
                "compliance_controls": [c["id"] for c in bfs_merged["compliance_obligations"]],
            },
        }
        return {
            "sparql_result": sparql_result,
            "bfs_result": bfs_merged,
            "kg_triples": bfs_merged["triples"],
            "trace_steps": list(state.get("trace_steps", [])) + [trace_step],
        }

    def _retrieve_docs_node(self, state: AgentState) -> dict[str, Any]:
        start = time.perf_counter()
        chunks = self.doc_retriever.search(state["doc_query"], top_k=4)
        if len(chunks) < 2:
            fallback_chunks = self.doc_retriever.search(state["question"], top_k=4)
            seen_ids = {c["chunk_id"] for c in chunks}
            for ch in fallback_chunks:
                if ch["chunk_id"] not in seen_ids:
                    chunks.append(ch)
                    seen_ids.add(ch["chunk_id"])
            chunks = chunks[:4]

        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        top_score = chunks[0]["score"] if chunks else 0.0
        trace_step = {
            "node": "retrieve_docs",
            "status": "completed",
            "duration_ms": duration_ms,
            "summary": f"BM25 retrieved {len(chunks)} runbook sections (top score={top_score}).",
            "details": {
                "chunk_ids": [c["chunk_id"] for c in chunks],
                "top_score": top_score,
            },
        }
        return {
            "retrieved_chunks": chunks,
            "trace_steps": list(state.get("trace_steps", [])) + [trace_step],
        }

    def _verify_and_synthesize_node(self, state: AgentState) -> dict[str, Any]:
        start = time.perf_counter()
        question = state["question"]
        intent = state["intent"]
        kg_triples = state.get("kg_triples", [])
        bfs_result = state.get("bfs_result", {})
        sparql_result = state.get("sparql_result", {})
        chunks = state.get("retrieved_chunks", [])

        # Build searchable text index per chunk for RDF <-> DOC alignment
        chunk_texts = [
            (
                ch["chunk_id"],
                f"{ch['doc_title']} {ch['section']} {ch['content']}".lower(),
            )
            for ch in chunks
        ]

        verified_triples: list[dict[str, Any]] = []
        corroborated_count = 0

        for triple in kg_triples:
            s_id = triple["subject"].lower()
            s_lbl = triple["subject_label"].lower()
            o_id = triple["object"].lower()
            o_lbl = triple["object_label"].lower()

            supporting_chunks: list[str] = []
            for chunk_id, text in chunk_texts:
                s_match = (s_id in text) or (s_lbl in text) or any(tok in text for tok in tokenize(s_lbl) if len(tok) > 3)
                o_match = (o_id in text) or (o_lbl in text) or any(tok in text for tok in tokenize(o_lbl) if len(tok) > 3)
                if s_match and o_match:
                    supporting_chunks.append(chunk_id)

            corroborated = len(supporting_chunks) > 0
            if corroborated:
                corroborated_count += 1

            verified_triples.append(
                {
                    **triple,
                    "verified_in_kg": True,
                    "corroborated_by_docs": corroborated,
                    "supporting_chunks": supporting_chunks,
                    "evidence_badge": "RDF+DOC" if corroborated else "RDF",
                }
            )

        # Detect any named entities in question absent from both KG and docs
        unverified_claims: list[str] = []
        catalog_tokens = {
            item["id"].lower().replace("_", "-") for item in self.kg_store.list_entity_catalog()
        } | {item["label"].lower() for item in self.kg_store.list_entity_catalog()}

        all_doc_blob = " ".join(text for _, text in chunk_texts)
        for cand in _extract_candidate_proper_terms(question):
            cand_norm = cand.lower().replace("_", "-")
            in_kg = any(cand_norm in tok or tok in cand_norm for tok in catalog_tokens)
            in_docs = cand.lower() in all_doc_blob or cand_norm in all_doc_blob
            if not in_kg and not in_docs:
                unverified_claims.append(
                    f"Entity '{cand}' is not grounded in the enterprise RDF knowledge graph or indexed runbooks."
                )

        if not kg_triples and not sparql_result.get("rows") and not chunks:
            unverified_claims.append(
                "No supporting RDF triples or runbook sections matched this query."
            )

        # Compute deterministic grounding score [0.0, 1.0]
        kg_evidence_units = len(kg_triples) + min(len(sparql_result.get("rows", [])), 3)
        kg_factor = min(1.0, kg_evidence_units / 3.0)
        doc_factor = min(1.0, len(chunks) / 2.0)
        if verified_triples:
            corrob_factor = min(1.0, corroborated_count / max(1, min(len(verified_triples), 4)))
        else:
            corrob_factor = 0.0
        penalty = min(0.6, 0.2 * len(unverified_claims))
        raw_score = (0.45 * kg_factor) + (0.30 * doc_factor) + (0.25 * corrob_factor) - penalty
        grounding_score = round(max(0.0, min(1.0, raw_score)), 2)

        # Synthesize grounded answer (LLM-enhanced if configured, else deterministic)
        answer: str | None = None
        mode = state.get("mode", "deterministic")
        api_key = state.get("openai_api_key") or os.getenv("OPENAI_API_KEY", "").strip()
        base_url = state.get("openai_base_url") or os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
        model = state.get("openai_model") or os.getenv("OPENAI_MODEL", "gpt-4o-mini")

        if api_key and (verified_triples or chunks):
            triples_ctx = "\n".join(
                f"- {t['subject_label']} ({t['subject']}) --[{t['predicate']}]--> {t['object_label']} ({t['object']})"
                for t in verified_triples[:14]
            )
            docs_ctx = "\n".join(
                f"- [{c['chunk_id']}] {c['doc_title']} / {c['section']}: {c['content']}"
                for c in chunks
            )
            synth_prompt = (
                "Synthesize a concise, factual engineering answer using ONLY the verified RDF triples and runbook chunks below. "
                "Cite structured facts inline with [RDF] and document passages with [DOC: chunk_id]. "
                "If anything is missing, state the gap explicitly.\n\n"
                f"Question: {question}\n"
                f"Intent: {intent}\n"
                f"RDF Triples:\n{triples_ctx or 'None'}\n\n"
                f"Runbook Chunks:\n{docs_ctx or 'None'}"
            )
            llm_answer = self._call_openai_chat(
                api_key,
                base_url,
                model,
                [{"role": "user", "content": synth_prompt}],
            )
            if llm_answer:
                answer = llm_answer
                mode = "llm_enhanced"

        if not answer:
            answer = self._deterministic_synthesis(
                question=question,
                intent=intent,
                bfs_result=bfs_result,
                sparql_result=sparql_result,
                verified_triples=verified_triples,
                chunks=chunks,
                unverified_claims=unverified_claims,
            )

        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        trace_step = {
            "node": "verify_and_synthesize",
            "status": "completed",
            "duration_ms": duration_ms,
            "summary": (
                f"Verified {len(verified_triples)} RDF triples ({corroborated_count} corroborated by docs); "
                f"grounding_score={grounding_score:.2f}; unverified={len(unverified_claims)}."
            ),
            "details": {
                "grounding_score": grounding_score,
                "verified_triple_count": len(verified_triples),
                "corroborated_count": corroborated_count,
                "unverified_claims": unverified_claims,
                "mode": mode,
            },
        }
        return {
            "verified_triples": verified_triples,
            "unverified_claims": unverified_claims,
            "grounding_score": grounding_score,
            "answer": answer,
            "mode": mode,
            "trace_steps": list(state.get("trace_steps", [])) + [trace_step],
        }

    def _deterministic_synthesis(
        self,
        question: str,
        intent: str,
        bfs_result: dict[str, Any],
        sparql_result: dict[str, Any],
        verified_triples: list[dict[str, Any]],
        chunks: list[dict[str, Any]],
        unverified_claims: list[str],
    ) -> str:
        if not verified_triples and not sparql_result.get("rows") and not chunks:
            gap_note = unverified_claims[0] if unverified_claims else "Insufficient knowledge graph or runbook evidence."
            return (
                f"Unable to verify a grounded answer for \"{question}\". "
                f"{gap_note} Add the missing RDF triples or engineering runbook notes to ground this query."
            )

        lines: list[str] = []
        services = bfs_result.get("impacted_services", [])
        controls = bfs_result.get("compliance_obligations", [])
        teams = bfs_result.get("owning_teams", [])
        incidents = bfs_result.get("related_incidents", [])
        start_nodes = bfs_result.get("start_nodes", [])

        if intent == "dependency_blast_radius":
            focus_names = ", ".join(n["label"] for n in start_nodes) or "the queried component"
            if services:
                svc_list = ", ".join(f"{s['label']} (hop {s['hop']})" for s in services)
                lines.append(
                    f"**Blast Radius from {focus_names}**: Multi-hop RDF dependency traversal identifies impacted services: {svc_list} [RDF]."
                )
            elif verified_triples:
                sample = "; ".join(
                    f"{t['subject_label']} {t['predicate_label']} {t['object_label']}"
                    for t in verified_triples[:4]
                )
                lines.append(f"**Dependency Graph Findings**: {sample} [RDF].")

            if teams:
                team_str = ", ".join(
                    f"{t['label']} ({t['metadata'].get('oncallChannel', 'oncall')})"
                    for t in teams
                )
                lines.append(f"**Owning Teams & Escalation**: {team_str} [RDF].")
            if controls:
                ctrl_str = ", ".join(c["label"] for c in controls)
                lines.append(f"**Compliance Obligations Affected**: {ctrl_str} [RDF].")
            if incidents:
                inc_str = ", ".join(i["label"] for i in incidents)
                lines.append(f"**Historical Precedent**: Related incidents in graph: {inc_str} [RDF].")

        elif intent == "compliance_audit":
            rows = sparql_result.get("rows", [])
            if rows:
                by_ctrl: dict[str, list[str]] = {}
                for r in rows:
                    ctrl_lbl = r.get("controlLabel") or r.get("control") or "Control"
                    svc_lbl = r.get("serviceLabel", "")
                    team_lbl = r.get("teamLabel", "")
                    chan = r.get("oncallChannel", "")
                    freq = r.get("auditFrequency", "")
                    entry = svc_lbl
                    if team_lbl:
                        entry += f" ({team_lbl}{', ' + chan if chan else ''})"
                    key = f"{ctrl_lbl} [{freq}]" if freq else ctrl_lbl
                    by_ctrl.setdefault(key, [])
                    if entry and entry not in by_ctrl[key]:
                        by_ctrl[key].append(entry)
                summary_parts = [f"{k}: {', '.join(v)}" for k, v in by_ctrl.items()]
                lines.append(
                    f"**Compliance Control Matrix**: {'; '.join(summary_parts)} [RDF]."
                )
            elif controls or services:
                ctrl_str = ", ".join(c["label"] for c in controls)
                svc_str = ", ".join(s["label"] for s in services)
                lines.append(
                    f"**Compliance Scope**: Controls ({ctrl_str or 'see triples'}) apply across {svc_str or 'linked services'} [RDF]."
                )

        elif intent == "incident_root_cause":
            rows = sparql_result.get("rows", [])
            if rows:
                inc_names = sorted({r.get("incidentLabel", "") for r in rows if r.get("incidentLabel")})
                sev_set = sorted({r.get("severity", "") for r in rows if r.get("severity")})
                svc_names = sorted({r.get("serviceLabel", "") for r in rows if r.get("serviceLabel")})
                ctrl_names = sorted({r.get("controlLabel", "") for r in rows if r.get("controlLabel")})
                team_names = sorted({r.get("teamLabel", "") for r in rows if r.get("teamLabel")})
                lines.append(
                    f"**Incident Topology**: {', '.join(inc_names)} ({', '.join(sev_set) or 'recorded severity'}) "
                    f"directly affected {', '.join(svc_names)} and is mitigated by {', '.join(ctrl_names) or 'linked controls'} [RDF]."
                )
                if team_names:
                    lines.append(f"**Responsible Teams**: {', '.join(team_names)} [RDF].")
            if services:
                downstream = ", ".join(f"{s['label']} (hop {s['hop']})" for s in services)
                lines.append(f"**Extended Graph Impact**: Connected services in BFS radius include {downstream} [RDF].")

        else:
            if verified_triples:
                rel_summary = "; ".join(
                    f"{t['subject_label']} {t['predicate_label']} {t['object_label']}"
                    for t in verified_triples[:5]
                )
                lines.append(f"**Knowledge Graph Context**: {rel_summary} [RDF].")
            elif sparql_result.get("rows"):
                lines.append(
                    f"**Knowledge Graph Query**: Returned {len(sparql_result['rows'])} structured records matching the query [RDF]."
                )

        if chunks:
            doc_highlights = []
            for ch in chunks[:2]:
                raw_text = ch["content"].replace("\n", " ").strip()
                cleaned = re.sub(r"(?:^|\s)(\d+)\.\s+", r" (\1) ", raw_text).strip()
                first_sentence = re.split(r"(?<=[.!?])\s+", cleaned)[0]
                if len(first_sentence) > 220:
                    first_sentence = first_sentence[:217].rstrip() + "..."
                doc_highlights.append(f"{first_sentence} [DOC: {ch['chunk_id']}]")
            lines.append("**Runbook Evidence**: " + " ".join(doc_highlights))

        if unverified_claims:
            lines.append("**Verification Caveat**: " + " ".join(unverified_claims))

        return "\n\n".join(lines)

    def run(
        self,
        question: str,
        openai_api_key: str = "",
        openai_base_url: str = "",
        openai_model: str = "",
    ) -> dict[str, Any]:
        """Execute the 4-node LangGraph workflow and return structured grounded output."""
        initial_state: AgentState = {
            "question": question,
            "openai_api_key": openai_api_key,
            "openai_base_url": openai_base_url,
            "openai_model": openai_model,
            "intent": "",
            "target_entities": [],
            "sparql_query": "",
            "doc_query": "",
            "sparql_result": {},
            "bfs_result": {},
            "kg_triples": [],
            "retrieved_chunks": [],
            "verified_triples": [],
            "unverified_claims": [],
            "grounding_score": 0.0,
            "answer": "",
            "mode": "deterministic",
            "trace_steps": [],
        }
        final_state = self.graph.invoke(initial_state)
        return {
            "question": final_state["question"],
            "intent": final_state["intent"],
            "target_entities": final_state["target_entities"],
            "answer": final_state["answer"],
            "grounding_score": final_state["grounding_score"],
            "verified_triples": final_state["verified_triples"],
            "unverified_claims": final_state["unverified_claims"],
            "retrieved_chunks": final_state["retrieved_chunks"],
            "sparql_executed": final_state["sparql_query"],
            "sparql_result": final_state["sparql_result"],
            "bfs_impact": final_state["bfs_result"],
            "trace_steps": final_state["trace_steps"],
            "mode": final_state["mode"],
        }
