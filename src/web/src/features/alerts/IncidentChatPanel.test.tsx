import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { IncidentChatPanel } from './IncidentChatPanel';
import type { AlertIncidentSummary } from '../../api/types';
import * as sessionApi from '../assistant/sessionApi';
import type { SessionEventItem } from '../assistant/sessionTypes';

vi.mock('../assistant/sessionApi', () => ({
  fetchSessionEvents: vi.fn(),
  streamSession: vi.fn(),
}));

function renderPanel(incidentPartial: Partial<AlertIncidentSummary> = {}) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  const incident: AlertIncidentSummary = {
    id: 'inc-1',
    status: 'OPEN',
    session_id: 'session-1',
    recovery_close_after: null,
    ...incidentPartial,
  };

  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <IncidentChatPanel incident={incident} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('IncidentChatPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('receives proactive incident messages while idle without an operator prompt', async () => {
    vi.mocked(sessionApi.fetchSessionEvents).mockResolvedValueOnce([]).mockResolvedValue([
      {
        id: 'proactive-1', session_id: 'session-1', sequence: 1, type: 'agent_message',
        payload: { content: 'Đã phát hiện mất nguồn CB-01. Đang phân tích bằng chứng.' },
        actor_source: 'AGENT', actor_id: 'rca', created_at: '2026-10-17T00:00:00Z',
      },
    ]);
    renderPanel();
    expect(await screen.findByText('Đã phát hiện mất nguồn CB-01. Đang phân tích bằng chứng.', {}, { timeout: 4_500 })).toBeInTheDocument();
    expect(sessionApi.streamSession).not.toHaveBeenCalled();
    expect(screen.getByRole('textbox')).toHaveValue('');
  });

  it('shows one shared timeline and durable deep link', async () => {
    const mockEvents: SessionEventItem[] = [
      {
        id: 'ev-1',
        session_id: 'session-1',
        sequence: 1,
        type: 'user_message',
        payload: { message: 'Kiểm tra lỗi DB', display_name: 'operator' },
        actor_source: 'TELEGRAM',
        actor_id: 'operator-1',
        created_at: '2026-09-15T10:00:00Z',
      },
    ];
    vi.mocked(sessionApi.fetchSessionEvents).mockResolvedValue(mockEvents);

    renderPanel({ status: 'OPEN', session_id: 'session-1' });

    expect(await screen.findByRole('region', { name: 'Thảo luận sự cố' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Mở toàn màn hình' })).toHaveAttribute(
      'href',
      '/assistant/session-1',
    );
    expect(await screen.findByText('@operator')).toBeInTheDocument();
    expect(screen.getByText('Kiểm tra lỗi DB')).toBeInTheDocument();
  });

  it('keeps a closed incident readable and disables sending', async () => {
    vi.mocked(sessionApi.fetchSessionEvents).mockResolvedValue([]);

    renderPanel({ status: 'CLOSED', session_id: 'session-1' });

    expect(await screen.findByText('Biên bản xử lý sự cố')).toBeInTheDocument();
    expect(screen.getByRole('textbox')).toBeDisabled();
  });

  it('displays a recovery countdown based on recovery_close_after', async () => {
    vi.mocked(sessionApi.fetchSessionEvents).mockResolvedValue([]);
    const closeAfter = new Date(Date.now() + 500 * 1000).toISOString();

    renderPanel({
      status: 'RECOVERY_PENDING',
      session_id: 'session-rec',
      recovery_close_after: closeAfter,
    });

    const countdown = await screen.findByTestId('recovery-countdown');
    expect(countdown).toBeInTheDocument();
    expect(countdown.textContent).toMatch(/Tự động đóng sau \d+s/);
  });
});
