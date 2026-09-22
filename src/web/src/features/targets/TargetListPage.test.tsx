import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { TargetListPage } from './TargetListPage';
import { fetchTargets } from './api';
import type { OperationalTargetSummary } from '../../api/types';

vi.mock('./api', () => ({
  fetchTargets: vi.fn(),
}));

function renderWithClient(ui: React.ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
      },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        {ui}
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe('TargetListPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders loading state initially', () => {
    vi.mocked(fetchTargets).mockImplementation(() => new Promise(() => {}));
    renderWithClient(<TargetListPage />);
    expect(screen.getByText('Đang tải danh sách mục tiêu...')).toBeInTheDocument();
  });

  it('renders empty state when no targets exist', async () => {
    vi.mocked(fetchTargets).mockResolvedValue([]);
    renderWithClient(<TargetListPage />);
    expect(await screen.findByText('Không có mục tiêu vận hành nào')).toBeInTheDocument();
  });

  it('renders error state when fetch fails', async () => {
    vi.mocked(fetchTargets).mockRejectedValue(new Error('Network error'));
    renderWithClient(<TargetListPage />);
    expect(await screen.findByText('Không thể tải danh sách mục tiêu')).toBeInTheDocument();
    expect(screen.getByText('Network error')).toBeInTheDocument();
  });

  it('renders targets with ready, degraded, and failed states and correct endpoint ports', async () => {
    const mockTargets: OperationalTargetSummary[] = [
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
        observed_state: 'degraded',
        observed_at: '2026-09-14T10:05:00Z',
      },
      {
        target_id: 'custom-app',
        application_id: 'custom-app',
        namespace: 'custom-ns',
        observed_state: 'failed',
        observed_at: '2026-09-14T10:10:00Z',
      },
    ];

    vi.mocked(fetchTargets).mockResolvedValue(mockTargets);
    renderWithClient(<TargetListPage />);

    expect((await screen.findAllByText('hotel-reservation'))[0]).toBeInTheDocument();
    expect(screen.getAllByText('social-network')[0]).toBeInTheDocument();
    expect(screen.getAllByText('custom-app')[0]).toBeInTheDocument();

    // Badges for observed states
    expect(screen.getByText('ready')).toBeInTheDocument();
    expect(screen.getByText('degraded')).toBeInTheDocument();
    expect(screen.getByText('failed')).toBeInTheDocument();

    // Endpoints
    const hotelEndpoint = screen.getByRole('link', { name: /port 32010/i });
    expect(hotelEndpoint).toHaveAttribute('href', 'http://localhost:32010');

    const socialEndpoint = screen.getByRole('link', { name: /port 32011/i });
    expect(socialEndpoint).toHaveAttribute('href', 'http://localhost:32011');
  });

  it('strictly forbids environment-classification labels', async () => {
    vi.mocked(fetchTargets).mockResolvedValue([
      {
        target_id: 'hotel-reservation',
        application_id: 'hotel-reservation',
        namespace: 'hotel-res',
        observed_state: 'ready',
        observed_at: '2026-09-14T10:00:00Z',
      },
    ]);
    const { container } = renderWithClient(<TargetListPage />);
    await screen.findAllByText('hotel-reservation');

    const text = container.textContent?.toLowerCase() ?? '';
    expect(text).not.toMatch(/\bproduction\b/i);
    expect(text).not.toMatch(/\blab\b/i);
    expect(text).not.toMatch(/\bsandbox\b/i);
    expect(text).not.toMatch(/\blocal\b/i);
    expect(text).not.toMatch(/\bsimulation\b/i);
    expect(text).not.toMatch(/\bfixture\b/i);
  });
});
