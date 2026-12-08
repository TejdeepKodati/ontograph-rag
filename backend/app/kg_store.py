"""RDF/OWL Knowledge Graph store backed by rdflib with read-only SPARQL and BFS traversal."""

from __future__ import annotations

import re
import time
from collections import deque
from pathlib import Path
from typing import Any

from rdflib import Graph, Literal, Namespace, OWL, RDF, RDFS, URIRef

ENT_NS = "http://example.org/enterprise#"
ENT = Namespace(ENT_NS)

DEFAULT_TTL_PATH = Path(__file__).resolve().parent.parent / "ontology" / "enterprise_kg.ttl"

FORBIDDEN_SPARQL_KEYWORDS = re.compile(
    r"\b(UPDATE|DELETE|INSERT|LOAD|DROP|CLEAR|CREATE|ADD|MOVE|COPY|MODIFY|WITH)\b",
    re.IGNORECASE,
)

ONTOLOGY_META_TYPES = {
    str(OWL.Class),
    str(OWL.ObjectProperty),
    str(OWL.DatatypeProperty),
    str(OWL.Ontology),
}

SKIP_EDGE_PREDICATES = {
    str(RDF.type),
    str(RDFS.domain),
    str(RDFS.range),
    str(RDFS.subClassOf),
    str(OWL.unionOf),
    str(RDF.first),
    str(RDF.rest),
}

BFS_ALLOWED_PREDICATES = {
    "dependsOn",
    "affectedService",
    "subjectTo",
    "ownedBy",
    "mitigatedBy",
}


SPARQL_TOKEN_MASK_RE = re.compile(
    r'"""[\s\S]*?"""'
    r"|'''[\s\S]*?'''"
    r'|"(?:\\.|[^"\\])*"'
    r"|'(?:\\.|[^'\\])*'"
    r"|<[^>\s]*>"
    r"|#[^\n]*",
)


def _strip_sparql_literals_and_comments(query: str) -> str:
    """Mask SPARQL IRIs, string literals, and strip comments safely left-to-right."""
    def _replace(match: re.Match[str]) -> str:
        text = match.group(0)
        if text.startswith("<"):
            return "<IRI>"
        if text.startswith("#"):
            return " "
        return '""'

    return SPARQL_TOKEN_MASK_RE.sub(_replace, query)


class KGStore:
    """In-memory RDF knowledge graph manager loaded from Turtle ontology."""

    def __init__(self, ttl_path: Path | str | None = None) -> None:
        self.ttl_path = Path(ttl_path) if ttl_path else DEFAULT_TTL_PATH
        self.graph = Graph()
        self.graph.bind("ent", ENT)
        self.graph.bind("rdf", RDF)
        self.graph.bind("rdfs", RDFS)
        self.graph.bind("owl", OWL)
        self.graph.parse(str(self.ttl_path), format="turtle")

    @staticmethod
    def uri_to_id(term: Any) -> str:
        """Extract concise local identifier from a URI or return literal string."""
        text = str(term)
        if "#" in text:
            return text.rsplit("#", 1)[-1]
        if "/" in text:
            return text.rstrip("/").rsplit("/", 1)[-1]
        return text

    def compact_term(self, term: Any) -> str:
        """Compact known namespace URIs to prefix:local format for readable output."""
        if isinstance(term, Literal):
            return str(term)
        text = str(term)
        if text.startswith(ENT_NS):
            return f"ent:{text[len(ENT_NS):]}"
        if text.startswith(str(RDFS)):
            return f"rdfs:{text[len(str(RDFS)):]}"
        if text.startswith(str(RDF)):
            return f"rdf:{text[len(str(RDF)):]}"
        if text.startswith(str(OWL)):
            return f"owl:{text[len(str(OWL)):]}"
        return text

    def get_label(self, uri: URIRef) -> str:
        """Return rdfs:label for a URI or fallback to its local ID."""
        label = self.graph.value(uri, RDFS.label)
        if label is not None:
            return str(label)
        return self.uri_to_id(uri)

    def _resolve_uri(self, value: str) -> URIRef:
        """Resolve prefixed, full, or bare local name into a URIRef."""
        cleaned = value.strip()
        if not cleaned or any(ch.isspace() for ch in cleaned):
            raise ValueError(f"Invalid URI identifier: '{value}'")
        if cleaned.startswith("http://") or cleaned.startswith("https://"):
            return URIRef(cleaned)
        if cleaned.startswith("ent:"):
            return ENT[cleaned[4:]]
        if cleaned.startswith("rdfs:"):
            return RDFS[cleaned[5:]]
        if cleaned.startswith("rdf:"):
            return RDF[cleaned[4:]]
        if cleaned.startswith("owl:"):
            return OWL[cleaned[4:]]
        if ":" in cleaned:
            raise ValueError(f"Unsupported namespace prefix in '{value}'")
        return ENT[cleaned]

    def _get_entity_kind(self, node_uri: URIRef) -> str:
        """Determine the ontology class local name for an entity node."""
        for cls_obj in self.graph.objects(node_uri, RDF.type):
            cls_str = str(cls_obj)
            if cls_str not in ONTOLOGY_META_TYPES:
                return self.uri_to_id(cls_obj)
        return "Entity"

    def _get_entity_metadata(self, node_uri: URIRef) -> dict[str, str]:
        """Collect literal property metadata for an entity node."""
        metadata: dict[str, str] = {}
        for pred, obj in self.graph.predicate_objects(node_uri):
            if isinstance(obj, Literal) and pred != RDFS.label and pred != RDFS.comment:
                metadata[self.uri_to_id(pred)] = str(obj)
        return metadata

    def _is_instance_node(self, term: Any) -> bool:
        """Check whether an RDF term is a domain instance rather than schema/blank node."""
        if not isinstance(term, URIRef):
            return False
        types = {str(t) for t in self.graph.objects(term, RDF.type)}
        if types & ONTOLOGY_META_TYPES:
            return False
        return len(types) > 0 or str(term).startswith(ENT_NS)

    def get_graph_summary(self, kind_filter: str | None = None) -> dict[str, Any]:
        """Return nodes, edges, ontology classes, and triple count for exploration."""
        class_map: dict[str, dict[str, Any]] = {}
        for cls_uri in self.graph.subjects(RDF.type, OWL.Class):
            if not isinstance(cls_uri, URIRef):
                continue
            cls_id = self.uri_to_id(cls_uri)
            comment = self.graph.value(cls_uri, RDFS.comment)
            class_map[cls_id] = {
                "id": cls_id,
                "uri": str(cls_uri),
                "label": self.get_label(cls_uri),
                "comment": str(comment) if comment else "",
                "count": 0,
            }

        entity_uris: set[URIRef] = set()
        for subj, pred, obj in self.graph:
            if isinstance(subj, URIRef) and self._is_instance_node(subj):
                entity_uris.add(subj)
            if (
                isinstance(obj, URIRef)
                and str(pred) not in SKIP_EDGE_PREDICATES
                and self._is_instance_node(obj)
            ):
                entity_uris.add(obj)

        all_nodes: dict[str, dict[str, Any]] = {}
        for uri in sorted(entity_uris, key=lambda u: self.uri_to_id(u)):
            node_id = self.uri_to_id(uri)
            kind = self._get_entity_kind(uri)
            if kind in class_map:
                class_map[kind]["count"] += 1
            else:
                class_map.setdefault(
                    kind,
                    {
                        "id": kind,
                        "uri": f"{ENT_NS}{kind}",
                        "label": kind,
                        "comment": "Custom ontology class",
                        "count": 0,
                    },
                )
                class_map[kind]["count"] += 1

            all_nodes[node_id] = {
                "id": node_id,
                "uri": str(uri),
                "label": self.get_label(uri),
                "kind": kind,
                "metadata": self._get_entity_metadata(uri),
            }

        if kind_filter and kind_filter.lower() != "all":
            filtered_nodes = {
                nid: node
                for nid, node in all_nodes.items()
                if node["kind"].lower() == kind_filter.lower()
            }
        else:
            filtered_nodes = all_nodes

        edges: list[dict[str, str]] = []
        seen_edges: set[tuple[str, str, str]] = set()
        for subj, pred, obj in self.graph:
            if not (isinstance(subj, URIRef) and isinstance(obj, URIRef)):
                continue
            if str(pred) in SKIP_EDGE_PREDICATES:
                continue
            src_id = self.uri_to_id(subj)
            tgt_id = self.uri_to_id(obj)
            if src_id not in filtered_nodes or tgt_id not in filtered_nodes:
                continue
            pred_id = self.uri_to_id(pred)
            edge_key = (src_id, pred_id, tgt_id)
            if edge_key in seen_edges:
                continue
            seen_edges.add(edge_key)
            pred_label = self.get_label(pred) if isinstance(pred, URIRef) else pred_id
            edges.append(
                {
                    "source": src_id,
                    "target": tgt_id,
                    "predicate": pred_id,
                    "label": pred_label,
                }
            )

        edges.sort(key=lambda e: (e["source"], e["predicate"], e["target"]))
        return {
            "nodes": list(filtered_nodes.values()),
            "edges": edges,
            "classes": list(class_map.values()),
            "triple_count": len(self.graph),
        }

    def _inject_default_prefixes(self, query: str) -> str:
        """Prepend standard PREFIX declarations if omitted by the caller."""
        prefixes = [
            ("ent", ENT_NS),
            ("rdf", str(RDF)),
            ("rdfs", str(RDFS)),
            ("owl", str(OWL)),
        ]
        missing: list[str] = []
        for alias, ns in prefixes:
            if not re.search(rf"\bPREFIX\s+{alias}\s*:", query, re.IGNORECASE):
                missing.append(f"PREFIX {alias}: <{ns}>")
        if missing:
            return "\n".join(missing) + "\n" + query
        return query

    def validate_readonly_sparql(self, query: str) -> str:
        """Ensure a SPARQL query is strictly a read-only SELECT query."""
        stripped = query.strip()
        if not stripped:
            raise ValueError("SPARQL query cannot be empty.")

        sanitized = _strip_sparql_literals_and_comments(stripped)
        forbidden = FORBIDDEN_SPARQL_KEYWORDS.search(sanitized)
        if forbidden:
            raise ValueError(
                f"Write or mutation SPARQL keyword '{forbidden.group(1).upper()}' is forbidden. "
                "Only read-only SELECT queries are permitted."
            )

        without_prolog = re.sub(
            r"^\s*(?:(?:PREFIX\s+[A-Za-z_][\w-]*:\s*<[^>]*>|BASE\s*<[^>]*>)\s*)+",
            "",
            sanitized,
            flags=re.IGNORECASE,
        ).strip()

        if not re.match(r"^SELECT\b", without_prolog, re.IGNORECASE):
            raise ValueError("Only read-only SPARQL SELECT queries are permitted.")

        return self._inject_default_prefixes(stripped)

    def run_sparql(self, query: str) -> dict[str, Any]:
        """Execute a validated read-only SPARQL SELECT query and return tabular results."""
        prepared_query = self.validate_readonly_sparql(query)
        start = time.perf_counter()
        try:
            qres = self.graph.query(prepared_query)
            columns = [str(var) for var in qres.vars] if qres.vars else []
            rows: list[dict[str, str]] = []
            for row in qres:
                record: dict[str, str] = {}
                for idx, col in enumerate(columns):
                    val = row[idx]
                    record[col] = self.compact_term(val) if val is not None else ""
                rows.append(record)
        except Exception as exc:
            raise ValueError(f"SPARQL execution error: {exc}") from exc

        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        return {
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "elapsed_ms": elapsed_ms,
        }

    def bfs_impact_paths(self, start_node_id: str, max_hops: int = 3) -> dict[str, Any]:
        """Run semantic BFS from start_node_id across dependency, incident, and compliance edges."""
        clean_id = start_node_id.replace("ent:", "").strip()
        start_uri = ENT[clean_id]
        if (start_uri, None, None) not in self.graph and (None, None, start_uri) not in self.graph:
            raise ValueError(f"Node '{start_node_id}' does not exist in the knowledge graph.")

        max_hops = max(1, min(max_hops, 5))
        start_kind = self._get_entity_kind(start_uri)
        visited_hops: dict[str, int] = {clean_id: 0}
        queue: deque[tuple[URIRef, int, str]] = deque([(start_uri, 0, clean_id)])

        visited_nodes: list[dict[str, Any]] = [
            {
                "id": clean_id,
                "label": self.get_label(start_uri),
                "kind": start_kind,
                "hop": 0,
                "metadata": self._get_entity_metadata(start_uri),
            }
        ]
        triples: list[dict[str, Any]] = []
        seen_triples: set[tuple[str, str, str]] = set()
        paths: list[str] = []

        while queue:
            curr_uri, hop, curr_path = queue.popleft()
            if hop >= max_hops:
                continue

            curr_id = self.uri_to_id(curr_uri)
            curr_kind = self._get_entity_kind(curr_uri)

            neighbors: list[tuple[URIRef, URIRef, URIRef, URIRef, str, bool]] = []

            # Outgoing edges from current node
            for pred, obj in self.graph.predicate_objects(curr_uri):
                if not isinstance(obj, URIRef) or str(pred) in SKIP_EDGE_PREDICATES:
                    continue
                pred_id = self.uri_to_id(pred)
                # Traverse all domain object properties plus any custom instance edges
                if pred_id in BFS_ALLOWED_PREDICATES or str(pred).startswith(ENT_NS):
                    # Avoid expanding back out from leaf Team/ComplianceControl unless it is the origin
                    obj_kind = self._get_entity_kind(obj)
                    expand_next = not (
                        hop > 0 and obj_kind in {"Team", "ComplianceControl"}
                    )
                    neighbors.append((curr_uri, pred, obj, obj, "outgoing", expand_next))

            # Incoming edges into current node
            for subj, pred in self.graph.subject_predicates(curr_uri):
                if not isinstance(subj, URIRef) or str(pred) in SKIP_EDGE_PREDICATES:
                    continue
                pred_id = self.uri_to_id(pred)
                # Incoming dependsOn represents downstream blast radius;
                # Incoming affectedService links services to incidents;
                # Incoming subjectTo/mitigatedBy/ownedBy expand when starting from a control or team.
                should_follow_incoming = (
                    pred_id in {"dependsOn", "affectedService"}
                    or (curr_kind in {"ComplianceControl", "Team"} and pred_id in {"subjectTo", "mitigatedBy", "ownedBy"})
                    or (pred_id not in BFS_ALLOWED_PREDICATES and str(pred).startswith(ENT_NS))
                )
                if should_follow_incoming:
                    subj_kind = self._get_entity_kind(subj)
                    expand_next = not (
                        hop > 0 and subj_kind in {"Team", "ComplianceControl"}
                    )
                    neighbors.append((subj, pred, curr_uri, subj, "incoming", expand_next))

            for subj_u, pred_u, obj_u, next_u, direction, expand_next in neighbors:
                subj_id = self.uri_to_id(subj_u)
                pred_id = self.uri_to_id(pred_u)
                obj_id = self.uri_to_id(obj_u)
                next_id = self.uri_to_id(next_u)

                t_key = (subj_id, pred_id, obj_id)
                if t_key not in seen_triples:
                    seen_triples.add(t_key)
                    triples.append(
                        {
                            "subject": subj_id,
                            "subject_label": self.get_label(subj_u),
                            "predicate": pred_id,
                            "predicate_label": self.get_label(pred_u),
                            "object": obj_id,
                            "object_label": self.get_label(obj_u),
                            "hop": hop + 1,
                            "direction": direction,
                        }
                    )

                step_arrow = (
                    f"-[{pred_id}]->" if direction == "outgoing" else f"<-[{pred_id}]-"
                )
                next_path = f"{curr_path} {step_arrow} {next_id}"

                if next_id not in visited_hops:
                    visited_hops[next_id] = hop + 1
                    next_kind = self._get_entity_kind(next_u)
                    visited_nodes.append(
                        {
                            "id": next_id,
                            "label": self.get_label(next_u),
                            "kind": next_kind,
                            "hop": hop + 1,
                            "metadata": self._get_entity_metadata(next_u),
                        }
                    )
                    paths.append(next_path)
                    if expand_next and hop + 1 < max_hops:
                        queue.append((next_u, hop + 1, next_path))

        return {
            "start_node": visited_nodes[0],
            "max_hops": max_hops,
            "visited_nodes": visited_nodes,
            "triples": triples,
            "paths": paths,
            "impacted_services": [n for n in visited_nodes if n["kind"] == "Service" and n["id"] != clean_id],
            "compliance_obligations": [n for n in visited_nodes if n["kind"] == "ComplianceControl"],
            "owning_teams": [n for n in visited_nodes if n["kind"] == "Team"],
            "related_incidents": [n for n in visited_nodes if n["kind"] == "Incident"],
        }

    def add_triple(
        self,
        subject: str,
        predicate: str,
        obj: str,
        obj_is_literal: bool = False,
    ) -> dict[str, Any]:
        """Add an RDF triple in-memory safely without modifying disk files."""
        subj_uri = self._resolve_uri(subject)
        if predicate.strip() in {"label", "rdfs:label"}:
            pred_uri = RDFS.label
        elif predicate.strip() in {"type", "rdf:type"}:
            pred_uri = RDF.type
        else:
            pred_uri = self._resolve_uri(predicate)

        if obj_is_literal:
            obj_term: Any = Literal(obj.strip())
        else:
            obj_term = self._resolve_uri(obj)

        # Ensure new subjects without an explicit rdf:type get typed cleanly if adding an instance link
        if pred_uri != RDF.type and (subj_uri, RDF.type, None) not in self.graph:
            self.graph.add((subj_uri, RDF.type, ENT.Service))
        if (
            not obj_is_literal
            and pred_uri != RDF.type
            and (obj_term, RDF.type, None) not in self.graph
        ):
            self.graph.add((obj_term, RDF.type, ENT.Service))

        self.graph.add((subj_uri, pred_uri, obj_term))

        return {
            "triple": {
                "subject": self.compact_term(subj_uri),
                "predicate": self.compact_term(pred_uri),
                "object": str(obj_term) if obj_is_literal else self.compact_term(obj_term),
                "obj_is_literal": obj_is_literal,
            },
            "triple_count": len(self.graph),
        }

    def list_entity_catalog(self) -> list[dict[str, str]]:
        """Return lightweight ID + label + kind catalog for query entity resolution."""
        summary = self.get_graph_summary()
        return [
            {"id": n["id"], "label": n["label"], "kind": n["kind"]}
            for n in summary["nodes"]
        ]
