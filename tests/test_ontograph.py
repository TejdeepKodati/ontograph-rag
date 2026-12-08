"""Comprehensive pytest suite for OntoGraph RAG KG, BM25 retriever, LangGraph agent, and FastAPI API."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app import main as app_main
from backend.app.agent_graph import OntoGraphAgent
from backend.app.doc_retriever import DocRetriever
from backend.app.kg_store import KGStore


@pytest.fixture()
def fresh_components():
    """Provide isolated in-memory KGStore, DocRetriever, and LangGraph agent per test."""
    kg = KGStore()
    docs = DocRetriever()
    ag = OntoGraphAgent(kg_store=kg, doc_retriever=docs)
    return kg, docs, ag


@pytest.fixture()
def isolated_client(monkeypatch: pytest.MonkeyPatch):
    """Provide FastAPI TestClient backed by fresh isolated store instances."""
    kg = KGStore()
    docs = DocRetriever()
    ag = OntoGraphAgent(kg_store=kg, doc_retriever=docs)
    monkeypatch.setattr(app_main, "kg_store", kg)
    monkeypatch.setattr(app_main, "doc_retriever", docs)
    monkeypatch.setattr(app_main, "agent", ag)
    return TestClient(app_main.app)


def test_kg_loads_ontology_and_summary(fresh_components) -> None:
    kg, _, _ = fresh_components
    summary = kg.get_graph_summary()
    assert summary["triple_count"] >= 90
    class_ids = {cls["id"] for cls in summary["classes"]}
    assert {"Service", "Database", "Team", "ComplianceControl", "Incident"} <= class_ids
    node_ids = {n["id"] for n in summary["nodes"]}
    assert {"SessionRedis", "AuthGateway", "BillingService", "SettlementWorker", "INC_2026_041"} <= node_ids
    assert len(summary["edges"]) >= 25

    filtered = kg.get_graph_summary(kind_filter="Service")
    assert all(n["kind"] == "Service" for n in filtered["nodes"])
    assert len(filtered["nodes"]) == 6


def test_sparql_select_and_readonly_guard(fresh_components) -> None:
    kg, _, _ = fresh_components
    res = kg.run_sparql(
        """
        SELECT ?svc ?label WHERE {
          ?svc a ent:Service ;
               rdfs:label ?label .
        } ORDER BY ?label
        """
    )
    assert res["columns"] == ["svc", "label"]
    assert res["row_count"] == 6
    assert res["elapsed_ms"] >= 0.0

    for forbidden_query in [
        "DELETE WHERE { ?s ?p ?o }",
        "INSERT DATA { ent:Evil ent:tier 'Tier-9' }",
        "PREFIX ent: <http://example.org/enterprise#>\nDROP GRAPH <http://example.org/g>",
        "CLEAR ALL",
        "LOAD <http://example.org/data.ttl>",
        "CREATE GRAPH <http://example.org/g>",
        "UPDATE DATA { ent:A ent:b ent:C }",
        "ASK { ent:AuthGateway a ent:Service }",
    ]:
        with pytest.raises(ValueError):
            kg.run_sparql(forbidden_query)


def test_bfs_multihop_impact_traversal(fresh_components) -> None:
    kg, _, _ = fresh_components
    bfs = kg.bfs_impact_paths("SessionRedis", max_hops=3)
    assert bfs["start_node"]["id"] == "SessionRedis"

    impacted_ids = {s["id"] for s in bfs["impacted_services"]}
    assert {
        "AuthGateway",
        "RateLimiter",
        "ApiGateway",
        "BillingService",
        "SettlementWorker",
        "ComplianceReporter",
    } <= impacted_ids

    control_ids = {c["id"] for c in bfs["compliance_obligations"]}
    assert {"SOC2_CC6", "PCI_DSS_3", "ISO27001_A12"} <= control_ids

    team_ids = {t["id"] for t in bfs["owning_teams"]}
    assert {"IdentityTeam", "PlatformInfraTeam", "PaymentsTeam"} <= team_ids

    incident_ids = {i["id"] for i in bfs["related_incidents"]}
    assert "INC_2026_041" in incident_ids
    assert len(bfs["paths"]) > 0

    with pytest.raises(ValueError):
        kg.bfs_impact_paths("NonExistentService")


def test_add_triple_in_memory(fresh_components) -> None:
    kg, _, _ = fresh_components
    before = len(kg.graph)
    added = kg.add_triple("ent:FraudEngine", "ent:dependsOn", "ent:BillingService")
    assert added["triple_count"] > before
    summary = kg.get_graph_summary()
    node_ids = {n["id"] for n in summary["nodes"]}
    assert "FraudEngine" in node_ids
    bfs = kg.bfs_impact_paths("BillingService", max_hops=2)
    assert "FraudEngine" in {s["id"] for s in bfs["impacted_services"]}


def test_bm25_doc_retrieval_and_add_note(fresh_components) -> None:
    _, docs, _ = fresh_components
    all_chunks = docs.list_chunks()
    assert len(all_chunks) >= 10

    hits = docs.search("Session Redis failover Sentinel quorum ap-south-1", top_k=4)
    assert len(hits) >= 2
    assert hits[0]["score"] > 0
    top_ids = {h["doc_id"] for h in hits}
    assert "inc_2026_041" in top_ids or "auth_gateway" in top_ids

    note_res = docs.add_note(
        title="Checkout Failover Runbook",
        content="CheckoutService uses circuit breakers when BillingService latency exceeds 250ms.",
    )
    assert note_res["total_chunks"] == len(all_chunks) + 1
    note_hits = docs.search("CheckoutService circuit breakers BillingService", top_k=2)
    assert note_hits[0]["doc_title"] == "Checkout Failover Runbook"


def test_langgraph_agent_four_nodes_and_grounding(fresh_components) -> None:
    _, _, ag = fresh_components

    # 1. Dependency blast radius
    blast = ag.run(
        "If Session Redis Cluster fails in ap-south-1, which microservices, teams, and compliance controls are in the blast radius?"
    )
    assert blast["intent"] == "dependency_blast_radius"
    assert [s["node"] for s in blast["trace_steps"]] == [
        "plan_query",
        "retrieve_kg",
        "retrieve_docs",
        "verify_and_synthesize",
    ]
    assert blast["grounding_score"] >= 0.75
    assert "[RDF]" in blast["answer"]
    assert "[DOC:" in blast["answer"]
    assert blast["sparql_result"]["row_count"] > 0
    assert len(blast["verified_triples"]) > 5

    # 2. Compliance audit
    comp = ag.run("Which services are subject to PCI-DSS Req 3 or SOC2-CC6 and who owns them?")
    assert comp["intent"] == "compliance_audit"
    assert comp["grounding_score"] >= 0.75
    assert "Billing" in comp["answer"]

    # 3. Incident root cause
    inc = ag.run("What caused INC-2026-041 and which compliance control mitigates it?")
    assert inc["intent"] == "incident_root_cause"
    assert inc["grounding_score"] >= 0.75
    assert "ISO27001" in inc["answer"]

    # 4. Ungrounded / unknown entity gap detection
    unk = ag.run("What is the blast radius of QuantumHyperDB?")
    assert unk["grounding_score"] < 0.3
    assert len(unk["unverified_claims"]) >= 1
    assert "QuantumHyperDB" in unk["unverified_claims"][0]


def test_fastapi_endpoints(isolated_client: TestClient) -> None:
    health = isolated_client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    scenarios = isolated_client.get("/api/scenarios")
    assert scenarios.status_code == 200
    assert len(scenarios.json()["scenarios"]) == 4

    graph_resp = isolated_client.get("/api/graph")
    assert graph_resp.status_code == 200
    assert len(graph_resp.json()["nodes"]) == 17

    sparql_ok = isolated_client.post(
        "/api/sparql",
        json={"query": "SELECT ?s ?label WHERE { ?s a ent:Database ; rdfs:label ?label }"},
    )
    assert sparql_ok.status_code == 200
    assert sparql_ok.json()["row_count"] == 3

    sparql_bad = isolated_client.post(
        "/api/sparql",
        json={"query": "DELETE WHERE { ?s ?p ?o }"},
    )
    assert sparql_bad.status_code == 400

    triple_resp = isolated_client.post(
        "/api/triples",
        json={
            "subject": "ent:EdgeNotifier",
            "predicate": "ent:dependsOn",
            "object": "ent:AuthGateway",
            "obj_is_literal": False,
        },
    )
    assert triple_resp.status_code == 200
    assert triple_resp.json()["triple"]["subject"] == "ent:EdgeNotifier"

    docs_list = isolated_client.get("/api/docs")
    assert docs_list.status_code == 200
    initial_chunks = docs_list.json()["total_chunks"]

    note_post = isolated_client.post(
        "/api/docs",
        json={
            "title": "EdgeNotifier Alerting Policy",
            "content": "EdgeNotifier subscribes to AuthGateway webhook events and retries 3 times.",
            "section": "Resilience",
        },
    )
    assert note_post.status_code == 200
    assert note_post.json()["total_chunks"] == initial_chunks + 1

    query_resp = isolated_client.post(
        "/api/query",
        json={"question": "What depends on Auth Token Gateway and what incidents affected it?"},
    )
    assert query_resp.status_code == 200
    data = query_resp.json()
    assert data["mode"] == "deterministic"
    assert data["grounding_score"] >= 0.75
    assert len(data["trace_steps"]) == 4
