import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, it, expect, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { IncidentQueuePage } from './IncidentQueuePage';
import type { IncidentListResponse, IncidentSummaryResponse } from './types';

const { fetchIncidents, fetchIncidentSummary } = vi.hoisted(() => ({
  fetchIncidents: vi.fn(),
  fetchIncidentSummary: vi.fn(),
}));

vi.mock('./api', () => ({
  fetchIncidents,
  fetchIncidentSummary,
  incidentKeys: {
    all: ['incidents'] as const,
    summary: () => ['incidents', 'summary'] as const,
    lists: () => ['incidents', 'list'] as const,
    list: (filters: unknown) => ['incidents', 'list', filters] as const,
    details: () => ['incidents', 'detail'] as const,
    detail: (id: string) => ['incidents', 'detail', id] as const,
  },
  readIncidentFilters: (searchParams: URLSearchParams) => {
    const filters: Record<string, string> = {};
    const status = searchParams.get('status');
    const severity = searchParams.get('severity');
    const search = searchParams.get('search');
    const subject_kind = searchParams.get('subject_kind');
    if (status) filters.status = status;
    if (severity) filters.current_severity = severity;
    if (search) filters.search = search;
    if (subject_kind) filters.subject_kind = subject_kind;
    return filters;
  },
}));

const mockSummary: IncidentSummaryResponse = {
  open_count: 2,
  critical_count: 1,
  recovery_pending_count: 0,
  closed_count: 1,
};

const mockIncidentsResponse: IncidentListResponse = {
  items: [
    {
      id: 'inc-1',
      title: 'Dịch vụ frontend quá tải và lỗi kết nối database',
      status: 'OPEN',
      current_severity: 'critical',
      primary_subject: {
        kind: 'application',
        id: 'hotel-reservation',
        display_name: 'Hotel Reservation',
      },
      alert_count: 3,
      opened_at: '2026-09-23T10:00:00Z',
      last_operational_activity_at: '2026-09-23T10:15:00Z',
      activity_time_estimated: true,
      session_id: 'sess-1',
      correlation_rule_label: 'Gom nhóm theo phiên bản lab',
    },
    {
      id: 'inc-2',
      title: 'Cảnh báo không rõ đối tượng hạ tầng mạng với tiêu đề rất dài để kiểm tra việc rút gọn hiển thị trên giao diện hàng sự cố',
      status: 'RECOVERY_PENDING',
      current_severity: 'unknown',
      primary_subject: {
        kind: 'unknown',
        id: null,
        display_name: 'chưa xác định đối tượng',
      },
      alert_count: 1,
      opened_at: '2026-09-23T09:00:00Z',
      last_operational_activity_at: '2026-09-23T09:05:00Z',
      activity_time_estimated: false,
      session_id: null,
      correlation_rule_label: 'Gom nhóm theo Alertmanager',
    },
  ],
  next_cursor: null,
  total: 2,
};

function renderQueue(path = '/') {
  window.history.replaceState({}, '', path);
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <IncidentQueuePage />
      </BrowserRouter>
    </QueryClientProvider>,
  );
}

describe('IncidentQueuePage', () => {
  beforeEach(() => {
    window.history.replaceState({}, '', '/');
    fetchIncidents.mockReset();
    fetchIncidentSummary.mockReset();
    fetchIncidents.mockResolvedValue(mockIncidentsResponse);
    fetchIncidentSummary.mockResolvedValue(mockSummary);
  });

  it('renders operational summary and incident rows with truthful severity and estimated activity marker', async () => {
    renderQueue();

    expect(screen.getByRole('heading', { name: 'Sự cố' })).toBeInTheDocument();
    expect(screen.getByText('Vận hành')).toBeInTheDocument();

    const inspectLink = await screen.findByRole('link', { name: /xem sự cố inc-1/i });
    expect(inspectLink).toHaveAttribute('href', '/incidents/inc-1');

    // Estimated activity marker
    expect(screen.getByText('Thời điểm gần nhất (ước tính)')).toBeInTheDocument();

    // Truthful unknown severity display in table
    const table = screen.getByRole('table');
    expect(within(table).getByText('Chưa rõ mức độ')).toBeInTheDocument();

    // Primary subjects
    expect(screen.getByText('Hotel Reservation')).toBeInTheDocument();
    expect(screen.getByText('chưa xác định đối tượng')).toBeInTheDocument();

    // Raw alerts secondary route link
    const alertsLink = screen.getByRole('link', { name: /cảnh báo thô/i });
    expect(alertsLink).toHaveAttribute('href', '/alerts');
  });

  it('updates URL search parameters when filtering by status and severity', async () => {
    renderQueue();
    await screen.findByText('Hotel Reservation');

    fireEvent.change(screen.getByLabelText('Trạng thái sự cố'), { target: { value: 'OPEN' } });
    expect(window.location.search).toContain('status=OPEN');

    fireEvent.change(screen.getByLabelText('Mức độ nghiêm trọng'), { target: { value: 'critical' } });
    expect(window.location.search).toContain('status=OPEN');
    expect(window.location.search).toContain('severity=critical');

    await waitFor(() => {
      expect(fetchIncidents).toHaveBeenCalledWith(
        expect.objectContaining({ status: 'OPEN', current_severity: 'critical' }),
      );
    });
  });

  it('restores filters from URL search params on mount', async () => {
    renderQueue('/?status=OPEN&severity=critical&search=frontend');

    await waitFor(() => {
      expect(fetchIncidents).toHaveBeenCalledWith(
        expect.objectContaining({ status: 'OPEN', current_severity: 'critical', search: 'frontend' }),
      );
    });

    expect(screen.getByLabelText('Trạng thái sự cố')).toHaveValue('OPEN');
    expect(screen.getByLabelText('Mức độ nghiêm trọng')).toHaveValue('critical');
    expect(screen.getByLabelText('Tìm kiếm sự cố')).toHaveValue('frontend');
  });

  it('shows loading state while fetching incidents', () => {
    fetchIncidents.mockImplementation(() => new Promise(() => {}));
    renderQueue();

    expect(screen.getByRole('status')).toHaveAttribute('data-state', 'loading');
  });

  it('shows empty state when no incidents exist', async () => {
    fetchIncidents.mockResolvedValue({ items: [], total: 0, next_cursor: null });
    renderQueue();

    expect(await screen.findByText(/Sự cố sẽ xuất hiện khi Alertmanager gửi cảnh báo/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Chọn lỗi mô phỏng' })).toHaveAttribute('href', '/lab');
    expect(screen.getByRole('status')).toHaveAttribute('data-state', 'empty');
  });

  it('shows filtered empty state when filter criteria yield no results', async () => {
    fetchIncidents.mockResolvedValue({ items: [], total: 0, next_cursor: null });
    renderQueue('/?severity=critical');

    expect(await screen.findByText(/không tìm thấy sự cố phù hợp/i)).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveAttribute('data-state', 'empty');
  });

  it('shows error state with retry button on fetch failure', async () => {
    fetchIncidents.mockRejectedValueOnce(new Error('Connection timed out'));
    renderQueue();

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveAttribute('data-state', 'error');
    expect(screen.getByText('Connection timed out')).toBeInTheDocument();

    fetchIncidents.mockResolvedValue(mockIncidentsResponse);
    const retryBtn = screen.getByRole('button', { name: /thử lại/i });
    retryBtn.focus();
    expect(retryBtn).toHaveFocus();
    fireEvent.click(retryBtn);

    expect(await screen.findByText('Hotel Reservation')).toBeInTheDocument();
  });

  it('truncates long titles with title attribute and supports keyboard focus on inspect link', async () => {
    renderQueue();
    await screen.findByText('Hotel Reservation');

    const longTitleRow = screen.getByTitle(/Cảnh báo không rõ đối tượng hạ tầng mạng/i);
    expect(longTitleRow).toBeInTheDocument();

    const inspectLink = screen.getByRole('link', { name: /xem sự cố inc-1/i });
    inspectLink.focus();
    expect(inspectLink).toHaveFocus();
  });
});
