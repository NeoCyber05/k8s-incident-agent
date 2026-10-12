import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { LogFormatWizard } from './LogFormatWizard';
import {
  createLogFormat,
  detectFormat,
  fetchLlmTarget,
  fetchSnippets,
  inferWithLlm,
  listServices,
  previewFormat,
  type DetectResponse,
  type PreviewResponse,
} from './api';

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  return {
    ...actual,
    createLogFormat: vi.fn(),
    detectFormat: vi.fn(),
    fetchLlmTarget: vi.fn(),
    fetchSnippets: vi.fn(),
    inferWithLlm: vi.fn(),
    listServices: vi.fn(),
    previewFormat: vi.fn(),
    updateLogFormat: vi.fn(),
  };
});

const detection: DetectResponse = {
  records: ['2026-10-11 10:00:01 ERROR boom\n\tat x', '2026-10-11 10:00:02 INFO ok'],
  truncated: false,
  multiline: { first_line_pattern: '^\\d\\d\\d\\d-', max_lines: 200 },
  candidates: [
    {
      detector_id: 'timestamp_level_message',
      parser: 'regexp',
      parser_expression: '^(?P<timestamp>\\S+ \\S+) (?P<level>[A-Z]+) (?P<message>(?s:.*))$',
      field_mapping: { timestamp: 'timestamp', severity: 'level', message: 'message' },
      severity_mapping: { warning: 'WARN' },
      match_ratio: 1,
    },
    { detector_id: 'raw', parser: 'raw', parser_expression: null, field_mapping: {}, severity_mapping: {}, match_ratio: 1 },
  ],
  suggest_llm: false,
};

const preview: PreviewResponse = {
  match_ratio: 0.5,
  rows: [
    { index: 0, matched: true, fields: { timestamp: '2026-10-11 10:00:01', level: 'ERROR', message: 'boom' },
      semantic: { timestamp: '2026-10-11T10:00:01Z', severity: 'ERROR', message: 'boom', event_type: 'unknown' } },
    { index: 1, matched: false, fields: {}, semantic: { timestamp: '', severity: 'INFO', message: 'x', event_type: 'unknown' } },
  ],
  failed_indexes: [1],
  query_templates: { error_logs: '{...}' },
};

function renderWizard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <LogFormatWizard mode="new" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

async function reachPreview() {
  fireEvent.change(screen.getByLabelText(/log mẫu/i), { target: { value: 'sample' } });
  fireEvent.click(screen.getByRole('button', { name: 'Phân tích' }));
  await screen.findByText(/khớp 1\/2 bản ghi/i);
}

describe('LogFormatWizard', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(detectFormat).mockResolvedValue(detection);
    vi.mocked(previewFormat).mockResolvedValue(preview);
    vi.mocked(fetchLlmTarget).mockResolvedValue({ configured: true, provider: 'gemini', model: 'gemini-2.5-flash' });
    vi.mocked(listServices).mockResolvedValue({ items: ['payment-service', 'sample-service'] });
    vi.mocked(fetchSnippets).mockResolvedValue({
      targets: { alloy: 'loki.process "x" {}', otel_collector: 'receivers: {}', fluent_bit: '[INPUT]', curl: 'curl ...' },
    });
  });

  it('detects, previews, maps and saves a profile, then shows connection snippets', async () => {
    vi.mocked(createLogFormat).mockResolvedValue({
      log_type: 'spring_app', parser: 'regexp', parser_expression: null, field_mapping: {}, severity_mapping: {},
      multiline: null, query_templates: {}, builtin: false, services: ['payment-service'], source: {}, revision: 1, updated_at: null,
    });
    renderWizard();
    await reachPreview();
    expect(detectFormat).toHaveBeenCalledWith('sample');
    expect(screen.getByText('Không khớp')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Tiếp' }));
    expect(screen.getByLabelText('Mức độ')).toHaveValue('level');
    fireEvent.click(screen.getByRole('button', { name: 'Tiếp' }));

    fireEvent.change(screen.getByLabelText(/tên log_type/i), { target: { value: 'spring_app' } });
    fireEvent.click(await screen.findByLabelText('payment-service'));
    fireEvent.click(screen.getByRole('button', { name: 'Lưu profile' }));

    await waitFor(() => expect(createLogFormat).toHaveBeenCalled());
    const payload = vi.mocked(createLogFormat).mock.calls[0][0];
    expect(payload.draft.log_type).toBe('spring_app');
    expect(payload.services).toEqual(['payment-service']);
    expect(payload.sample_records).toEqual(detection.records);
    expect(payload.source).toEqual({ detector_id: 'timestamp_level_message', llm_assisted: false });
    expect(await screen.findByText('loki.process "x" {}')).toBeInTheDocument();
  });

  it('requires explicit consent before sending samples to the configured LLM', async () => {
    vi.mocked(detectFormat).mockResolvedValue({ ...detection, suggest_llm: true });
    vi.mocked(inferWithLlm).mockResolvedValue({ ...detection.candidates[0], detector_id: 'llm' });
    renderWizard();
    await reachPreview();
    expect(await screen.findByText(/gemini \/ gemini-2.5-flash/)).toBeInTheDocument();
    const tryAi = screen.getByRole('button', { name: 'Thử AI' });
    expect(tryAi).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/đồng ý gửi/i));
    fireEvent.click(tryAi);
    await waitFor(() => expect(inferWithLlm).toHaveBeenCalledWith(detection.records));
  });

  it('shows the server message when preview rejects the expression', async () => {
    vi.mocked(previewFormat).mockRejectedValue(new Error('nested unbounded quantifiers'));
    renderWizard();
    fireEvent.change(screen.getByLabelText(/log mẫu/i), { target: { value: 'sample' } });
    fireEvent.click(screen.getByRole('button', { name: 'Phân tích' }));
    expect(await screen.findByText(/nested unbounded quantifiers/)).toBeInTheDocument();
  });
});
