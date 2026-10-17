import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AssistantTimeline } from './AssistantTimeline';
import { AssistantPage } from './AssistantPage';
import { ToolCallCard } from './ToolCallCard';
import * as sessionApi from './sessionApi';
import { SessionApiError } from './sessionApi';
import { reduceAssistantEvent as reduceEvent } from './reduceAssistantEvent';
import type { AssistantStreamEvent } from './types';
import type { ChatSessionSummary, SessionEventItem } from './sessionTypes';
import * as llmApi from '../llm/api';

function actionEvent(
  type: AssistantStreamEvent['type'],
  payload: Record<string, unknown>,
): AssistantStreamEvent {
  return {
    run_id: 'r-1',
    sequence: 1,
    timestamp: '2026-09-10T12:00:00Z',
    type,
    payload,
  };
}

vi.mock('./sessionApi', () => {
  class MockSessionApiError extends Error {
    code: string;
    active_run_id?: string;
    audit_url?: string;
    constructor(message: string, code: string, active_run_id?: string, audit_url?: string) {
      super(message);
      this.name = 'SessionApiError';
      this.code = code;
      this.active_run_id = active_run_id;
      this.audit_url = audit_url;
    }
  }

  return {
    SessionApiError: MockSessionApiError,
    createSession: vi.fn(),
    fetchSessions: vi.fn(),
    fetchSession: vi.fn(),
    fetchSessionEvents: vi.fn(),
    updateSessionScope: vi.fn(),
    archiveSession: vi.fn(),
    activateSession: vi.fn(),
    streamSession: vi.fn(),
  };
});

vi.mock('../llm/api', () => ({
  fetchChatModelOptions: vi.fn().mockResolvedValue({
    items: [{
      connection_id: 'gemini', name: 'Ops Gemini', provider: 'gemini', default_model: 'gemini-flash',
      models_source: 'catalog', models_updated_at: null,
      models: [{ id: 'gemini-pro', name: 'Gemini Pro', vendor: 'Google', kind: 'chat' }],
    }],
    assistant_default: null,
  }),
  updateSessionModel: vi.fn(),
}));

vi.mock('../targets/api', () => ({
  fetchTargets: vi.fn().mockResolvedValue([
    {
      target_id: 'hotel-reservation',
      application_id: 'hotel-reservation',
      namespace: 'hotel-res',
      observed_state: 'ready',
      observed_at: '2026-09-14T10:00:00Z',
    },
    {
      target_id: 'social-network',
      application_id: 'social-network',
      namespace: 'social-net',
      observed_state: 'ready',
      observed_at: '2026-09-14T10:00:00Z',
    },
  ]),
}));

vi.mock('../incidents/api', () => ({
  incidentKeys: { detail: (id: string) => ['incidents', 'detail', id] },
  fetchIncident: vi.fn().mockResolvedValue({ id: 'inc-1', alerts: [{ id: 'alert-1' }] }),
}));

vi.mock('../lab/api', () => ({
  fetchLabSuites: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  fetchLabScenarios: vi.fn().mockResolvedValue({ items: [], total: 0 }),
}));

function renderAssistant(initialRoute = '/assistant') {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialRoute]}>
        <Routes>
          <Route path="/assistant" element={<AssistantPage />} />
          <Route path="/assistant/:sessionId" element={<AssistantPage />} />
          <Route path="/alerts/:id" element={<p>alert workspace</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('AssistantPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    vi.mocked(sessionApi.fetchSessions).mockResolvedValue({ items: [] });
    vi.mocked(sessionApi.fetchSessionEvents).mockResolvedValue([]);
    vi.mocked(sessionApi.streamSession).mockResolvedValue(undefined);
    vi.mocked(llmApi.fetchChatModelOptions).mockResolvedValue({
      items: [{
        connection_id: 'gemini', name: 'Ops Gemini', provider: 'gemini', default_model: 'gemini-flash',
        models_source: 'catalog', models_updated_at: null,
        models: [{ id: 'gemini-pro', name: 'Gemini Pro', vendor: 'Google', kind: 'chat' }],
      }],
      assistant_default: null,
    });
    vi.mocked(llmApi.updateSessionModel).mockResolvedValue({
      id: 's-model', llm_selection: null, llm_selection_revision: 8,
    });
  });

  it('renders a practical empty state and suggestion buttons', () => {
    renderAssistant();
    expect(screen.getByRole('heading', { name: /bắt đầu một phiên điều tra/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /dịch vụ có mức sử dụng cpu/i })).toBeInTheDocument();
  });

  it('receives proactive analysis in an already open session without sending a message', async () => {
    vi.mocked(sessionApi.fetchSession).mockResolvedValue({
      id: 'session-1', kind: 'INCIDENT', status: 'ACTIVE', title: 'CB-01',
      scope: { type: 'SYSTEM' }, has_operator_activity: false, last_activity_at: '',
    });
    vi.mocked(sessionApi.fetchSessionEvents).mockResolvedValueOnce([]).mockResolvedValue([
      {
        id: 'proactive-1', session_id: 'session-1', sequence: 1, type: 'agent_message',
        payload: { content: 'CB-01 mất nguồn. Tôi đã bắt đầu điều tra.' },
        actor_source: 'AGENT', actor_id: 'rca', created_at: '2026-10-17T00:00:00Z',
      },
    ]);
    renderAssistant('/assistant/session-1');
    expect(await screen.findByText('CB-01 mất nguồn. Tôi đã bắt đầu điều tra.', {}, { timeout: 4_500 })).toBeInTheDocument();
    expect(sessionApi.streamSession).not.toHaveBeenCalled();
    expect(screen.getByRole('textbox')).toHaveValue('');
  });

  it('sends incident sessions back to their incident workspace', async () => {
    vi.mocked(sessionApi.fetchSession).mockResolvedValue({
      id: 'inc-chat', kind: 'INCIDENT', status: 'ACTIVE', title: 'CB-01 mất nguồn', incident_id: 'inc-1',
      scope: { type: 'SYSTEM' }, has_operator_activity: false, last_activity_at: '2026-10-17T00:00:00Z',
    });
    renderAssistant('/assistant/inc-chat');
    expect(await screen.findByText('alert workspace')).toBeInTheDocument();
  });

  it('scopes a new chat to the target from the query string', async () => {
    vi.mocked(sessionApi.createSession).mockResolvedValue({
      id: 'target-chat', kind: 'ADHOC', status: 'ACTIVE', title: 'Cuộc hội thoại mới',
      scope: { type: 'TARGET', target_id: 'CB-01' }, has_operator_activity: false, last_activity_at: '2026-10-17T00:00:00Z',
    });
    renderAssistant('/assistant?target=CB-01');
    expect(screen.getByText('CB-01')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('textbox', { name: /yêu cầu điều tra/i }), { target: { value: 'Kiểm tra tủ' } });
    fireEvent.click(screen.getByRole('button', { name: /gửi yêu cầu/i }));
    await waitFor(() => expect(sessionApi.createSession).toHaveBeenCalledWith(
      { type: 'TARGET', target_id: 'CB-01' }, null,
    ));
  });

  it('uses operator-facing language instead of implementation terminology', () => {
    renderAssistant();
    expect(screen.getByRole('heading', { name: /phân tích vận hành/i })).toBeInTheDocument();
    expect(screen.queryByText(/agent runtime/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/tin nhắn cho agent/i)).not.toBeInTheDocument();
  });

  it('puts agent narration before the tool card and answer in one timeline', () => {
    render(
      <AssistantTimeline
        items={[
          { kind: 'agent', sequence: 1, content: 'Mình sẽ kiểm tra metric.' },
          { kind: 'tool', sequence: 2, id: 'call-1', name: 'query_prometheus', status: 'success' },
          { kind: 'answer', sequence: 3, content: 'Baseline đã lệch.' },
        ]}
      />,
    );
    const items = screen.getAllByTestId('assistant-timeline-item');
    expect(items).toHaveLength(3);
    expect(items[0]).toHaveTextContent('Mình sẽ kiểm tra metric.');
    expect(items[1]).toHaveTextContent('Prometheus metrics');
    expect(items[2]).toHaveTextContent('Baseline đã lệch.');
  });

  it('shows a bot avatar for every assistant message', () => {
    render(
      <AssistantTimeline
        items={[
          { kind: 'agent', sequence: 1, content: 'Đang kiểm tra.' },
          { kind: 'answer', sequence: 2, content: 'Đã kiểm tra xong.' },
        ]}
      />,
    );

    expect(screen.getAllByLabelText('Trợ lý AI')).toHaveLength(2);
  });

  it('labels analysis narration but leaves the final answer unlabeled', () => {
    render(
      <AssistantTimeline
        items={[
          { kind: 'agent', sequence: 1, content: 'Đang kiểm tra.' },
          { kind: 'answer', sequence: 2, content: 'Đã kiểm tra xong.' },
        ]}
      />,
    );
    const items = screen.getAllByTestId('assistant-timeline-item');

    expect(items[0]).toHaveTextContent('Phân tích');
    expect(items[1]).not.toHaveTextContent('Kết luận');
  });

  it('puts a suggestion into the composer without sending it', () => {
    renderAssistant();
    fireEvent.click(screen.getByRole('button', { name: /dịch vụ có mức sử dụng cpu/i }));
    expect((screen.getByRole('textbox', { name: /yêu cầu điều tra/i }) as HTMLTextAreaElement).value).toContain('CPU');
  });

  it('pins a model chosen before the first message to that new chat only', async () => {
    vi.mocked(sessionApi.createSession).mockResolvedValue({
      id: 'new-chat', kind: 'ADHOC', status: 'ACTIVE', title: 'Cuộc hội thoại mới',
      scope: { type: 'SYSTEM' }, has_operator_activity: false, last_activity_at: '2026-10-11T10:00:00Z',
      llm_selection: { connection_id: 'gemini', model: 'gemini-pro' }, llm_selection_revision: 0,
    });
    vi.mocked(sessionApi.fetchSession).mockResolvedValue({
      id: 'new-chat', kind: 'ADHOC', status: 'ACTIVE', title: 'Cuộc hội thoại mới',
      scope: { type: 'SYSTEM' }, has_operator_activity: false, last_activity_at: '2026-10-11T10:00:00Z',
      llm_selection: { connection_id: 'gemini', model: 'gemini-pro' }, llm_selection_revision: 0,
    });

    renderAssistant();
    await screen.findByRole('option', { name: 'Gemini Pro · gemini-pro' });
    fireEvent.change(screen.getByLabelText('Model'), { target: { value: 'gemini|gemini-pro' } });
    fireEvent.change(screen.getByRole('textbox', { name: /yêu cầu điều tra/i }), {
      target: { value: 'Kiểm tra lỗi checkout' },
    });
    fireEvent.click(screen.getByRole('button', { name: /gửi yêu cầu/i }));

    await waitFor(() => expect(sessionApi.createSession).toHaveBeenCalledWith(
      { type: 'SYSTEM' }, { connection_id: 'gemini', model: 'gemini-pro' },
    ));
    expect(llmApi.updateSessionModel).not.toHaveBeenCalled();
  });

  it('changes a session model with its revision without editing the system binding', async () => {
    const mockSession: ChatSessionSummary = {
      id: 's-model', kind: 'ADHOC', status: 'ACTIVE', title: 'Phiên riêng',
      scope: { type: 'SYSTEM' }, has_operator_activity: false, last_activity_at: '2026-10-11T10:00:00Z',
      llm_selection: null, llm_selection_revision: 7,
    };
    vi.mocked(sessionApi.fetchSessions).mockResolvedValue({ items: [mockSession] });
    vi.mocked(sessionApi.fetchSession).mockResolvedValue(mockSession);

    renderAssistant('/assistant/s-model');
    await screen.findByRole('heading', { name: 'Phiên riêng' });
    await screen.findByRole('option', { name: 'Gemini Pro · gemini-pro' });
    fireEvent.change(screen.getByLabelText('Model'), { target: { value: 'gemini|gemini-pro' } });

    await waitFor(() => expect(llmApi.updateSessionModel).toHaveBeenCalledWith(
      's-model', { connection_id: 'gemini', model: 'gemini-pro' }, 7,
    ));
    expect(sessionApi.updateSessionScope).not.toHaveBeenCalled();
  });

  it('shows analysis activity while the streamed turn is pending', async () => {
    const mockSession: ChatSessionSummary = {
      id: 's-123',
      kind: 'ADHOC',
      status: 'ACTIVE',
      title: 'Cuộc hội thoại mới',
      scope: { type: 'SYSTEM' },
      has_operator_activity: false,
      last_activity_at: '2026-09-15T10:00:00Z',
    };
    vi.mocked(sessionApi.fetchSessions).mockResolvedValue({ items: [mockSession] });
    vi.mocked(sessionApi.fetchSession).mockResolvedValue(mockSession);

    let finishStream: (() => void) | undefined;
    vi.mocked(sessionApi.streamSession).mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          finishStream = resolve;
        }),
    );
    renderAssistant('/assistant/s-123');

    await screen.findByRole('heading', { name: 'Cuộc hội thoại mới' });

    fireEvent.change(screen.getByRole('textbox', { name: /yêu cầu điều tra/i }), {
      target: { value: 'Hệ thống đang như thế nào?' },
    });
    fireEvent.click(screen.getByRole('button', { name: /gửi yêu cầu/i }));

    expect(await screen.findByRole('status')).toHaveTextContent('Đang phân tích yêu cầu');
    finishStream?.();
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument());
  });

  it('presents the executed tool and distinguishes its query template', () => {
    render(
      <ToolCallCard
        item={{
          kind: 'tool',
          sequence: 1,
          id: 'call-1',
          name: 'query_prometheus_metric',
          status: 'running',
          arguments: { template_id: 'container_cpu_usage' },
        }}
      />,
    );

    expect(screen.getByText('Công cụ sử dụng')).toBeInTheDocument();
    expect(screen.queryByText('Nguồn dữ liệu')).not.toBeInTheDocument();
    expect(screen.getByText('Prometheus metrics')).toBeInTheDocument();
    expect(screen.getByText('container_cpu_usage')).toBeInTheDocument();
    expect(screen.getByText('Đang truy vấn')).toBeInTheDocument();
  });

  it('presents simulation inspection as an operator-facing data source', () => {
    render(
      <ToolCallCard
        item={{
          kind: 'tool',
          sequence: 1,
          id: 'call-lab',
          name: 'inspect_lab_runs',
          status: 'success',
        }}
      />,
    );

    expect(screen.getByText('Phiên vận hành')).toBeInTheDocument();
    expect(screen.getByText('Hoàn tất')).toBeInTheDocument();
  });

  it('does not show environment classification copy', () => {
    renderAssistant();
    expect(screen.getByRole('textbox', { name: 'Tin nhắn / Yêu cầu điều tra' })).toBeInTheDocument();
    expect(screen.queryByText(/production|lab|local|sandbox|mô phỏng|fixture/i)).not.toBeInTheDocument();
  });

  it('updates the same action card through approval, execution, and verification', () => {
    const proposed = reduceEvent([], actionEvent('action_proposed', { action_id: 'a-1', state: 'awaiting_approval' }));
    const approved = reduceEvent(proposed, actionEvent('approval_resolved', { action_id: 'a-1', state: 'approved' }));
    const done = reduceEvent(approved, actionEvent('verification_completed', { action_id: 'a-1', state: 'succeeded' }));
    expect(done).toHaveLength(1);
    expect(done[0]).toMatchObject({ kind: 'action', id: 'a-1', state: 'succeeded' });
  });

  it('replaces Cuộc hội thoại mới when session_updated event arrives', async () => {
    const mockSession: ChatSessionSummary = {
      id: 'session-up',
      kind: 'ADHOC',
      status: 'ACTIVE',
      title: 'Cuộc hội thoại mới',
      scope: { type: 'SYSTEM' },
      has_operator_activity: false,
      last_activity_at: '2026-09-15T10:00:00Z',
    };
    vi.mocked(sessionApi.fetchSessions).mockResolvedValue({ items: [mockSession] });
    vi.mocked(sessionApi.fetchSession).mockResolvedValue(mockSession);

    vi.mocked(sessionApi.streamSession).mockImplementation(
      async (_id, _msg, callbacks) => {
        callbacks.onEvent({
          run_id: 'run-1',
          sequence: 1,
          timestamp: '2026-09-15T10:00:01Z',
          type: 'session_updated',
          payload: { title: 'Kiểm tra lỗi CPU của Checkout' },
        });
      },
    );

    renderAssistant('/assistant/session-up');
    expect(await screen.findByRole('heading', { name: 'Cuộc hội thoại mới' })).toBeInTheDocument();

    fireEvent.change(screen.getByRole('textbox', { name: /yêu cầu điều tra/i }), {
      target: { value: 'Phân tích CPU checkout' },
    });
    fireEvent.click(screen.getByRole('button', { name: /gửi yêu cầu/i }));

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Kiểm tra lỗi CPU của Checkout' })).toBeInTheDocument();
    });
  });

  it('shows a non-destructive banner on SESSION_BUSY with active_run_id', async () => {
    const mockSession: ChatSessionSummary = {
      id: 'session-busy',
      kind: 'ADHOC',
      status: 'ACTIVE',
      title: 'Phiên điều tra bận',
      scope: { type: 'SYSTEM' },
      has_operator_activity: true,
      last_activity_at: '2026-09-15T10:00:00Z',
    };
    vi.mocked(sessionApi.fetchSessions).mockResolvedValue({ items: [mockSession] });
    vi.mocked(sessionApi.fetchSession).mockResolvedValue(mockSession);

    vi.mocked(sessionApi.streamSession).mockRejectedValue(
      new SessionApiError('Session is busy', 'SESSION_BUSY', 'run-active-999'),
    );

    renderAssistant('/assistant/session-busy');
    await screen.findByRole('heading', { name: 'Phiên điều tra bận' });

    fireEvent.change(screen.getByRole('textbox', { name: /yêu cầu điều tra/i }), {
      target: { value: 'Tin nhắn khi đang bận' },
    });
    fireEvent.click(screen.getByRole('button', { name: /gửi yêu cầu/i }));

    const busyBanner = await screen.findByRole('alert');
    expect(busyBanner).toHaveTextContent(/Phiên làm việc đang bận xử lý yêu cầu khác/);
    expect(busyBanner).toHaveTextContent(/run-active-999/);
    // User message remains visible in timeline
    expect(screen.getByText('Tin nhắn khi đang bận')).toBeInTheDocument();
  });

  it('offers Tiếp tục cuộc hội thoại on an archived session and calls activateSession', async () => {
    const mockSession: ChatSessionSummary = {
      id: 'session-archived',
      kind: 'ADHOC',
      status: 'ARCHIVED',
      title: 'Phiên cũ đã lưu trữ',
      scope: { type: 'SYSTEM' },
      has_operator_activity: true,
      last_activity_at: '2026-09-14T10:00:00Z',
    };
    vi.mocked(sessionApi.fetchSessions).mockResolvedValue({ items: [mockSession] });
    vi.mocked(sessionApi.fetchSession).mockResolvedValue(mockSession);
    vi.mocked(sessionApi.activateSession).mockResolvedValue({
      ...mockSession,
      status: 'ACTIVE',
    });

    renderAssistant('/assistant/session-archived');
    await screen.findByRole('heading', { name: 'Phiên cũ đã lưu trữ' });

    const activateBtn = screen.getByRole('button', { name: 'Tiếp tục cuộc hội thoại' });
    expect(activateBtn).toBeInTheDocument();

    fireEvent.click(activateBtn);
    await waitFor(() => {
      expect(sessionApi.activateSession).toHaveBeenCalledWith('session-archived');
    });
  });

  it('derives timeline from persisted events on session reload', async () => {
    const mockSession: ChatSessionSummary = {
      id: 'session-durable',
      kind: 'ADHOC',
      status: 'ACTIVE',
      title: 'Phiên có lịch sử',
      scope: { type: 'SYSTEM' },
      has_operator_activity: true,
      last_activity_at: '2026-09-15T10:00:00Z',
    };
    const mockEvents: SessionEventItem[] = [
      {
        id: 'ev-1',
        session_id: 'session-durable',
        sequence: 1,
        type: 'user_message',
        payload: { message: 'Kiểm tra lỗi pod payment' },
        actor_source: 'WEB',
        actor_id: 'web-operator',
        created_at: '2026-09-15T10:00:00Z',
      },
      {
        id: 'ev-2',
        session_id: 'session-durable',
        sequence: 2,
        type: 'agent_message',
        payload: { message: 'Đang kiểm tra pod payment...' },
        actor_source: 'AGENT',
        actor_id: 'agent',
        created_at: '2026-09-15T10:00:01Z',
      },
    ];
    vi.mocked(sessionApi.fetchSessions).mockResolvedValue({ items: [mockSession] });
    vi.mocked(sessionApi.fetchSession).mockResolvedValue(mockSession);
    vi.mocked(sessionApi.fetchSessionEvents).mockResolvedValue(mockEvents);

    renderAssistant('/assistant/session-durable');
    expect(await screen.findByText('Kiểm tra lỗi pod payment')).toBeInTheDocument();
    expect(screen.getByText('Đang kiểm tra pod payment...')).toBeInTheDocument();
  });

  it('loads older sessions with the server cursor', async () => {
    const summary = (id: string, title: string): ChatSessionSummary => ({
      id,
      kind: 'ADHOC',
      status: 'ACTIVE',
      title,
      scope: { type: 'SYSTEM' },
      has_operator_activity: true,
      last_activity_at: '2026-09-15T10:00:00Z',
    });
    vi.mocked(sessionApi.fetchSessions)
      .mockResolvedValueOnce({ items: [summary('s-1', 'Phiên mới')], next_cursor: 'cursor-2' })
      .mockResolvedValueOnce({ items: [summary('s-2', 'Phiên cũ trang hai')], next_cursor: null });

    renderAssistant();
    fireEvent.click(await screen.findByRole('button', { name: /tải thêm phiên cũ hơn/i }));

    expect(await screen.findByText('Phiên cũ trang hai')).toBeInTheDocument();
    expect(sessionApi.fetchSessions).toHaveBeenLastCalledWith({ kind: 'ADHOC', cursor: 'cursor-2' });
    expect(screen.queryByRole('button', { name: /tải thêm phiên cũ hơn/i })).not.toBeInTheDocument();
  });

  it('offers a jump to the latest message after the operator scrolls up', async () => {
    const mockSession: ChatSessionSummary = {
      id: 'session-long',
      kind: 'ADHOC',
      status: 'ACTIVE',
      title: 'Phiên dài',
      scope: { type: 'SYSTEM' },
      has_operator_activity: true,
      last_activity_at: '2026-09-15T10:00:00Z',
    };
    vi.mocked(sessionApi.fetchSessions).mockResolvedValue({ items: [mockSession] });
    vi.mocked(sessionApi.fetchSession).mockResolvedValue(mockSession);
    vi.mocked(sessionApi.fetchSessionEvents).mockResolvedValue([
      {
        id: 'ev-1',
        session_id: 'session-long',
        sequence: 1,
        type: 'user_message',
        payload: { message: 'Câu hỏi đầu tiên' },
        actor_source: 'WEB',
        actor_id: 'web-operator',
        created_at: '2026-09-15T10:00:00Z',
      },
    ]);

    renderAssistant('/assistant/session-long');
    await screen.findByText('Câu hỏi đầu tiên');
    const scroller = screen.getByRole('main');
    Object.defineProperty(scroller, 'scrollHeight', { configurable: true, value: 2000 });
    Object.defineProperty(scroller, 'clientHeight', { configurable: true, value: 400 });
    scroller.scrollTop = 100;
    fireEvent.scroll(scroller);

    fireEvent.click(await screen.findByRole('button', { name: /về tin mới nhất/i }));

    expect(scroller.scrollTop).toBe(2000);
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: /về tin mới nhất/i })).not.toBeInTheDocument(),
    );
  });
});
