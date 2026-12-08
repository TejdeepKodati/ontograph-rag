import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import {
  DocChunk,
  GraphSummary,
  HealthStatus,
  QueryResponse,
  ScenarioItem,
  SparqlResult,
} from '../models/api.models';

@Injectable({ providedIn: 'root' })
export class OntoGraphApiService {
  private readonly http = inject(HttpClient);

  getHealth(): Observable<HealthStatus> {
    return this.http.get<HealthStatus>('/api/health');
  }

  getScenarios(): Observable<{ scenarios: ScenarioItem[] }> {
    return this.http.get<{ scenarios: ScenarioItem[] }>('/api/scenarios');
  }

  getGraph(kind?: string): Observable<GraphSummary> {
    const query = kind && kind !== 'All' ? `?kind=${encodeURIComponent(kind)}` : '';
    return this.http.get<GraphSummary>(`/api/graph${query}`);
  }

  addTriple(payload: {
    subject: string;
    predicate: string;
    object: string;
    obj_is_literal: boolean;
  }): Observable<{ triple: Record<string, unknown>; triple_count: number }> {
    return this.http.post<{ triple: Record<string, unknown>; triple_count: number }>(
      '/api/triples',
      payload,
    );
  }

  runSparql(query: string): Observable<SparqlResult> {
    return this.http.post<SparqlResult>('/api/sparql', { query });
  }

  getDocs(): Observable<{ chunks: DocChunk[]; total_chunks: number }> {
    return this.http.get<{ chunks: DocChunk[]; total_chunks: number }>('/api/docs');
  }

  addNote(payload: {
    title: string;
    section: string;
    content: string;
  }): Observable<{ chunk: DocChunk; total_chunks: number }> {
    return this.http.post<{ chunk: DocChunk; total_chunks: number }>('/api/docs', payload);
  }

  runQuery(payload: {
    question: string;
    openai_api_key?: string;
    openai_base_url?: string;
    openai_model?: string;
  }): Observable<QueryResponse> {
    return this.http.post<QueryResponse>('/api/query', payload);
  }
}
