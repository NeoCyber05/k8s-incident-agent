import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchLabReadiness, fetchScenarioReadiness, fetchActiveLabRuns, startLabRun, cancelLabRun } from './api';

describe('lab API client', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('shows the server reason when a stop request is rejected', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, statusText: 'Conflict', json: async () => ({ detail: 'Simulator session ownership changed' }) }));
    await expect(cancelLabRun('run-1')).rejects.toThrow('Simulator session ownership changed');
  });

  it('loads runtime and Kubernetes readiness from the lab boundary', async () => {
    const payload = {
      ready: false,
      runtime: true,
      kubernetes: false,
      code: 'KUBERNETES_UNAVAILABLE',
    };
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => payload });
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchLabReadiness()).resolves.toEqual(payload);
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/lab/readiness');
  });

  it('loads scenario-scoped readiness checks with domain/suite/scenario query params', async () => {
    const payload = {
      ready: true,
      checks: [{ key: 'iot_target_resolved', met: true, message: 'resolved CAM-05' }],
    };
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => payload });
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      fetchScenarioReadiness({ domain: 'iot', suiteId: 'iot-demo', scenarioId: 'collector_gap' }),
    ).resolves.toEqual(payload);
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/lab/readiness?suite_id=iot-demo&scenario_id=collector_gap&domain=iot',
    );
  });

  it('filters active lab runs by domain', async () => {
    const payload = { items: [], total: 0 };
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => payload });
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchActiveLabRuns('iot')).resolves.toEqual(payload);
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/lab/runs?active=true&domain=iot');
  });

  it('passes idempotency_key/hold_for_demo/demo_hold_seconds through when starting a run', async () => {
    const payload = {
      run_id: 'run-1',
      accepted: 1,
      execution_mode: 'telemetry',
      message: 'queued',
    };
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => payload });
    vi.stubGlobal('fetch', fetchMock);

    const request = {
      suite_id: 'iot-demo',
      scenario_id: 'collector_gap',
      idempotency_key: 'demo-1',
      hold_for_demo: true,
      demo_hold_seconds: 120,
    };
    await expect(startLabRun(request)).resolves.toEqual(payload);
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/lab/runs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request),
    });
  });
});
