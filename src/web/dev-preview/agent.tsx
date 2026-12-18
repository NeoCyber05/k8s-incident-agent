// Dev-only fixture page (not part of the production build): renders the assistant timeline
// without a backend so agent UI can be reviewed and screenshotted. Open /dev-preview/agent.html.
import React from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import '../src/app/styles.css';
import '../src/features/assistant/assistant.css';
import { AssistantTimeline } from '../src/features/assistant/AssistantTimeline';
import { AgentActivity } from '../src/features/assistant/AgentActivity';
import { KnownServicesContext } from '../src/features/assistant/serviceMentions';
import type { TimelineItem } from '../src/features/assistant/types';

const done = new URLSearchParams(window.location.search).get('state') === 'done';
const items: TimelineItem[] = [
  { kind: 'user', sequence: 1, content: 'Vì sao checkout-api trả 5xx từ 10:42?', actor: { source: 'WEB', actor_id: 'oncall' } } as TimelineItem,
  { kind: 'agent', sequence: 2, content: 'Mình sẽ đối chiếu tỉ lệ lỗi của `checkout-api` với log và các thay đổi gần đây.' },
  { kind: 'tool', sequence: 3, id: 'a', name: 'query_prometheus', status: 'success', durationMs: 412, arguments: { template_id: 'http_error_rate', service: 'checkout-api' }, summary: '5xx tăng từ 0.2% lên 18% lúc 10:42.' },
  { kind: 'tool', sequence: 4, id: 'b', name: 'query_loki', status: 'success', durationMs: 830, arguments: { service: 'checkout-api' } },
  { kind: 'tool', sequence: 5, id: 'c', name: 'get_k8s_events', status: done ? 'error' : 'running', durationMs: done ? 5000 : undefined, error: done ? 'timeout sau 5s' : undefined },
  ...(done ? [{ kind: 'answer', sequence: 6, content: '**Kết luận:** `checkout-api` lỗi do pool kết nối tới `postgres` cạn sau bản deploy 10:40.\n\n- Tỉ lệ 5xx: 0.2% → 18%\n- Log: `too many connections`\n\nĐề xuất: rollback hoặc tăng `max_connections`.' } as TimelineItem] : []),
];

createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={new QueryClient()}>
    <MemoryRouter>
      <KnownServicesContext.Provider value={new Set(['checkout-api', 'postgres'])}>
        <div className="app-shell" style={{ padding: '36px 0' }}>
          <div className="assistant-conversation" style={{ maxWidth: 860, margin: '0 auto' }}>
            <AssistantTimeline items={items} running={!done} />
            {done ? null : <AgentActivity phase="Đang đọc sự kiện Kubernetes" />}
          </div>
        </div>
      </KnownServicesContext.Provider>
    </MemoryRouter>
  </QueryClientProvider>,
);
