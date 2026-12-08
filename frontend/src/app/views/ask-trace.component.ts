import { Component, Input, OnChanges, OnInit, SimpleChanges, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { OntoGraphApiService } from '../services/ontograph-api.service';
import { QueryResponse, ScenarioItem } from '../models/api.models';

interface AnswerSegment {
  type: 'text' | 'bold' | 'rdf' | 'doc';
  value: string;
}

interface AnswerParagraph {
  segments: AnswerSegment[];
}

@Component({
  selector: 'app-ask-trace',
  standalone: true,
  imports: [FormsModule],
  template: `
    <header class="page-header">
      <div>
        <h1 class="page-title">Ask &amp; Trace</h1>
        <p class="page-subtitle">
          Query the enterprise RDF ontology and markdown runbooks through the 4-node LangGraph verification pipeline.
        </p>
      </div>
      <button
        type="button"
        class="btn btn-sm"
        (click)="showLlmConfig.set(!showLlmConfig())"
        [attr.aria-expanded]="showLlmConfig()"
      >
        {{ showLlmConfig() ? 'Hide LLM Settings' : 'Optional LLM Key' }}
      </button>
    </header>

    @if (showLlmConfig()) {
      <section class="paper-panel llm-config-bar" aria-label="Optional OpenAI-compatible configuration">
        <div class="llm-grid">
          <div>
            <label class="field-label" for="llm-key-input">OpenAI-Compatible API Key (optional)</label>
            <input
              id="llm-key-input"
              type="password"
              class="field-input mono"
              placeholder="Leave blank for deterministic grounded mode"
              [ngModel]="openAiKey()"
              (ngModelChange)="openAiKey.set($event)"
            />
          </div>
          <div>
            <label class="field-label" for="llm-base-input">Base URL</label>
            <input
              id="llm-base-input"
              type="text"
              class="field-input mono"
              [ngModel]="openAiBaseUrl()"
              (ngModelChange)="openAiBaseUrl.set($event)"
            />
          </div>
          <div>
            <label class="field-label" for="llm-model-input">Model</label>
            <input
              id="llm-model-input"
              type="text"
              class="field-input mono"
              [ngModel]="openAiModel()"
              (ngModelChange)="openAiModel.set($event)"
            />
          </div>
        </div>
      </section>
    }

    <div class="ask-split-grid">
      <!-- Primary Reasoning Column (58%) -->
      <div class="ask-primary-col">
        <section class="paper-panel" aria-label="Question composer">
          <div class="composer-top">
            <h2 class="panel-heading">Curated Multi-Hop Scenarios</h2>
            <span class="mono muted-note">1-click ontology + RAG probes</span>
          </div>

          <div class="scenario-list">
            @for (sc of scenarios(); track sc.id) {
              <button
                type="button"
                class="scenario-btn"
                [class.active]="question() === sc.question"
                (click)="selectScenario(sc)"
              >
                <span class="scenario-cat mono">{{ sc.category }}</span>
                <span class="scenario-title">{{ sc.title }}</span>
              </button>
            }
          </div>

          <form class="composer-form" (ngSubmit)="submitQuery()">
            <label class="field-label" for="question-input">Ask a structural, compliance, or incident question</label>
            <textarea
              id="question-input"
              rows="3"
              class="field-textarea"
              placeholder="e.g., If Session Redis Cluster fails in ap-south-1, which services and compliance controls are impacted?"
              [ngModel]="question()"
              (ngModelChange)="question.set($event)"
              name="question"
            ></textarea>
            <div class="composer-actions">
              <span class="muted-note">
                Citations distinguish structured <span class="badge badge-primary">[RDF]</span> facts from runbook <span class="badge badge-success">[DOC]</span> passages.
              </span>
              <button
                type="submit"
                class="btn btn-primary"
                [disabled]="loading() || !question().trim()"
              >
                {{ loading() ? 'Reasoning...' : 'Run Grounded Query' }}
              </button>
            </div>
          </form>

          @if (errorMsg()) {
            <div class="alert-box alert-danger" role="alert" style="margin-top: 12px;">
              {{ errorMsg() }}
            </div>
          }
        </section>

        @if (result(); as res) {
          <section class="paper-panel answer-sheet" aria-label="Grounded synthesized answer">
            <div class="answer-meta-bar">
              <div class="answer-badges">
                <span class="badge badge-primary">{{ res.intent }}</span>
                <span class="badge">{{ res.mode === 'llm_enhanced' ? 'LLM-Enhanced' : 'Deterministic Engine' }}</span>
              </div>
              <span class="badge" [class]="groundingBadgeClass()">
                Grounding {{ (res.grounding_score * 100).toFixed(0) }}% ({{ res.grounding_score.toFixed(2) }})
              </span>
            </div>

            <h2 class="panel-heading" style="margin-top: 8px;">Synthesized Grounded Answer</h2>

            <div class="answer-prose">
              @for (para of parsedAnswer(); track $index) {
                <p class="answer-para">
                  @for (seg of para.segments; track $index) {
                    @if (seg.type === 'bold') {
                      <strong>{{ seg.value }}</strong>
                    } @else if (seg.type === 'rdf') {
                      <span class="cite-chip cite-rdf mono">{{ seg.value }}</span>
                    } @else if (seg.type === 'doc') {
                      <span class="cite-chip cite-doc mono">{{ seg.value }}</span>
                    } @else {
                      <span>{{ seg.value }}</span>
                    }
                  }
                </p>
              }
            </div>

            @if (res.unverified_claims.length > 0) {
              <div class="alert-box alert-danger" role="alert" style="margin-top: 14px;">
                <strong>Ungrounded Gap Detected:</strong>
                <ul class="plain-list">
                  @for (claim of res.unverified_claims; track $index) {
                    <li>{{ claim }}</li>
                  }
                </ul>
              </div>
            }

            <div class="triples-block">
              <div class="composer-top" style="margin-bottom: 8px;">
                <h3 class="sub-heading">Verified RDF Triples ({{ res.verified_triples.length }})</h3>
                @if (res.target_entities.length > 0) {
                  <span class="mono muted-note">Targets: {{ res.target_entities.join(', ') }}</span>
                }
              </div>

              @if (res.verified_triples.length > 0) {
                <div class="atlas-table-wrap">
                  <table class="atlas-table">
                    <thead>
                      <tr>
                        <th>Subject</th>
                        <th>Predicate</th>
                        <th>Object</th>
                        <th>Hop</th>
                        <th>Evidence</th>
                      </tr>
                    </thead>
                    <tbody>
                      @for (t of res.verified_triples; track $index) {
                        <tr>
                          <td>{{ t.subject_label }} <span class="mono muted-id">({{ t.subject }})</span></td>
                          <td class="mono">{{ t.predicate }}</td>
                          <td>{{ t.object_label }} <span class="mono muted-id">({{ t.object }})</span></td>
                          <td class="mono">{{ t.hop }}</td>
                          <td>
                            <span
                              class="badge"
                              [class.badge-success]="t.corroborated_by_docs"
                              [class.badge-primary]="!t.corroborated_by_docs"
                            >
                              {{ t.evidence_badge }}
                            </span>
                          </td>
                        </tr>
                      }
                    </tbody>
                  </table>
                </div>
              } @else {
                <p class="muted-note">No RDF triples matched the queried entities.</p>
              }
            </div>
          </section>
        }
      </div>

      <!-- Right Execution Trace & Evidence Rail (42%) -->
      <aside class="ask-evidence-col" aria-label="LangGraph execution trace and retrieved evidence">
        @if (result(); as res) {
          <section class="paper-panel">
            <h2 class="panel-heading">LangGraph Pipeline Trace</h2>
            <ol class="trace-list">
              @for (step of res.trace_steps; track step.node; let idx = $index) {
                <li class="trace-item">
                  <div class="trace-head">
                    <span class="mono trace-node">{{ idx + 1 }}. {{ step.node }}</span>
                    <span class="badge badge-success mono">{{ step.duration_ms }} ms</span>
                  </div>
                  <p class="trace-summary">{{ step.summary }}</p>
                </li>
              }
            </ol>
          </section>

          <section class="paper-panel">
            <div class="composer-top" style="margin-bottom: 8px;">
              <h2 class="panel-heading" style="margin-bottom: 0;">Executed SPARQL</h2>
              <span class="mono muted-note">{{ res.sparql_result.row_count }} rows ({{ res.sparql_result.elapsed_ms }} ms)</span>
            </div>
            <pre class="code-well sparql-pre">{{ res.sparql_executed }}</pre>
          </section>

          <section class="paper-panel">
            <h2 class="panel-heading">Retrieved Runbook Chunks (BM25)</h2>
            @if (res.retrieved_chunks.length > 0) {
              <div class="chunk-stack">
                @for (ch of res.retrieved_chunks; track ch.chunk_id) {
                  <article class="chunk-card">
                    <div class="chunk-head">
                      <strong>{{ ch.doc_title }}</strong>
                      <span class="badge mono">score {{ ch.score }}</span>
                    </div>
                    <div class="chunk-sub mono">{{ ch.section }} &middot; {{ ch.chunk_id }}</div>
                    <p class="chunk-body">{{ ch.content }}</p>
                  </article>
                }
              </div>
            } @else {
              <p class="muted-note">No matching runbook chunks retrieved by BM25.</p>
            }
          </section>
        } @else {
          <section class="paper-panel">
            <h2 class="panel-heading">Pipeline Overview</h2>
            <p class="muted-note">
              Submit a question or pick a curated multi-hop scenario to inspect the 4-node LangGraph execution trace, generated SPARQL SELECT query, and BM25 runbook matches.
            </p>
          </section>
        }
      </aside>
    </div>
  `,
  styles: [`
    .llm-config-bar {
      margin-bottom: 18px;
      background: var(--bg-subtle);
    }
    .llm-grid {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 12px;
    }
    .ask-split-grid {
      display: grid;
      grid-template-columns: minmax(0, 1.38fr) minmax(0, 1fr);
      gap: 20px;
      align-items: start;
    }
    .ask-split-grid > *,
    .llm-grid > *,
    .scenario-list > * {
      min-width: 0;
    }
    .ask-primary-col,
    .ask-evidence-col {
      display: flex;
      flex-direction: column;
      gap: 18px;
      min-width: 0;
    }
    .composer-top {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      justify-content: space-between;
      gap: 8px;
    }
    .muted-note {
      font-size: 12.5px;
      color: var(--text-muted);
    }
    .muted-id {
      font-size: 11px;
      color: var(--text-muted);
    }
    .scenario-list {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 8px;
      margin-bottom: 14px;
    }
    .scenario-btn {
      text-align: left;
      background: var(--bg-canvas);
      border: 1px solid var(--border-hairline);
      border-radius: var(--radius-md);
      padding: 9px 11px;
      cursor: pointer;
      display: flex;
      flex-direction: column;
      gap: 2px;
      transition: border-color 140ms ease, background-color 140ms ease;
    }
    .scenario-btn:hover {
      background: var(--bg-subtle);
    }
    .scenario-btn.active {
      background: var(--primary-soft);
      border-color: var(--primary);
    }
    .scenario-cat {
      font-size: 10.5px;
      color: var(--text-muted);
      text-transform: uppercase;
    }
    .scenario-title {
      font-size: 13px;
      font-weight: 600;
      color: var(--text-primary);
    }
    .composer-form {
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .composer-actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      margin-top: 4px;
    }
    .answer-meta-bar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .answer-badges {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .answer-prose {
      display: flex;
      flex-direction: column;
      gap: 10px;
      font-size: 14.5px;
      line-height: 1.62;
      overflow-wrap: anywhere;
    }
    .cite-chip {
      display: inline-block;
      padding: 0 5px;
      border-radius: 4px;
      font-size: 11.5px;
      font-weight: 600;
      vertical-align: baseline;
    }
    .cite-rdf {
      background: var(--primary-soft);
      color: var(--primary);
      border: 1px solid #BFDBFE;
    }
    .cite-doc {
      background: var(--success-soft);
      color: var(--success);
      border: 1px solid #A7F3D0;
    }
    .plain-list {
      margin: 6px 0 0 18px;
      padding: 0;
    }
    .triples-block {
      margin-top: 18px;
      padding-top: 16px;
      border-top: 1px solid var(--border-hairline);
    }
    .sub-heading {
      font-family: var(--font-serif);
      font-size: 16px;
    }
    .trace-list {
      margin: 0;
      padding: 0;
      list-style: none;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .trace-item {
      border-left: 2px solid var(--primary);
      padding: 6px 0 6px 12px;
    }
    .trace-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .trace-node {
      font-weight: 600;
      font-size: 12.5px;
    }
    .trace-summary {
      font-size: 12.5px;
      color: var(--text-muted);
      margin-top: 3px;
    }
    .sparql-pre {
      margin: 0;
      white-space: pre-wrap;
      word-break: break-word;
    }
    .chunk-stack {
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .chunk-card {
      border: 1px solid var(--border-hairline);
      border-radius: var(--radius-md);
      padding: 10px 12px;
      background: var(--bg-canvas);
    }
    .chunk-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      font-size: 13px;
    }
    .chunk-sub {
      font-size: 11px;
      color: var(--text-muted);
      margin: 2px 0 6px;
    }
    .chunk-body {
      font-size: 12.5px;
      color: var(--text-primary);
      white-space: pre-line;
      overflow-wrap: anywhere;
    }
    @media (max-width: 959px) {
      .ask-split-grid,
      .llm-grid,
      .scenario-list {
        grid-template-columns: minmax(0, 1fr);
      }
    }
  `],
})
export class AskTraceComponent implements OnInit, OnChanges {
  @Input() refreshTrigger = 0;

  private readonly api = inject(OntoGraphApiService);

  readonly scenarios = signal<ScenarioItem[]>([]);
  readonly question = signal('');
  readonly loading = signal(false);
  readonly errorMsg = signal('');
  readonly result = signal<QueryResponse | null>(null);

  readonly showLlmConfig = signal(false);
  readonly openAiKey = signal('');
  readonly openAiBaseUrl = signal('https://api.openai.com/v1');
  readonly openAiModel = signal('gpt-4o-mini');

  readonly groundingBadgeClass = computed(() => {
    const score = this.result()?.grounding_score ?? 0;
    if (score >= 0.75) return 'badge-success';
    if (score >= 0.4) return 'badge-warning';
    return 'badge-danger';
  });

  readonly parsedAnswer = computed<AnswerParagraph[]>(() => {
    const text = this.result()?.answer ?? '';
    if (!text) return [];
    const tokenRegex = /(\*\*[^*]+\*\*|\[RDF\]|\[DOC:\s*[^\]]+\])/g;
    return text.split(/\n{2,}/).map((block) => {
      const segments: AnswerSegment[] = [];
      let lastIndex = 0;
      for (const match of block.matchAll(tokenRegex)) {
        const idx = match.index ?? 0;
        if (idx > lastIndex) {
          segments.push({ type: 'text', value: block.slice(lastIndex, idx) });
        }
        const token = match[0];
        if (token.startsWith('**') && token.endsWith('**')) {
          segments.push({ type: 'bold', value: token.slice(2, -2) });
        } else if (token === '[RDF]') {
          segments.push({ type: 'rdf', value: token });
        } else {
          segments.push({ type: 'doc', value: token });
        }
        lastIndex = idx + token.length;
      }
      if (lastIndex < block.length) {
        segments.push({ type: 'text', value: block.slice(lastIndex) });
      }
      return { segments };
    });
  });

  ngOnInit(): void {
    this.api.getScenarios().subscribe({
      next: (res) => {
        this.scenarios.set(res.scenarios);
        if (res.scenarios.length > 0 && !this.question()) {
          this.question.set(res.scenarios[0].question);
          this.submitQuery();
        }
      },
      error: () => {
        this.errorMsg.set('Unable to load curated scenarios from backend API.');
      },
    });
  }

  ngOnChanges(changes: SimpleChanges): void {
    if (changes['refreshTrigger'] && !changes['refreshTrigger'].firstChange && this.question().trim()) {
      this.submitQuery();
    }
  }

  selectScenario(sc: ScenarioItem): void {
    this.question.set(sc.question);
    this.submitQuery();
  }

  submitQuery(): void {
    const q = this.question().trim();
    if (!q) return;
    this.loading.set(true);
    this.errorMsg.set('');

    this.api
      .runQuery({
        question: q,
        openai_api_key: this.openAiKey().trim() || undefined,
        openai_base_url: this.openAiBaseUrl().trim() || undefined,
        openai_model: this.openAiModel().trim() || undefined,
      })
      .subscribe({
        next: (res) => {
          this.result.set(res);
          this.loading.set(false);
        },
        error: (err) => {
          this.errorMsg.set(err?.error?.detail || 'Failed to execute semantic query.');
          this.loading.set(false);
        },
      });
  }
}
