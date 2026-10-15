import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { RunbookListPage } from './RunbookListPage';
import { deleteRunbook, listRunbooks, type RunbookListItem } from './api';

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  return { ...actual, deleteRunbook: vi.fn(), listRunbooks: vi.fn(), fetchRunbook: vi.fn() };
});

const base: Omit<RunbookListItem, 'id' | 'title' | 'service' | 'severity'> = {
  symptoms: ['CrashLoopBackOff'],
  tags: ['k8s'],
  verified_date: null,
  author: null,
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <RunbookListPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('RunbookListPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listRunbooks).mockResolvedValue({
      items: [
        { ...base, id: 'rb-crash', title: 'Crash Loop', service: 'payment-service', severity: 'high' },
        { ...base, id: 'rb-net', title: 'Network Blip', service: 'network', severity: 'low', tags: ['network'] },
      ],
    });
    vi.mocked(deleteRunbook).mockResolvedValue(undefined);
  });

  it('shows a loading state before data arrives', () => {
    renderPage();
    expect(screen.getByText('Đang tải runbook…')).toBeInTheDocument();
  });

  it('renders an empty state when there are no runbooks', async () => {
    vi.mocked(listRunbooks).mockResolvedValue({ items: [] });
    renderPage();
    expect(await screen.findByText('Chưa có runbook nào')).toBeInTheDocument();
  });

  it('lists runbooks with title, service and severity', async () => {
    renderPage();
    expect(await screen.findByText('Crash Loop')).toBeInTheDocument();
    expect(screen.getByText('Network Blip')).toBeInTheDocument();
    expect(screen.getByText('payment-service')).toBeInTheDocument();
  });

  it('filters by search text', async () => {
    renderPage();
    await screen.findByText('Crash Loop');
    fireEvent.change(screen.getByRole('searchbox', { name: 'Tìm runbook' }), { target: { value: 'network' } });
    expect(screen.queryByText('Crash Loop')).not.toBeInTheDocument();
    expect(screen.getByText('Network Blip')).toBeInTheDocument();
  });

  it('confirms before deleting a runbook', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Xoá rb-crash' }));
    expect(confirm.mock.calls[0][0]).toMatch(/rb-crash/);
    await waitFor(() => expect(deleteRunbook).toHaveBeenCalledWith('rb-crash'));
  });

  it('does not delete when the confirm dialog is dismissed', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(false);
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Xoá rb-crash' }));
    expect(deleteRunbook).not.toHaveBeenCalled();
  });
});
