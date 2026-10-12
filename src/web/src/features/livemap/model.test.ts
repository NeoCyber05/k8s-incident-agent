import { describe, expect, it } from 'vitest';
import { Cctv, ServerCog, Signpost } from 'lucide-react';
import { iconForKind, metricLevel } from './catalog';
import {
  buildCorridorLines,
  buildMapModel,
  formatEta,
  haversineMeters,
  kindLabel,
  mapLayers,
  metricRows,
  worstHealth,
  zoneForPoints,
} from './model';
import { forecastState, powerOutageIncident, powerOutageState, topologyFixture } from './fixtures';
import type { ItsDeviceTypeInfo, ItsTopologyNode } from './types';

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

  it('draws a corridor through site centres coloured by its worst site', () => {
    const model = buildMapModel(topologyFixture, powerOutageState, [powerOutageIncident]);
    const lines = buildCorridorLines(
      [
        { id: 'c1', name: 'Test', sites: ['nga-tu-so', 'nga-tu-vong'] },
        { id: 'c2', name: 'Bad', sites: ['nga-tu-so', 'missing'] },
      ],
      model.sites,
    );
    expect(lines).toHaveLength(1);
    expect(lines[0].path).toHaveLength(2);
    expect(lines[0].health).toBe('offline');
  });

  it('has sane geometry helpers', () => {
    expect(haversineMeters({ lat: 21, lon: 105.8 }, { lat: 21.001, lon: 105.8 })).toBeCloseTo(111.2, 0);
    expect(zoneForPoints([])).toBeNull();
    expect(zoneForPoints([{ lat: 21, lon: 105 }])!.radiusMeters).toBe(60);
    expect(worstHealth(['online', 'degraded', 'unknown'])).toBe('degraded');
  });
});

const VMS: ItsDeviceTypeInfo = {
  code: 'vms',
  builtin: false,
  label_vi: 'Biển báo điện tử VMS',
  icon: 'signpost',
  poe_watts: 25,
  allowed_actions: ['reboot_device'],
  metrics: [
    { key: 'pixel_fault_pct', label_vi: 'Điểm ảnh lỗi', unit: '%', direction: 'above', warning: 5, critical: 15 },
    { key: 'brightness_pct', label_vi: 'Độ sáng', unit: '%', direction: 'below', warning: 40, critical: 20 },
  ],
};

const vmsTopology: ItsTopologyNode[] = [
  { id: 's1', kind: 'site', site: 's1', parents: [], display_name: 'Site 1', device_type: null, geo: { lat: 21, lon: 105.8 }, attributes: {} },
  { id: 'CB-1', kind: 'cabinet', site: 's1', parents: ['s1'], display_name: null, device_type: null, geo: { lat: 21.001, lon: 105.801 }, attributes: {} },
  { id: 'SW-1', kind: 'switch', site: 's1', parents: ['CB-1'], display_name: null, device_type: null, geo: { lat: 21.001, lon: 105.801 }, attributes: {} },
  { id: 'VMS-1', kind: 'device', site: 's1', parents: ['SW-1'], display_name: null, device_type: 'vms', geo: { lat: 21.002, lon: 105.802 }, attributes: {}, type: VMS },
];

describe('catalog-driven map', () => {
  it('judges metric levels in both directions', () => {
    expect(metricLevel(VMS.metrics[0], 3)).toBe('ok');
    expect(metricLevel(VMS.metrics[0], 8)).toBe('warning');
    expect(metricLevel(VMS.metrics[0], 18)).toBe('critical');
    expect(metricLevel(VMS.metrics[1], 10)).toBe('critical');
  });

  it('maps icon names, with legacy and unknown fallbacks', () => {
    expect(iconForKind('vms', 'signpost')).toBe(Signpost);
    expect(iconForKind('cabinet')).toBe(ServerCog);
    expect(iconForKind('camera')).toBe(Cctv);
    expect(iconForKind('drone', 'rocket')).not.toBeUndefined();
  });

  it('keeps the catalog on map nodes and labels them from it', () => {
    const model = buildMapModel(vmsTopology);
    const vms = model.nodes.find((node) => node.id === 'VMS-1')!;
    expect(vms.kind).toBe('vms');
    expect(kindLabel(vms)).toBe('Biển báo điện tử VMS');
    expect(mapLayers(model).map((layer) => layer.kind)).toEqual(['cabinet', 'vms']);
  });

  it('adds one coloured row per catalog metric', () => {
    const state = {
      observed_at: 'x',
      available: true,
      nodes: {
        'VMS-1': {
          health: 'degraded' as const,
          reasons: [],
          metrics: { its_device_up: 1, 'its_device_metric:pixel_fault_pct': 18, 'its_device_metric:brightness_pct': 35 },
        },
      },
    };
    const vms = buildMapModel(vmsTopology, state).nodes.find((node) => node.id === 'VMS-1')!;
    const rows = metricRows(vms);
    expect(rows.find((row) => row.label === 'Điểm ảnh lỗi')).toMatchObject({ tone: 'danger' });
    expect(rows.find((row) => row.label === 'Độ sáng')).toMatchObject({ tone: 'warning' });
  });
});

it('retains all 7000 devices without telemetry and their site totals', () => {
  const seed = topologyFixture.find(n => n.kind === 'device')!;
  const city = Array.from({ length: 7000 }, (_, i) => ({ ...seed, id: `CITY-${i}` }));
  const model = buildMapModel([...topologyFixture.filter(n => n.kind !== 'device'), ...city]);
  expect(model.devices.total).toBe(7000);
  expect(model.devices.unknown).toBe(7000);
  expect(model.sites.reduce((sum, site) => sum + site.devicesTotal, 0)).toBe(7000);
  expect(model.nodes.some(n => n.id === 'CITY-6999')).toBe(true);
});

it('omits PoE readings for catalog devices without PoE capability', () => {
  const device = buildMapModel(topologyFixture).nodes.find(n => n.kind === 'camera')!;
  const typeInfo: ItsDeviceTypeInfo = { code: 'wind_sensor', builtin: true, label_vi: 'Gió', icon: 'wind', poe_watts: 0, allowed_actions: [], metrics: [] };
  const sensor = { ...device, kind: 'wind_sensor', typeInfo, metrics: { its_switch_port_poe_watts: 0 } };
  expect(metricRows(sensor).some(row => row.label === 'PoE')).toBe(false);
  expect(metricRows({ ...sensor, typeInfo: { ...typeInfo, poe_watts: 6 } }).some(row => row.label === 'PoE')).toBe(true);
});
