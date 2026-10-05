import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { queryKeysForSseEvent, RealtimeQueryInvalidation } from './sse';

type Listener = (event: { type: string; data: string }) => void;

class ControllableEventSource {
  static instances: ControllableEventSource[] = [];
  url: string;
  listeners = new Map<string, Listener[]>();

  constructor(url: string) {
    this.url = url;
    ControllableEventSource.instances.push(this);
  }

  addEventListener(type: string, listener: Listener) {
    const list = this.listeners.get(type) ?? [];
    list.push(listener);
    this.listeners.set(type, list);
  }

  removeEventListener() {}
  close() {}

  emit(type: string, data: unknown) {
    for (const listener of this.listeners.get(type) ?? []) {
      listener({ type, data: JSON.stringify(data) });
    }
  }
}

describe('queryKeysForSseEvent', () => {
  it('maps alert.updated onto alerts, the affected alert, and dashboard overview', () => {
    expect(queryKeysForSseEvent('alert.updated', { alert_id: 'alert-1' })).toEqual([
      { queryKey: ['alerts'] },
      { queryKey: ['alert', 'alert-1'] },
      { queryKey: ['dashboard', 'overview'] },
    ]);
  });

  it('maps rca.updated the same way and accepts id as a fallback field', () => {
    expect(queryKeysForSseEvent('rca.updated', { id: 'alert-9' })).toEqual([
      { queryKey: ['alerts'] },
      { queryKey: ['alert', 'alert-9'] },
      { queryKey: ['dashboard', 'overview'] },
    ]);
  });

  it('omits the alert detail key when no id is present', () => {
    expect(queryKeysForSseEvent('alert.updated', { status: 'FIRING' })).toEqual([
      { queryKey: ['alerts'] },
      { queryKey: ['dashboard', 'overview'] },
    ]);
  });

  it('does not invent keys for unrelated event types', () => {
    expect(queryKeysForSseEvent('connected', { alert_id: 'alert-1' })).toEqual([]);
    expect(queryKeysForSseEvent('message', { alert_id: 'alert-1' })).toEqual([]);
  });
});

describe('RealtimeQueryInvalidation', () => {
  beforeEach(() => {
    ControllableEventSource.instances = [];
    vi.stubGlobal('EventSource', ControllableEventSource);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('invalidates alerts, the affected alert, and dashboard overview from an alert SSE event', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const invalidateQueries = vi.spyOn(queryClient, 'invalidateQueries');

    render(
      <QueryClientProvider client={queryClient}>
        <RealtimeQueryInvalidation />
      </QueryClientProvider>,
    );

    await waitFor(() => expect(ControllableEventSource.instances.length).toBe(1));
    ControllableEventSource.instances[0].emit('alert.updated', { alert_id: 'alert-1', status: 'FIRING' });

    await waitFor(() => {
      expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['alerts'] });
      expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['alert', 'alert-1'] });
      expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['dashboard', 'overview'] });
    });
  });

  it('invalidates the same prefixes from an RCA SSE event', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const invalidateQueries = vi.spyOn(queryClient, 'invalidateQueries');

    render(
      <QueryClientProvider client={queryClient}>
        <RealtimeQueryInvalidation />
      </QueryClientProvider>,
    );

    await waitFor(() => expect(ControllableEventSource.instances.length).toBe(1));
    ControllableEventSource.instances[0].emit('rca.updated', { alert_id: 'alert-2' });

    await waitFor(() => {
      expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['alerts'] });
      expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['alert', 'alert-2'] });
      expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: ['dashboard', 'overview'] });
    });
  });
});

describe('live incident and RCA events', () => {
  beforeEach(() => {
    ControllableEventSource.instances = [];
    vi.stubGlobal('EventSource', ControllableEventSource);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('maps incident.updated to incident queries', () => {
    expect(queryKeysForSseEvent('incident.updated', { incident_id: 'i-1' })).toEqual([
      { queryKey: ['incidents'] },
      { queryKey: ['its', 'incidents'] },
    ]);
  });

  it('appends rca.trace steps into the run trace cache in sequence order', async () => {
    const queryClient = new QueryClient();
    queryClient.setQueryData(['rca-trace', 'run-1'], [{ sequence: 1, phase: 'a' }]);
    render(
      <QueryClientProvider client={queryClient}>
        <RealtimeQueryInvalidation />
      </QueryClientProvider>,
    );
    const source = ControllableEventSource.instances[ControllableEventSource.instances.length - 1]!;

    source.emit('rca.trace', { run_id: 'run-1', sequence: 3, event: { sequence: 3, phase: 'c' } });
    source.emit('rca.trace', { run_id: 'run-1', sequence: 2, event: { sequence: 2, phase: 'b' } });
    source.emit('rca.trace', { run_id: 'run-1', sequence: 2, event: { sequence: 2, phase: 'b' } });

    await waitFor(() =>
      expect(queryClient.getQueryData(['rca-trace', 'run-1'])).toEqual([
        { sequence: 1, phase: 'a' },
        { sequence: 2, phase: 'b' },
        { sequence: 3, phase: 'c' },
      ]),
    );
  });
});
