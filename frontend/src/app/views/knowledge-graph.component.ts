import { Component, EventEmitter, OnInit, Output, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { OntoGraphApiService } from '../services/ontograph-api.service';
import { GraphEdge, GraphNode, GraphSummary } from '../models/api.models';

interface PositionedNode extends GraphNode {
  x: number;
  y: number;
  color: string;
  fillSoft: string;
}

interface PositionedEdge extends GraphEdge {
  pathD: string;
  labelX: number;
  labelY: number;
  labelWidth: number;
  highlighted: boolean;
  dimmed: boolean;
}

const KIND_PALETTE: Record<string, { color: string; fillSoft: string }> = {
  Service: { color: '#1D4ED8', fillSoft: '#EFF6FF' },
  Database: { color: '#047857', fillSoft: '#ECFDF5' },
  Team: { color: '#374151', fillSoft: '#F3F4F6' },
  ComplianceControl: { color: '#B45309', fillSoft: '#FFFBEB' },
  Incident: { color: '#B91C1C', fillSoft: '#FEF2F2' },
};

const SERVICE_LAYOUT_ORDER: Record<string, { row: number; col: number }> = {
  ApiGateway: { row: 0, col: 0 },
  AuthGateway: { row: 0, col: 1 },
  RateLimiter: { row: 0, col: 2 },
  BillingService: { row: 1, col: 0 },
  SettlementWorker: { row: 1, col: 1 },
  ComplianceReporter: { row: 1, col: 2 },
};

@Component({
  selector: 'app-knowledge-graph',
  standalone: true,
  imports: [FormsModule],
  template: `
    <header class="page-header">
      <div>
        <h1 class="page-title">Knowledge Graph</h1>
        <p class="page-subtitle">
          Interactive RDF/OWL enterprise topology. Filter by ontology class, inspect node relationships, or assert new triples in-memory.
        </p>
      </div>
      @if (graph(); as g) {
        <div class="graph-stats mono">
          <span class="badge">{{ g.nodes.length }} nodes</span>
          <span class="badge">{{ g.edges.length }} edges</span>
          <span class="badge badge-primary">{{ g.triple_count }} triples</span>
        </div>
      }
    </header>

    @if (graph(); as g) {
      <div class="filter-bar" role="toolbar" aria-label="Filter graph by ontology class">
        <button
          type="button"
          class="btn btn-sm"
          [class.btn-primary]="activeKind() === 'All'"
          (click)="setKindFilter('All')"
        >
          All Classes
        </button>
        @for (cls of g.classes; track cls.id) {
          <button
            type="button"
            class="btn btn-sm"
            [class.btn-primary]="activeKind() === cls.id"
            (click)="setKindFilter(cls.id)"
          >
            {{ cls.label }} ({{ cls.count }})
          </button>
        }
        @if (selectedNodeId()) {
          <button type="button" class="btn btn-sm" (click)="selectedNodeId.set('')">
            Clear Focus
          </button>
        }
      </div>
    }

    <div class="kg-layout">
      <div class="kg-canvas-col">
        <section class="paper-panel svg-panel" aria-label="Interactive RDF topology diagram">
          <div class="legend-strip">
            <span class="legend-item"><i class="dot" style="background:#1D4ED8"></i> Service</span>
            <span class="legend-item"><i class="dot" style="background:#047857"></i> Database</span>
            <span class="legend-item"><i class="dot" style="background:#374151"></i> Team</span>
            <span class="legend-item"><i class="dot" style="background:#B45309"></i> Compliance</span>
            <span class="legend-item"><i class="dot" style="background:#B91C1C"></i> Incident</span>
          </div>

          <div class="svg-scroll-frame">
            <svg
              [attr.viewBox]="'0 0 920 ' + svgHeight()"
              class="ontology-svg"
              role="img"
              aria-label="Enterprise Knowledge Graph SVG visualization"
            >
              <defs>
                <pattern id="atlas-grid" width="24" height="24" patternUnits="userSpaceOnUse">
                  <circle cx="1" cy="1" r="1" fill="#D5DCE4" />
                </pattern>
                <marker id="arrow-muted" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 0 1 L 8 5 L 0 9 z" fill="#94A3B8" />
                </marker>
                <marker id="arrow-active" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                  <path d="M 0 1 L 8 5 L 0 9 z" fill="#1D4ED8" />
                </marker>
              </defs>

              <rect x="0" y="0" width="920" [attr.height]="svgHeight()" fill="url(#atlas-grid)" opacity="0.55" />

              <!-- Edges -->
              @for (edge of positionedEdges(); track edge.source + edge.predicate + edge.target) {
                <g [attr.opacity]="edge.dimmed ? 0.2 : 1">
                  <path
                    [attr.d]="edge.pathD"
                    fill="none"
                    [attr.stroke]="edge.highlighted ? '#1D4ED8' : '#94A3B8'"
                    [attr.stroke-width]="edge.highlighted ? 2.2 : 1.25"
                    [attr.marker-end]="edge.highlighted ? 'url(#arrow-active)' : 'url(#arrow-muted)'"
                  />
                </g>
              }

              <!-- Nodes -->
              @for (node of positionedNodes(); track node.id) {
                <g
                  class="svg-node"
                  tabindex="0"
                  role="button"
                  [attr.aria-label]="node.label + ' (' + node.kind + ')'"
                  [attr.transform]="'translate(' + node.x + ',' + node.y + ')'"
                  (click)="selectNode(node.id)"
                  (keydown.enter)="selectNode(node.id)"
                  (keydown.space)="selectNode(node.id); $event.preventDefault()"
                >
                  @if (selectedNodeId() === node.id) {
                    <circle r="24" fill="none" stroke="#1D4ED8" stroke-width="2.5" stroke-dasharray="3 2" />
                  }
                  <circle
                    r="18"
                    [attr.fill]="node.fillSoft"
                    [attr.stroke]="node.color"
                    [attr.stroke-width]="selectedNodeId() === node.id ? 2.6 : 1.8"
                  />
                  <text y="4" text-anchor="middle" class="node-glyph" [attr.fill]="node.color">
                    {{ node.kind.slice(0, 2).toUpperCase() }}
                  </text>
                  <rect
                    x="-62"
                    y="22"
                    width="124"
                    height="18"
                    rx="4"
                    fill="#FFFFFF"
                    fill-opacity="0.92"
                    [attr.stroke]="selectedNodeId() === node.id ? '#1D4ED8' : '#E5E7EB'"
                    stroke-width="0.8"
                  />
                  <text y="34" text-anchor="middle" class="node-title-svg">
                    {{ shortLabel(node.label) }}
                  </text>
                </g>
              }

              <!-- Highlighted Edge Labels rendered above nodes -->
              <g class="edge-labels-layer">
                @for (edge of highlightedEdges(); track edge.source + edge.predicate + edge.target) {
                  <g class="edge-label-pill">
                    <rect
                      [attr.x]="edge.labelX - edge.labelWidth / 2"
                      [attr.y]="edge.labelY - 9"
                      [attr.width]="edge.labelWidth"
                      height="17"
                      rx="4"
                      fill="#FFFFFF"
                      stroke="#BFDBFE"
                      stroke-width="1"
                    />
                    <text
                      [attr.x]="edge.labelX"
                      [attr.y]="edge.labelY + 3"
                      text-anchor="middle"
                      class="edge-label-svg"
                    >
                      {{ edge.predicate }}
                    </text>
                  </g>
                }
              </g>
            </svg>
          </div>

          <div class="node-pill-strip" aria-label="Quick node selector">
            @for (node of positionedNodes(); track node.id) {
              <button
                type="button"
                class="node-pill mono"
                [class.selected]="selectedNodeId() === node.id"
                (click)="selectNode(node.id)"
              >
                {{ node.id }}
              </button>
            }
          </div>
        </section>
      </div>

      <aside class="kg-inspector-col">
        <section class="paper-panel" aria-label="Node inspector">
          <h2 class="panel-heading">Node Inspector</h2>
          @if (selectedNode(); as sn) {
            <div class="inspector-header">
              <div>
                <h3 class="inspector-title">{{ sn.label }}</h3>
                <div class="mono muted-uri">{{ sn.uri }}</div>
              </div>
              <span class="badge badge-primary">{{ sn.kind }}</span>
            </div>

            @if (metadataEntries().length > 0) {
              <dl class="meta-dl">
                @for (item of metadataEntries(); track item.key) {
                  <div class="meta-row">
                    <dt class="mono">{{ item.key }}</dt>
                    <dd class="mono">{{ item.value }}</dd>
                  </div>
                }
              </dl>
            }

            <div class="rel-group">
              <h4 class="rel-title">Outgoing Triples ({{ outgoingEdges().length }})</h4>
              @if (outgoingEdges().length > 0) {
                <ul class="rel-list">
                  @for (e of outgoingEdges(); track e.source + e.predicate + e.target) {
                    <li>
                      <span class="mono pred-tag">{{ e.predicate }}</span>
                      &rarr;
                      <button type="button" class="inline-link" (click)="selectNode(e.target)">{{ e.target }}</button>
                    </li>
                  }
                </ul>
              } @else {
                <p class="muted-note">No outgoing object edges.</p>
              }
            </div>

            <div class="rel-group">
              <h4 class="rel-title">Incoming Triples ({{ incomingEdges().length }})</h4>
              @if (incomingEdges().length > 0) {
                <ul class="rel-list">
                  @for (e of incomingEdges(); track e.source + e.predicate + e.target) {
                    <li>
                      <button type="button" class="inline-link" (click)="selectNode(e.source)">{{ e.source }}</button>
                      &rarr;
                      <span class="mono pred-tag">{{ e.predicate }}</span>
                    </li>
                  }
                </ul>
              } @else {
                <p class="muted-note">No incoming object edges.</p>
              }
            </div>
          } @else {
            <p class="muted-note">Select any node in the graph or pill strip to inspect its RDF URI, metadata, and neighbors.</p>
          }
        </section>

        <section class="paper-panel" aria-label="Add custom RDF triple">
          <h2 class="panel-heading">Assert RDF Triple</h2>
          <form class="triple-form" (ngSubmit)="submitTriple()">
            <div>
              <label class="field-label" for="triple-subj">Subject</label>
              <input
                id="triple-subj"
                type="text"
                class="field-input mono"
                placeholder="ent:FraudEngine"
                [ngModel]="tripleSubject()"
                (ngModelChange)="tripleSubject.set($event)"
                name="tripleSubject"
              />
            </div>
            <div>
              <label class="field-label" for="triple-pred">Predicate</label>
              <input
                id="triple-pred"
                type="text"
                class="field-input mono"
                placeholder="ent:dependsOn"
                [ngModel]="triplePredicate()"
                (ngModelChange)="triplePredicate.set($event)"
                name="triplePredicate"
              />
            </div>
            <div>
              <label class="field-label" for="triple-obj">Object</label>
              <input
                id="triple-obj"
                type="text"
                class="field-input mono"
                placeholder="ent:BillingService"
                [ngModel]="tripleObject()"
                (ngModelChange)="tripleObject.set($event)"
                name="tripleObject"
              />
            </div>
            <label class="checkbox-row">
              <input
                type="checkbox"
                [ngModel]="tripleIsLiteral()"
                (ngModelChange)="tripleIsLiteral.set($event)"
                name="tripleIsLiteral"
              />
              <span>Store object as literal value</span>
            </label>
            <button
              type="submit"
              class="btn btn-primary"
              [disabled]="addingTriple() || !tripleSubject().trim() || !triplePredicate().trim() || !tripleObject().trim()"
            >
              {{ addingTriple() ? 'Asserting...' : 'Add RDF Triple' }}
            </button>

            @if (tripleStatus()) {
              <div class="alert-box alert-success">{{ tripleStatus() }}</div>
            }
            @if (tripleError()) {
              <div class="alert-box alert-danger" role="alert">{{ tripleError() }}</div>
            }
          </form>
        </section>
      </aside>
    </div>
  `,
  styles: [`
    .graph-stats {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .filter-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 16px;
    }
    .kg-layout {
      display: grid;
      grid-template-columns: minmax(0, 1.55fr) minmax(0, 1fr);
      gap: 20px;
      align-items: start;
    }
    .kg-layout > * {
      min-width: 0;
    }
    .kg-inspector-col {
      display: flex;
      flex-direction: column;
      gap: 16px;
      min-width: 0;
    }
    .svg-panel {
      padding: 14px;
    }
    .legend-strip {
      display: flex;
      flex-wrap: wrap;
      gap: 14px;
      font-size: 12px;
      color: var(--text-muted);
      margin-bottom: 10px;
    }
    .legend-item {
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
    .dot {
      width: 9px;
      height: 9px;
      border-radius: 999px;
      display: inline-block;
    }
    .svg-scroll-frame {
      border: 1px solid var(--border-hairline);
      border-radius: var(--radius-md);
      background: #FAFBFC;
      overflow: hidden;
    }
    .ontology-svg {
      display: block;
      width: 100%;
      height: auto;
    }
    .svg-node {
      cursor: pointer;
    }
    .node-glyph {
      font-family: var(--font-mono);
      font-size: 11px;
      font-weight: 600;
    }
    .node-title-svg {
      font-family: var(--font-sans);
      font-size: 10.5px;
      font-weight: 600;
      fill: #111827;
    }
    .edge-label-svg {
      font-family: var(--font-mono);
      font-size: 9.5px;
      font-weight: 600;
      fill: #1D4ED8;
    }
    .node-pill-strip {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-top: 12px;
    }
    .node-pill {
      font-size: 11px;
      padding: 3px 8px;
      border-radius: 4px;
      border: 1px solid var(--border-hairline);
      background: var(--bg-canvas);
      cursor: pointer;
    }
    .node-pill.selected {
      background: var(--primary-soft);
      border-color: var(--primary);
      color: var(--primary);
      font-weight: 600;
    }
    .inspector-header {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 10px;
    }
    .inspector-title {
      font-size: 16px;
    }
    .muted-uri {
      font-size: 11px;
      color: var(--text-muted);
      word-break: break-all;
    }
    .meta-dl {
      margin: 0 0 12px;
      border: 1px solid var(--border-hairline);
      border-radius: var(--radius-sm);
      background: var(--bg-canvas);
      padding: 6px 10px;
    }
    .meta-row {
      display: flex;
      justify-content: space-between;
      gap: 8px;
      padding: 3px 0;
      font-size: 12px;
    }
    .meta-row dt {
      color: var(--text-muted);
    }
    .meta-row dd {
      margin: 0;
      font-weight: 600;
    }
    .rel-group {
      margin-top: 10px;
    }
    .rel-title {
      margin: 0 0 4px;
      font-size: 12px;
      color: var(--text-muted);
      text-transform: uppercase;
      letter-spacing: 0.03em;
    }
    .rel-list {
      margin: 0;
      padding-left: 16px;
      font-size: 12.5px;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .pred-tag {
      font-size: 11.5px;
      color: var(--text-muted);
    }
    .inline-link {
      background: none;
      border: none;
      padding: 0;
      color: var(--primary);
      font-family: var(--font-mono);
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      text-decoration: underline;
    }
    .muted-note {
      font-size: 12.5px;
      color: var(--text-muted);
    }
    .triple-form {
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .checkbox-row {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 12.5px;
      color: var(--text-muted);
      cursor: pointer;
    }
    @media (max-width: 959px) {
      .kg-layout {
        grid-template-columns: minmax(0, 1fr);
      }
    }
  `],
})
export class KnowledgeGraphComponent implements OnInit {
  @Output() graphMutated = new EventEmitter<void>();

  private readonly api = inject(OntoGraphApiService);

  readonly graph = signal<GraphSummary | null>(null);
  readonly activeKind = signal('All');
  readonly selectedNodeId = signal('AuthGateway');

  readonly tripleSubject = signal('ent:FraudEngine');
  readonly triplePredicate = signal('ent:dependsOn');
  readonly tripleObject = signal('ent:BillingService');
  readonly tripleIsLiteral = signal(false);
  readonly addingTriple = signal(false);
  readonly tripleStatus = signal('');
  readonly tripleError = signal('');

  readonly positionedNodes = computed<PositionedNode[]>(() => {
    const g = this.graph();
    if (!g) return [];

    const byKind: Record<string, GraphNode[]> = {};
    for (const n of g.nodes) {
      (byKind[n.kind] ??= []).push(n);
    }

    const posMap = new Map<string, { x: number; y: number }>();

    // Teams along left flank
    const teams = byKind['Team'] ?? [];
    teams.forEach((n, idx) => {
      const step = 320 / Math.max(1, teams.length);
      posMap.set(n.id, { x: 98, y: Math.round(135 + idx * step) });
    });

    // ComplianceControls along right flank
    const controls = byKind['ComplianceControl'] ?? [];
    controls.forEach((n, idx) => {
      const step = 320 / Math.max(1, controls.length);
      posMap.set(n.id, { x: 822, y: Math.round(135 + idx * step) });
    });

    // Incidents along top lane
    const incidents = byKind['Incident'] ?? [];
    incidents.forEach((n, idx) => {
      const span = 460;
      const startX = 460 - span / 2;
      const x = incidents.length === 1 ? 460 : Math.round(startX + (idx * span) / (incidents.length - 1));
      posMap.set(n.id, { x, y: 66 });
    });

    // Services across central lanes
    const services = byKind['Service'] ?? [];
    let extraIdx = 0;
    services.forEach((n) => {
      const slot = SERVICE_LAYOUT_ORDER[n.id];
      if (slot) {
        posMap.set(n.id, {
          x: 280 + slot.col * 180,
          y: 174 + slot.row * 118,
        });
      } else {
        posMap.set(n.id, {
          x: 280 + (extraIdx % 3) * 180,
          y: 402 + Math.floor(extraIdx / 3) * 88,
        });
        extraIdx += 1;
      }
    });

    const extraServiceRows = Math.max(0, Math.ceil(extraIdx / 3) - 1);
    const databaseY = 496 + extraServiceRows * 88;

    // Databases along bottom lane
    const databases = byKind['Database'] ?? [];
    databases.forEach((n, idx) => {
      const span = 440;
      const startX = 460 - span / 2;
      const x = databases.length === 1 ? 460 : Math.round(startX + (idx * span) / (databases.length - 1));
      posMap.set(n.id, { x, y: databaseY });
    });

    // Custom classes
    let customIdx = 0;
    for (const [kind, list] of Object.entries(byKind)) {
      if (['Team', 'ComplianceControl', 'Incident', 'Service', 'Database'].includes(kind)) {
        continue;
      }
      list.forEach((n) => {
        posMap.set(n.id, { x: 240 + (customIdx % 4) * 140, y: 120 + Math.floor(customIdx / 4) * 82 });
        customIdx += 1;
      });
    }

    return g.nodes.map((n) => {
      const coords = posMap.get(n.id) ?? { x: 460, y: 260 };
      const palette = KIND_PALETTE[n.kind] ?? { color: '#1D4ED8', fillSoft: '#EFF6FF' };
      return {
        ...n,
        x: coords.x,
        y: coords.y,
        color: palette.color,
        fillSoft: palette.fillSoft,
      };
    });
  });

  readonly svgHeight = computed(() => {
    const nodes = this.positionedNodes();
    if (nodes.length === 0) return 570;
    const maxY = Math.max(...nodes.map((n) => n.y));
    return Math.max(570, maxY + 74);
  });

  readonly positionedEdges = computed<PositionedEdge[]>(() => {
    const g = this.graph();
    const nodes = this.positionedNodes();
    if (!g || nodes.length === 0) return [];

    const byId = new Map(nodes.map((n) => [n.id, n]));
    const sel = this.selectedNodeId();
    const height = this.svgHeight();
    const placedLabels: Array<{ x: number; y: number }> = [];
    let highlightCounter = 0;

    return g.edges
      .map((edge, idx) => {
        const src = byId.get(edge.source);
        const tgt = byId.get(edge.target);
        if (!src || !tgt) return null;

        const dx = tgt.x - src.x;
        const dy = tgt.y - src.y;
        const dist = Math.hypot(dx, dy) || 1;
        const r = 21;
        const sx = src.x + (dx / dist) * r;
        const sy = src.y + (dy / dist) * r;
        const tx = tgt.x - (dx / dist) * r;
        const ty = tgt.y - (dy / dist) * r;

        // Subtle perpendicular arc so parallel edges remain legible
        const curveSign = idx % 2 === 0 ? 1 : -1;
        const offset = Math.min(34, Math.max(12, dist * 0.12)) * curveSign;
        const cx = (sx + tx) / 2 - (dy / dist) * offset;
        const cy = (sy + ty) / 2 + (dx / dist) * offset;

        const isConnected = sel ? edge.source === sel || edge.target === sel : false;
        const labelWidth = Math.max(66, Math.round(edge.predicate.length * 6.4 + 14));

        // Stagger curve parameter t for highlighted edges and keep clear of node circles
        let t = 0.5;
        if (isConnected) {
          t = highlightCounter % 2 === 0 ? 0.43 : 0.57;
          highlightCounter += 1;
        }
        const oneMinusT = 1 - t;
        let labelX = oneMinusT * oneMinusT * sx + 2 * oneMinusT * t * cx + t * t * tx;
        let labelY = oneMinusT * oneMinusT * sy + 2 * oneMinusT * t * cy + t * t * ty;

        if (isConnected) {
          for (const node of nodes) {
            if (Math.hypot(labelX - node.x, labelY - node.y) < 42) {
              labelY += labelY >= node.y ? 20 : -20;
            }
          }
          for (const prev of placedLabels) {
            if (Math.abs(labelX - prev.x) < labelWidth * 0.85 && Math.abs(labelY - prev.y) < 20) {
              labelY += labelY >= prev.y ? 19 : -19;
            }
          }
          labelX = Math.max(labelWidth / 2 + 8, Math.min(912 - labelWidth / 2, labelX));
          labelY = Math.max(16, Math.min(height - 16, labelY));
          placedLabels.push({ x: labelX, y: labelY });
        }

        return {
          ...edge,
          pathD: `M ${sx.toFixed(1)} ${sy.toFixed(1)} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${tx.toFixed(1)} ${ty.toFixed(1)}`,
          labelX: Math.round(labelX),
          labelY: Math.round(labelY),
          labelWidth,
          highlighted: isConnected,
          dimmed: Boolean(sel) && !isConnected,
        };
      })
      .filter((e): e is PositionedEdge => e !== null);
  });

  readonly highlightedEdges = computed(() =>
    this.positionedEdges().filter((e) => e.highlighted),
  );

  readonly selectedNode = computed(() => {
    const g = this.graph();
    const id = this.selectedNodeId();
    if (!g || !id) return null;
    return g.nodes.find((n) => n.id === id) ?? null;
  });

  readonly metadataEntries = computed(() => {
    const node = this.selectedNode();
    if (!node) return [];
    return Object.entries(node.metadata).map(([key, value]) => ({ key, value }));
  });

  readonly outgoingEdges = computed(() => {
    const g = this.graph();
    const id = this.selectedNodeId();
    if (!g || !id) return [];
    return g.edges.filter((e) => e.source === id);
  });

  readonly incomingEdges = computed(() => {
    const g = this.graph();
    const id = this.selectedNodeId();
    if (!g || !id) return [];
    return g.edges.filter((e) => e.target === id);
  });

  ngOnInit(): void {
    this.loadGraph();
  }

  loadGraph(): void {
    this.api.getGraph(this.activeKind()).subscribe((g) => {
      this.graph.set(g);
      if (this.selectedNodeId() && !g.nodes.some((n) => n.id === this.selectedNodeId())) {
        this.selectedNodeId.set(g.nodes[0]?.id ?? '');
      }
    });
  }

  setKindFilter(kind: string): void {
    this.activeKind.set(kind);
    this.loadGraph();
  }

  selectNode(nodeId: string): void {
    this.selectedNodeId.set(nodeId);
  }

  shortLabel(label: string): string {
    return label.length > 20 ? label.slice(0, 18) + '..' : label;
  }

  submitTriple(): void {
    this.addingTriple.set(true);
    this.tripleStatus.set('');
    this.tripleError.set('');

    this.api
      .addTriple({
        subject: this.tripleSubject().trim(),
        predicate: this.triplePredicate().trim(),
        object: this.tripleObject().trim(),
        obj_is_literal: this.tripleIsLiteral(),
      })
      .subscribe({
        next: (res) => {
          this.addingTriple.set(false);
          this.tripleStatus.set(`Triple added in-memory. Total graph triples: ${res.triple_count}.`);
          const subjShort = this.tripleSubject().trim().replace(/^ent:/, '');
          this.selectedNodeId.set(subjShort);
          this.loadGraph();
          this.graphMutated.emit();
        },
        error: (err) => {
          this.addingTriple.set(false);
          this.tripleError.set(err?.error?.detail || 'Failed to add RDF triple.');
        },
      });
  }
}
