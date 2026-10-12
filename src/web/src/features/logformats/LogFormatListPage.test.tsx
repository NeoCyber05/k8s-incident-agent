import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { LogFormatListPage } from './LogFormatListPage';
import { deleteLogFormat, listLogFormats, type LogFormat } from './api';

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  return { ...actual, deleteLogFormat: vi.fn(), listLogFormats: vi.fn() };
});

const base: Omit<LogFormat, 'log_type' | 'builtin' | 'services'> = {
  parser: 'json', parser_expression: null, field_mapping: {}, severity_mapping: {}, multiline: null,
  query_templates: {}, source: {}, revision: null, updated_at: null,
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <LogFormatListPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('LogFormatListPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listLogFormats).mockResolvedValue({
      items: [
        { ...base, log_type: 'application_json', builtin: true, services: [] },
        { ...base, log_type: 'spring_app', builtin: false, services: ['payment-service'], revision: 2 },
      ],
    });
    vi.mocked(deleteLogFormat).mockResolvedValue(undefined);
  });

  it('lists built-in and custom profiles with the right actions', async () => {
    renderPage();
    expect(await screen.findByText('application_json')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Dùng làm mẫu application_json' })).toHaveAttribute(
      'href', '/settings/log-formats/new?from=application_json',
    );
    expect(screen.getByRole('link', { name: 'Chỉnh sửa spring_app' })).toHaveAttribute('href', '/settings/log-formats/spring_app/edit');
    expect(screen.queryByRole('button', { name: 'Xoá application_json' })).not.toBeInTheDocument();
  });

  it('filters by search text and source', async () => {
    renderPage();
    await screen.findByText('application_json');
    fireEvent.change(screen.getByRole('searchbox', { name: 'Tìm định dạng log' }), { target: { value: 'payment' } });
    expect(screen.queryByText('application_json')).not.toBeInTheDocument();
    expect(screen.getByText('spring_app')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', { name: 'Lọc theo nguồn' }), { target: { value: 'builtin' } });
    expect(screen.getByText('Không có profile khớp bộ lọc')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Xoá bộ lọc' }));
    expect(screen.getByText('application_json')).toBeInTheDocument();
  });

  it('expands a row to show field mapping details', async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Xem chi tiết application_json' }));
    expect(screen.getByText('Ánh xạ trường')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Ẩn chi tiết application_json' })).toHaveAttribute('aria-expanded', 'true');
  });

  it('confirms and force-deletes a profile bound to services', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Xoá spring_app' }));
    expect(confirm.mock.calls[0][0]).toMatch(/payment-service/);
    await waitFor(() => expect(deleteLogFormat).toHaveBeenCalledWith('spring_app', true));
  });
});
