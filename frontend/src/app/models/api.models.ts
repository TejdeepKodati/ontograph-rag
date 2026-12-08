export interface HealthStatus {
  status: string;
  service: string;
  triple_count: number;
  doc_chunks: number;
  llm_configured: boolean;
}

export interface ScenarioItem {
  id: string;
  title: string;
  category: string;
  question: string;
  description: string;
}

export interface GraphNode {
  id: string;
  uri: string;
  label: string;
  kind: string;
  metadata: Record<string, string>;
}

export interface GraphEdge {
  source: string;
  target: string;
  predicate: string;
  label: string;
}

export interface OntologyClass {
  id: string;
  uri: string;
  label: string;
  comment: string;
  count: number;
}

export interface GraphSummary {
  nodes: GraphNode[];
  edges: GraphEdge[];
  classes: OntologyClass[];
  triple_count: number;
}

export interface SparqlResult {
  columns: string[];
  rows: Record<string, string>[];
  row_count: number;
  elapsed_ms: number;
  error?: string;
}

export interface DocChunk {
  chunk_id: string;
  doc_id: string;
  doc_title: string;
  section: string;
  content: string;
  source: string;
  score?: number;
  matched_terms?: string[];
}

export interface VerifiedTriple {
  subject: string;
  subject_label: string;
  predicate: string;
  predicate_label: string;
  object: string;
  object_label: string;
  hop: number;
  direction: string;
  verified_in_kg: boolean;
  corroborated_by_docs: boolean;
  supporting_chunks: string[];
  evidence_badge: string;
}

export interface TraceStep {
  node: string;
  status: string;
  duration_ms: number;
  summary: string;
  details: Record<string, unknown>;
}

export interface QueryResponse {
  question: string;
  intent: string;
  target_entities: string[];
  answer: string;
  grounding_score: number;
  verified_triples: VerifiedTriple[];
  unverified_claims: string[];
  retrieved_chunks: DocChunk[];
  sparql_executed: string;
  sparql_result: SparqlResult;
  bfs_impact: Record<string, unknown>;
  trace_steps: TraceStep[];
  mode: string;
}
