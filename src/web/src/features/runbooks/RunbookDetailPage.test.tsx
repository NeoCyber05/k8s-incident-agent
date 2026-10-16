import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { RunbookDetailPage } from './RunbookDetailPage';

const original = { id: 'rb-test', title: 'Runbook test', service: 'camera', severity: 'high', symptoms: [], tags: [], verified_date: null, author: null, content: '## Original steps' };
let stored = { ...original };
let failSave = false;

beforeEach(() => {
  stored = { ...original };
  failSave = false;
  vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method === 'PATCH') {
      if (failSave) return new Response(JSON.stringify({ detail: 'Runbook đã thay đổi' }), { status: 409 });
      const body = JSON.parse(init.body as string);
      if (body.expected_content !== stored.content) return new Response('{}', { status: 409 });
      stored = { ...stored, content: body.content };
    }
    return new Response(JSON.stringify(stored), { status: 200 });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); });

function renderPage() {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={['/settings/runbooks/rb-test']}><Routes>
      <Route path="/settings/runbooks/:id" element={<RunbookDetailPage />} />
    </Routes></MemoryRouter>
  </QueryClientProvider>);
}

it('edits, previews and saves the runbook body', async () => {
  renderPage();
  await screen.findByRole('heading', { name: 'Original steps' });
  fireEvent.click(await screen.findByRole('button', { name: 'Chỉnh sửa' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Nội dung Markdown' }), { target: { value: '## Updated steps' } });
  expect(screen.getByRole('heading', { name: 'Updated steps' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Lưu thay đổi' }));
  await waitFor(() => expect(screen.queryByRole('textbox')).not.toBeInTheDocument());
  expect(screen.getByRole('heading', { name: 'Updated steps' })).toBeInTheDocument();
  expect(stored.content).toBe('## Updated steps');
});

it('discards cancelled edits', async () => {
  renderPage();
  await screen.findByRole('heading', { name: 'Original steps' });
  fireEvent.click(await screen.findByRole('button', { name: 'Chỉnh sửa' }));
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Discard this' } });
  fireEvent.click(screen.getByRole('button', { name: 'Huỷ' }));
  expect(screen.getByRole('heading', { name: 'Original steps' })).toBeInTheDocument();
  expect(stored.content).toBe('## Original steps');
});

it('keeps the draft after a save error and prevents empty saves', async () => {
  renderPage();
  await screen.findByRole('heading', { name: 'Original steps' });
  fireEvent.click(await screen.findByRole('button', { name: 'Chỉnh sửa' }));
  fireEvent.change(screen.getByRole('textbox'), { target: { value: '  ' } });
  expect(screen.getByRole('button', { name: 'Lưu thay đổi' })).toBeDisabled();
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'My draft' } });
  failSave = true;
  fireEvent.click(screen.getByRole('button', { name: 'Lưu thay đổi' }));
  expect(await screen.findByText('Runbook đã thay đổi')).toBeInTheDocument();
  expect(screen.getByRole('textbox')).toHaveValue('My draft');
  expect(stored.content).toBe('## Original steps');
});
