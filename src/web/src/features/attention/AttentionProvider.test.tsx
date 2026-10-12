import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { IncidentListItem } from '../incidents/types';
import type { ItsIncident } from '../livemap/types';
import { AttentionProvider, useAttention } from './AttentionProvider';

const { fetchIncidents, fetchItsOpenIncidents } = vi.hoisted(() => ({
  fetchIncidents: vi.fn(),
  fetchItsOpenIncidents: vi.fn(),
}));

vi.mock('../incidents/api', () => ({ fetchIncidents }));
vi.mock('../livemap/api', () => ({ fetchItsOpenIncidents }));

const incident = (id: string, overrides: Partial<IncidentListItem> = {}): IncidentListItem => ({
  id,
  title: `Incident ${id}`,
  status: 'OPEN',
  current_severity: 'warning',
  primary_subject: { kind: 'application', id: null, display_name: id },
  alert_count: 1,
  opened_at: '2026-10-11T08:00:00Z',
  last_operational_activity_at: '2026-10-11T08:00:00Z',
  activity_time_estimated: false,
  session_id: null,
  correlation_rule_label: 'fingerprint',
  ...overrides,
});

const itsIncident = (id: string, predictive = false): ItsIncident => ({
  incident_id: id,
  title: `ITS ${id}`,
  status: 'OPEN',
  opened_at: null,
  sites: [],
  root_nodes: [],
  roots: [],
  symptom_count: 0,
  root_alerts: [],
  blast_radius: null,
  updated_at: null,
  predictive,
});

function serve(incidents: IncidentListItem[], its: ItsIncident[] | Error) {
  fetchIncidents.mockResolvedValue({ items: incidents, next_cursor: null, total: incidents.length });
  if (its instanceof Error) fetchItsOpenIncidents.mockRejectedValue(its);
  else fetchItsOpenIncidents.mockResolvedValue({ incidents: its });
}

function Probe() {
  const attention = useAttention();
  if (!attention) return <p>no provider</p>;
  if (attention.isError) return <p>error</p>;
  if (!attention.summary) return <p>loading</p>;
  const { total, byDomain } = attention.summary;
  return (
    <div>
      <p data-testid="total">{`${total.real}/${total.predictive}`}</p>
      <p data-testid="its">{`${byDomain.its.real}/${byDomain.its.predictive}`}</p>
      <p data-testid="service">{`${byDomain.service.real}/${byDomain.service.predictive}`}</p>
      <ul aria-label="toasts">
        {attention.toasts.map((toast) => (
          <li key={toast.key}>
            {`${toast.kind}:${toast.item.id}`}
            <button type="button" onClick={() => attention.dismissToast(toast.key)}>{`dismiss ${toast.item.id}`}</button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function renderProvider() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <AttentionProvider>
        <Probe />
      </AttentionProvider>
    </QueryClientProvider>,
  );
  return queryClient;
}

const toastTexts = () => screen.queryAllByRole('listitem').map((item) => item.firstChild?.textContent);

describe('AttentionProvider', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    sessionStorage.clear();
  });

  afterEach(() => cleanup());

  it('returns null from useAttention outside the provider', () => {
    render(<Probe />);
    expect(screen.getByText('no provider')).toBeInTheDocument();
  });

  it('requests open incidents from both endpoints', async () => {
    serve([], []);
    renderProvider();
    await screen.findByTestId('total');
    expect(fetchIncidents).toHaveBeenCalledWith({ status: 'OPEN', limit: 100 });
    expect(fetchItsOpenIncidents).toHaveBeenCalled();
  });

  it('summarises counts per domain and treats the first load as a silent baseline', async () => {
    serve([incident('cam'), incident('cab'), incident('svc')], [itsIncident('cam'), itsIncident('cab', true)]);
    renderProvider();

    expect(await screen.findByTestId('total')).toHaveTextContent('2/1');
    expect(screen.getByTestId('its')).toHaveTextContent('1/1');
    expect(screen.getByTestId('service')).toHaveTextContent('1/0');
    expect(toastTexts()).toEqual([]);
    expect(JSON.parse(sessionStorage.getItem('aiops.attention.seen') ?? 'null')).toEqual({
      cam: false,
      cab: true,
      svc: false,
    });
  });

  it('queues an opened toast when a refetch brings a new incident', async () => {
    serve([incident('a')], []);
    const queryClient = renderProvider();
    await screen.findByTestId('total');

    serve([incident('a'), incident('b')], []);
    await act(() => queryClient.invalidateQueries());

    await waitFor(() => expect(toastTexts()).toEqual(['opened:b']));
  });

  it('queues an escalated toast when a predictive incident becomes real', async () => {
    serve([incident('cab')], [itsIncident('cab', true)]);
    const queryClient = renderProvider();
    await screen.findByTestId('total');

    serve([incident('cab')], [itsIncident('cab', false)]);
    await act(() => queryClient.invalidateQueries());

    await waitFor(() => expect(toastTexts()).toEqual(['escalated:cab']));
  });

  it('diffs against the snapshot stored for this tab session', async () => {
    sessionStorage.setItem('aiops.attention.seen', JSON.stringify({ a: false }));
    serve([incident('a'), incident('b')], []);
    renderProvider();

    await waitFor(() => expect(toastTexts()).toEqual(['opened:b']));
  });

  it('keeps at most three toasts, dropping the oldest', async () => {
    sessionStorage.setItem('aiops.attention.seen', JSON.stringify({}));
    serve(
      ['a', 'b', 'c', 'd'].map((id, index) => incident(id, { opened_at: `2026-10-11T0${index}:00:00Z` })),
      [],
    );
    renderProvider();

    // items are newest first (d, c, b, a); the three most recent pushes survive
    await waitFor(() => expect(toastTexts()).toEqual(['opened:c', 'opened:b', 'opened:a']));
  });

  it('removes a toast through dismissToast', async () => {
    sessionStorage.setItem('aiops.attention.seen', JSON.stringify({}));
    serve([incident('a')], []);
    renderProvider();
    await waitFor(() => expect(toastTexts()).toEqual(['opened:a']));

    act(() => screen.getByRole('button', { name: 'dismiss a' }).click());

    expect(toastTexts()).toEqual([]);
  });

  it('falls back to service-only counts when the ITS endpoint fails', async () => {
    serve([incident('cab')], new Error('ITS disabled'));
    renderProvider();

    expect(await screen.findByTestId('service')).toHaveTextContent('1/0');
    expect(screen.getByTestId('its')).toHaveTextContent('0/0');
  });

  it('reports an error when the incident list cannot be loaded', async () => {
    fetchIncidents.mockRejectedValue(new Error('down'));
    fetchItsOpenIncidents.mockResolvedValue({ incidents: [] });
    renderProvider();

    expect(await screen.findByText('error')).toBeInTheDocument();
  });
});
