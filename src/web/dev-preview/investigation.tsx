// Dev-only fixture page (not in the production build): the incident investigation workspace without a backend.
import React from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import '../src/app/styles.css';
import '../src/features/assistant/assistant.css';
import '../src/features/alerts/alerts.css';
import '../src/features/incidents/incidents.css';
import { InvestigationWorkspace } from '../src/features/investigation/InvestigationWorkspace';
import type { AlertDetail, RcaRun, TraceEvent } from '../src/api/types';

const at = '2026-09-04T04:01:00Z';
const step = (sequence: number, phase: string, tool: string, rationale: string, observation: string): TraceEvent => ({
  id: `evt-${sequence}`, sequence, phase, kind: 'tool_action', status: 'completed', tool, redacted_args: {}, rationale_summary: rationale, observation_summary: observation, evidence_ids: [],
} as unknown as TraceEvent);

const alert: AlertDetail = {
  id: 'alert-1', fingerprint: 'fp-1', alert_name: 'High latency on flight-query-api', service: 'flight-query-api', environment: 'production',
  severity: 'critical', status: 'FIRING', starts_at: '2026-09-04T04:00:00Z', ends_at: null, received_at: '2026-09-04T04:00:01Z', version: 1,
  labels: { namespace: 'travel' }, annotations: { summary: 'p99 latency above 2s' }, notifications: [],
  incident: { id: 'inc-42', status: 'OPEN', session_id: 'sess-42', recovery_close_after: null },
};

const hyp = (id: string, title: string, status: 'VALIDATED' | 'INCONCLUSIVE' | 'INVALIDATED', confidence: number, rank: number | null, parent: string | null = null) => ({
  id, parent_id: parent, title, service: 'flight-db', status, confidence, rationale: title, supporting_evidence_ids: [], counter_evidence_ids: [], missing_information: [], root_cause_rank: rank,
});

const run: RcaRun = {
  id: 'run-1', analysis_version: 1, state: 'COMPLETED', started_at: '2026-09-04T04:00:00Z', completed_at: '2026-09-04T04:02:00Z',
  report: {
    id: 'report-1', summary: 'CPU exhaustion on flight-db slows search.', overall_confidence: 0.86, missing_data: [], created_at: at,
    root_causes: [{ rank: 1, title: 'DB CPU exhaustion', explanation: 'CPU on flight-db hit 98%.', confidence: 0.86, evidence_ids: [], service: 'flight-db', causal_chain: [] }],
    suggested_actions: [{ priority: 1, action: 'Scale flight-db', reason: 'Relieve CPU', risk: 'MEDIUM' }],
    trace_events: [
      step(1, 'collection', 'query_metrics', 'Thu thập metric dịch vụ', '42 chuỗi metric, 3 bất thường'),
      step(2, 'topology', 'get_topology', 'Dựng đồ thị phụ thuộc', 'flight-query-api → flight-db'),
      step(3, 'gala_agent', 'query_logs', '[flight-db] Check CPU saturation', 'CPU > 95% trong 6 phút'),
      step(4, 'synthesis', 'synthesize', 'Tổng hợp', 'Kết luận DB CPU exhaustion'),
    ],
    hypotheses: [hyp('h1', 'DB CPU exhaustion', 'VALIDATED', 0.86, 1), hyp('h2', 'Network latency spike', 'INCONCLUSIVE', 0.4, null), hyp('h3', 'Excessive DB locks', 'INVALIDATED', 0.05, null)],
  },
  evidences: [],
} as unknown as RcaRun;

createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter>
      <div className="app-shell"><main className="workspace" style={{ paddingTop: 20 }}>
        <InvestigationWorkspace alert={alert} run={run} />
      </main></div>
    </MemoryRouter>
  </QueryClientProvider>,
);
