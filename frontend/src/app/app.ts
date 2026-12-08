import { Component, OnInit, inject, signal } from '@angular/core';
import { OntoGraphApiService } from './services/ontograph-api.service';
import { HealthStatus } from './models/api.models';
import { AskTraceComponent } from './views/ask-trace.component';
import { KnowledgeGraphComponent } from './views/knowledge-graph.component';
import { SparqlDocsComponent } from './views/sparql-docs.component';

export type AtlasView = 'ask' | 'graph' | 'sparql';

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [AskTraceComponent, KnowledgeGraphComponent, SparqlDocsComponent],
  templateUrl: './app.html',
  styleUrl: './app.css',
})
export class App implements OnInit {
  private readonly api = inject(OntoGraphApiService);

  readonly activeView = signal<AtlasView>('ask');
  readonly mobileMenuOpen = signal(false);
  readonly health = signal<HealthStatus | null>(null);
  readonly corpusRefresh = signal(0);

  ngOnInit(): void {
    this.refreshHealth();
  }

  refreshHealth(): void {
    this.api.getHealth().subscribe({
      next: (h) => this.health.set(h),
      error: () => this.health.set(null),
    });
  }

  switchView(view: AtlasView): void {
    this.activeView.set(view);
    this.mobileMenuOpen.set(false);
  }

  onCorpusMutated(): void {
    this.corpusRefresh.update((v) => v + 1);
    this.refreshHealth();
  }
}
