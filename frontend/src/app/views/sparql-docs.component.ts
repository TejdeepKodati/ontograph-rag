import { Component, EventEmitter, OnInit, Output, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { OntoGraphApiService } from '../services/ontograph-api.service';
import { DocChunk, SparqlResult } from '../models/api.models';

interface SparqlPreset {
  label: string;
  query: string;
}

const SPARQL_PRESETS: SparqlPreset[] = [
  {
    label: 'Services & Teams',
    query: `PREFIX ent: <http://example.org/enterprise#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

SELECT ?serviceLabel ?tier ?teamLabel ?oncall
WHERE {
  ?service a ent:Service ;
           rdfs:label ?serviceLabel ;
           ent:tier ?tier ;
           ent:ownedBy ?team .
  ?team rdfs:label ?teamLabel ;
        ent:oncallChannel ?oncall .
} ORDER BY ?tier ?serviceLabel`,
  },
  {
    label: 'Compliance Matrix',
    query: `PREFIX ent: <http://example.org/enterprise#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

SELECT ?controlLabel ?auditFrequency ?serviceLabel
WHERE {
  ?service ent:subjectTo ?control ;
           rdfs:label ?serviceLabel .
  ?control rdfs:label ?controlLabel ;
           ent:auditFrequency ?auditFrequency .
} ORDER BY ?controlLabel ?serviceLabel`,
  },
  {
    label: 'Incidents & Mitigations',
    query: `PREFIX ent: <http://example.org/enterprise#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

SELECT ?incidentLabel ?severity ?serviceLabel ?controlLabel
WHERE {
  ?incident a ent:Incident ;
            rdfs:label ?incidentLabel ;
            ent:severity ?severity ;
            ent:affectedService ?service ;
            ent:mitigatedBy ?control .
  ?service rdfs:label ?serviceLabel .
  ?control rdfs:label ?controlLabel .
} ORDER BY ?incidentLabel`,
  },
  {
    label: 'Test Write Guard (DELETE)',
    query: `PREFIX ent: <http://example.org/enterprise#>
DELETE WHERE { ent:SessionRedis ?p ?o }`,
  },
];

@Component({
  selector: 'app-sparql-docs',
  standalone: true,
  imports: [FormsModule],
  template: `
    <header class="page-header">
      <div>
        <h1 class="page-title">SPARQL &amp; Docs</h1>
        <p class="page-subtitle">
          Execute read-only SPARQL SELECT queries against the enterprise ontology and inspect or extend indexed runbook chunks.
        </p>
      </div>
    </header>

    <div class="sd-grid">
      <!-- SPARQL Workbench -->
      <section class="paper-panel" aria-label="Read-only SPARQL workbench">
        <div class="panel-top">
          <h2 class="panel-heading">Read-Only SPARQL Workbench</h2>
          <span class="badge mono">SELECT only</span>
        </div>

        <div class="preset-row">
          @for (preset of presets; track preset.label) {
            <button
              type="button"
              class="btn btn-sm"
              (click)="applyPreset(preset)"
            >
              {{ preset.label }}
            </button>
          }
        </div>

        <form (ngSubmit)="executeSparql()" class="sparql-form">
          <label class="field-label" for="sparql-editor">SPARQL Query</label>
          <textarea
            id="sparql-editor"
            rows="10"
            class="field-textarea mono sparql-textarea"
            [ngModel]="sparqlQuery()"
            (ngModelChange)="sparqlQuery.set($event)"
            name="sparqlQuery"
          ></textarea>

          <div class="form-actions">
            <span class="muted-note">Mutations (UPDATE, DELETE, INSERT, DROP, CLEAR, CREATE) are rejected.</span>
            <button type="submit" class="btn btn-primary" [disabled]="runningSparql() || !sparqlQuery().trim()">
              {{ runningSparql() ? 'Executing...' : 'Execute SELECT' }}
            </button>
          </div>
        </form>

        @if (sparqlError()) {
          <div class="alert-box alert-danger" role="alert" style="margin-top: 12px;">
            {{ sparqlError() }}
          </div>
        }

        @if (sparqlResult(); as res) {
          <div class="sparql-results-block">
            <div class="panel-top" style="margin-bottom: 8px;">
              <strong>Result Set</strong>
              <span class="badge badge-success mono">{{ res.row_count }} rows &middot; {{ res.elapsed_ms }} ms</span>
            </div>

            @if (res.rows.length > 0) {
              <div class="atlas-table-wrap">
                <table class="atlas-table mono">
                  <thead>
                    <tr>
                      @for (col of res.columns; track col) {
                        <th>?{{ col }}</th>
                      }
                    </tr>
                  </thead>
                  <tbody>
                    @for (row of res.rows; track $index) {
                      <tr>
                        @for (col of res.columns; track col) {
                          <td>{{ row[col] }}</td>
                        }
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            } @else {
              <p class="muted-note">Query returned zero rows.</p>
            }
          </div>
        }
      </section>

      <!-- Runbooks & Notes -->
      <section class="paper-panel" aria-label="Runbook chunks and engineering notes">
        <div class="panel-top">
          <h2 class="panel-heading">Runbook Corpus ({{ chunks().length }} chunks)</h2>
          <span class="badge mono">Okapi BM25</span>
        </div>

        <div style="margin-bottom: 12px;">
          <label class="field-label" for="doc-filter">Filter indexed sections</label>
          <input
            id="doc-filter"
            type="text"
            class="field-input"
            placeholder="Filter by service, incident ID, control, or keyword..."
            [ngModel]="docFilter()"
            (ngModelChange)="docFilter.set($event)"
          />
        </div>

        <div class="chunks-list">
          @for (ch of filteredChunks(); track ch.chunk_id) {
            <article class="doc-chunk-item">
              <div class="panel-top">
                <strong>{{ ch.doc_title }}</strong>
                <span class="badge mono">{{ ch.source }}</span>
              </div>
              <div class="mono chunk-sec">{{ ch.section }} &middot; {{ ch.chunk_id }}</div>
              <p class="chunk-text">{{ ch.content }}</p>
            </article>
          }
          @if (filteredChunks().length === 0) {
            <p class="muted-note">No runbook chunks match "{{ docFilter() }}".</p>
          }
        </div>

        <div class="note-divider">
          <h3 class="sub-heading">Add Runtime Engineering Note</h3>
          <form class="note-form" (ngSubmit)="submitNote()">
            <div class="note-row-two">
              <div>
                <label class="field-label" for="note-title">Note Title</label>
                <input
                  id="note-title"
                  type="text"
                  class="field-input"
                  placeholder="e.g., FraudEngine Failover Runbook"
                  [ngModel]="noteTitle()"
                  (ngModelChange)="noteTitle.set($event)"
                  name="noteTitle"
                />
              </div>
              <div>
                <label class="field-label" for="note-section">Section</label>
                <input
                  id="note-section"
                  type="text"
                  class="field-input"
                  placeholder="Engineering Note"
                  [ngModel]="noteSection()"
                  (ngModelChange)="noteSection.set($event)"
                  name="noteSection"
                />
              </div>
            </div>
            <div>
              <label class="field-label" for="note-content">Markdown Content</label>
              <textarea
                id="note-content"
                rows="3"
                class="field-textarea"
                placeholder="Describe architecture dependencies, SLAs, or incident mitigations..."
                [ngModel]="noteContent()"
                (ngModelChange)="noteContent.set($event)"
                name="noteContent"
              ></textarea>
            </div>
            <button
              type="submit"
              class="btn btn-primary"
              [disabled]="addingNote() || !noteTitle().trim() || !noteContent().trim()"
            >
              {{ addingNote() ? 'Indexing...' : 'Index Note into BM25' }}
            </button>
            @if (noteStatus()) {
              <div class="alert-box alert-success">{{ noteStatus() }}</div>
            }
            @if (noteError()) {
              <div class="alert-box alert-danger" role="alert">{{ noteError() }}</div>
            }
          </form>
        </div>
      </section>
    </div>
  `,
  styles: [`
    .sd-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 20px;
      align-items: start;
    }
    .sd-grid > *,
    .note-row-two > * {
      min-width: 0;
    }
    .panel-top {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 10px;
    }
    .panel-top .panel-heading {
      margin-bottom: 0;
    }
    .preset-row {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 12px;
    }
    .sparql-form {
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .sparql-textarea {
      font-size: 12.5px;
      background: var(--bg-canvas);
    }
    .form-actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .muted-note {
      font-size: 12px;
      color: var(--text-muted);
    }
    .sparql-results-block {
      margin-top: 16px;
      padding-top: 14px;
      border-top: 1px solid var(--border-hairline);
      min-width: 0;
    }
    .chunks-list {
      display: flex;
      flex-direction: column;
      gap: 10px;
      max-height: 410px;
      overflow-y: auto;
      padding-right: 4px;
    }
    .doc-chunk-item {
      border: 1px solid var(--border-hairline);
      border-radius: var(--radius-md);
      background: var(--bg-canvas);
      padding: 10px 12px;
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .chunk-sec {
      font-size: 11px;
      color: var(--text-muted);
      margin-bottom: 5px;
      overflow-wrap: anywhere;
    }
    .chunk-text {
      font-size: 12.5px;
      white-space: pre-line;
      overflow-wrap: anywhere;
    }
    .note-divider {
      margin-top: 18px;
      padding-top: 16px;
      border-top: 1px solid var(--border-hairline);
    }
    .sub-heading {
      font-family: var(--font-serif);
      font-size: 16px;
      margin-bottom: 10px;
    }
    .note-form {
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .note-row-two {
      display: grid;
      grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr);
      gap: 10px;
    }
    @media (max-width: 959px) {
      .sd-grid,
      .note-row-two {
        grid-template-columns: minmax(0, 1fr);
      }
    }
  `],
})
export class SparqlDocsComponent implements OnInit {
  @Output() corpusMutated = new EventEmitter<void>();

  private readonly api = inject(OntoGraphApiService);

  readonly presets = SPARQL_PRESETS;
  readonly sparqlQuery = signal(SPARQL_PRESETS[0].query);
  readonly runningSparql = signal(false);
  readonly sparqlResult = signal<SparqlResult | null>(null);
  readonly sparqlError = signal('');

  readonly chunks = signal<DocChunk[]>([]);
  readonly docFilter = signal('');
  readonly noteTitle = signal('');
  readonly noteSection = signal('Engineering Note');
  readonly noteContent = signal('');
  readonly addingNote = signal(false);
  readonly noteStatus = signal('');
  readonly noteError = signal('');

  readonly filteredChunks = computed(() => {
    const q = this.docFilter().trim().toLowerCase();
    const list = this.chunks();
    if (!q) return list;
    return list.filter(
      (c) =>
        c.doc_title.toLowerCase().includes(q) ||
        c.section.toLowerCase().includes(q) ||
        c.content.toLowerCase().includes(q) ||
        c.chunk_id.toLowerCase().includes(q),
    );
  });

  ngOnInit(): void {
    this.executeSparql();
    this.loadDocs();
  }

  applyPreset(preset: SparqlPreset): void {
    this.sparqlQuery.set(preset.query);
    this.executeSparql();
  }

  executeSparql(): void {
    const query = this.sparqlQuery().trim();
    if (!query) return;
    this.runningSparql.set(true);
    this.sparqlError.set('');

    this.api.runSparql(query).subscribe({
      next: (res) => {
        this.sparqlResult.set(res);
        this.runningSparql.set(false);
      },
      error: (err) => {
        this.sparqlResult.set(null);
        this.sparqlError.set(err?.error?.detail || 'SPARQL execution rejected.');
        this.runningSparql.set(false);
      },
    });
  }

  loadDocs(): void {
    this.api.getDocs().subscribe((res) => {
      this.chunks.set(res.chunks);
    });
  }

  submitNote(): void {
    this.addingNote.set(true);
    this.noteStatus.set('');
    this.noteError.set('');

    this.api
      .addNote({
        title: this.noteTitle().trim(),
        section: this.noteSection().trim() || 'Engineering Note',
        content: this.noteContent().trim(),
      })
      .subscribe({
        next: (res) => {
          this.addingNote.set(false);
          this.noteStatus.set(`Indexed "${res.chunk.doc_title}" into BM25 (${res.total_chunks} total chunks).`);
          this.noteTitle.set('');
          this.noteContent.set('');
          this.loadDocs();
          this.corpusMutated.emit();
        },
        error: (err) => {
          this.addingNote.set(false);
          this.noteError.set(err?.error?.detail || 'Failed to add note.');
        },
      });
  }
}
