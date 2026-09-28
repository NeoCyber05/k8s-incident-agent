import { describe, expect, it } from 'vitest';
import { buildMapModel, formatEta, haversineMeters, metricRows, worstHealth, zoneForPoints } from './model';
import { forecastState, powerOutageIncident, powerOutageState, topologyFixture } from './fixtures';

describe('live map model', () => {
  it('builds cabinet and device markers only, with live health', () => {
    const model = buildMapModel(topologyFixture, powerOutageState, [powerOutageIncident]);
    expect(model.nodes.map((node) => node.id).sort()).toEqual(['CAM-01', 'CAM-02', 'CAM-03', 'CB-01', 'CB-02', 'IOT-01']);
    const cam = model.nodes.find((node) => node.id === 'CAM-01')!;
    expect(cam.kind).toBe('camera');
    expect(cam.health).toBe('offline');
    expect(cam.cabinetId).toBe('CB-01');
    expect(cam.switchId).toBe('SW-01');
    expect(cam.siteName).toBe('Ngã Tư Sở');
  });

  it('marks the incident root and every impacted node', () => {
    const model = buildMapModel(topologyFixture, powerOutageState, [powerOutageIncident]);
    const role = (id: string) => model.nodes.find((node) => node.id === id)!.incident?.role ?? null;
    expect(role('CB-01')).toBe('root');
    expect(role('CAM-01')).toBe('impacted');
    expect(role('IOT-01')).toBe('impacted');
    expect(role('CAM-03')).toBeNull();
  });

  it('computes a blast zone enclosing all impacted nodes', () => {
    const model = buildMapModel(topologyFixture, powerOutageState, [powerOutageIncident]);
    expect(model.zones).toHaveLength(1);
    const zone = model.zones[0];
    expect(zone.rootIds).toEqual(['CB-01']);
    expect(zone.tone).toBe('danger');
    for (const id of ['CB-01', 'CAM-01', 'CAM-02', 'IOT-01']) {
      const node = model.nodes.find((item) => item.id === id)!;
      expect(haversineMeters(zone.center, node.geo)).toBeLessThanOrEqual(zone.radiusMeters);
    }
  });

  it('uses a warning zone when the root is only degraded', () => {
    const state = {
      ...powerOutageState,
      nodes: { ...powerOutageState.nodes, 'CB-01': { health: 'degraded' as const, reasons: [], metrics: {} } },
    };
    expect(buildMapModel(topologyFixture, state, [powerOutageIncident]).zones[0].tone).toBe('warning');
  });

  it('counts device health and alerting cabinets', () => {
    const model = buildMapModel(topologyFixture, powerOutageState, [powerOutageIncident]);
    expect(model.devices).toEqual({ online: 0, degraded: 1, offline: 3, unknown: 0, total: 4 });
    expect(model.alertingCabinets).toBe(1);
    expect(model.links.map((link) => `${link.id}:${link.health}`)).toEqual([
      'FIBER-NTS-01:online',
      'SW-01:offline',
      'SW-02:online',
    ]);
  });

  it('falls back to unknown health when telemetry is unavailable', () => {
    const model = buildMapModel(topologyFixture, { observed_at: '', available: false, nodes: {} }, []);
    expect(new Set(model.nodes.map((node) => node.health))).toEqual(new Set(['unknown']));
    expect(model.zones).toEqual([]);
  });

  it('draws cabinet-to-device edges in the worst health of both ends', () => {
    const model = buildMapModel(topologyFixture, powerOutageState, [powerOutageIncident]);
    const edge = model.edges.find((item) => item.id === 'CB-02->CAM-03')!;
    expect(edge.health).toBe('degraded');
    expect(model.edges.find((item) => item.id === 'CB-01->CAM-01')!.impacted).toBe(true);
  });

  it('formats camera and cabinet metrics with tones', () => {
    const model = buildMapModel(topologyFixture, powerOutageState, [powerOutageIncident]);
    const camRows = metricRows(model.nodes.find((node) => node.id === 'CAM-03')!);
    const bitrate = camRows.find((row) => row.label === 'Bitrate')!;
    expect(bitrate.value).toContain('1.536 kbps');
    expect(bitrate.value).toContain('50%');
    expect(bitrate.tone).toBe('warning');
    const cabRows = metricRows(model.nodes.find((node) => node.id === 'CB-01')!);
    expect(cabRows.find((row) => row.label === 'Nguồn lưới')).toMatchObject({ value: 'Mất nguồn', tone: 'danger' });
  });

  it('summarises each site for the overview zoom level', () => {
    const model = buildMapModel(topologyFixture, powerOutageState, [powerOutageIncident]);
    const bySite = Object.fromEntries(model.sites.map((site) => [site.id, site]));
    expect(bySite['nga-tu-so']).toMatchObject({
      name: 'Ngã Tư Sở',
      health: 'offline',
      devicesOnline: 0,
      devicesTotal: 3,
      incidentId: 'inc-1',
    });
    expect(bySite['nga-tu-vong']).toMatchObject({ health: 'degraded', devicesTotal: 1, incidentId: null });
  });

  it('ignores recovering incidents: no zone, no roles, site not flagged', () => {
    const recovering = { ...powerOutageIncident, status: 'RECOVERY_PENDING' as const };
    const healthy = {
      ...powerOutageState,
      nodes: Object.fromEntries(
        Object.entries(powerOutageState.nodes).map(([id, node]) => [id, { ...node, health: 'online' as const, reasons: [] }]),
      ),
    };
    const model = buildMapModel(topologyFixture, healthy, [recovering]);
    expect(model.zones).toEqual([]);
    expect(model.nodes.every((node) => node.incident === null)).toBe(true);
    expect(model.edges.every((edge) => !edge.impacted)).toBe(true);
    expect(model.sites.find((site) => site.id === 'nga-tu-so')!.incidentId).toBeNull();
  });

  it('carries health scores and lists forecasts soonest first', () => {
    const model = buildMapModel(topologyFixture, forecastState, []);
    const cabinet = model.nodes.find((node) => node.id === 'CB-02')!;
    expect(cabinet.score).toBe(66);
    expect(cabinet.grade).toBe('fair');
    expect(cabinet.components).toHaveLength(4);
    expect(model.forecasts.map((item) => `${item.nodeId}:${item.forecast.kind}`)).toEqual([
      'CB-02:overheat',
      'CAM-03:lens_degradation',
    ]);
    expect(model.forecasts[0].siteName).toBe('Ngã Tư Vọng');
  });

  it('defaults scores when the backend predates health scoring', () => {
    const cam = buildMapModel(topologyFixture, powerOutageState, []).nodes.find((node) => node.id === 'CAM-01')!;
    expect(cam.score).toBeNull();
    expect(cam.grade).toBe('unknown');
    expect(cam.forecasts).toEqual([]);
  });

  it('formats forecast ETAs like the backend', () => {
    expect(formatEta(45)).toBe('45 giây');
    expect(formatEta(170)).toBe('3 phút');
    expect(formatEta(5400)).toBe('1.5 giờ');
    expect(formatEta(3 * 86400)).toBe('3 ngày');
  });

  it('has sane geometry helpers', () => {
    expect(haversineMeters({ lat: 21, lon: 105.8 }, { lat: 21.001, lon: 105.8 })).toBeCloseTo(111.2, 0);
    expect(zoneForPoints([])).toBeNull();
    expect(zoneForPoints([{ lat: 21, lon: 105 }])!.radiusMeters).toBe(60);
    expect(worstHealth(['online', 'degraded', 'unknown'])).toBe('degraded');
  });
});
