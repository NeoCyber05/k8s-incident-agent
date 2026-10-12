import type {
  GeoPoint,
  ItsCorridor,
  ItsDeviceTypeInfo,
  ItsFieldStateResponse,
  ItsForecast,
  ItsGrade,
  ItsHealth,
  ItsIncident,
  ItsNodeKind,
  ItsNodeState,
  ItsScoreComponent,
  ItsTopologyNode,
} from './types';
import { deviceMetricKey, metricLevel } from './catalog';

export type MapNodeKind = string; // 'cabinet' or a device-type code
export type ZoneTone = 'danger' | 'warning';

export interface NodeIncidentLink {
  incidentId: string;
  title: string;
  role: 'root' | 'impacted';
}

export interface MapNode {
  id: string;
  kind: MapNodeKind;
  typeInfo: ItsDeviceTypeInfo | null;
  site: string;
  siteName: string;
  /** Site telemetry comes from physical devices via the field gateway, not the simulator. */
  realTelemetry: boolean;
  geo: GeoPoint;
  health: ItsHealth;
  reasons: string[];
  metrics: Record<string, number>;
  attributes: Record<string, string>;
  cabinetId: string | null;
  switchId: string | null;
  incident: NodeIncidentLink | null;
  score: number | null;
  grade: ItsGrade;
  components: ItsScoreComponent[];
  forecasts: ItsForecast[];
}

export interface NodeForecast {
  nodeId: string;
  kind: MapNodeKind;
  siteName: string;
  forecast: ItsForecast;
}

export interface MapEdge {
  id: string;
  from: GeoPoint;
  to: GeoPoint;
  health: ItsHealth;
  impacted: boolean;
}

export interface BlastZone {
  incidentId: string;
  title: string;
  rootIds: string[];
  deviceIds: string[];
  center: GeoPoint;
  radiusMeters: number;
  tone: ZoneTone;
  /** Kind of the failed root; cabinet/switch/uplink outages take a whole group down. */
  rootKind: ItsNodeKind | null;
}

export interface NetworkLink {
  id: string;
  site: string;
  kind: 'uplink' | 'switch';
  health: ItsHealth;
  reasons: string[];
}

export interface SiteSummary {
  id: string;
  name: string;
  geo: GeoPoint;
  health: ItsHealth;
  devicesOnline: number;
  devicesTotal: number;
  incidentId: string | null;
  bounds: [[number, number], [number, number]];
}

export interface HealthCounts {
  online: number;
  degraded: number;
  offline: number;
  unknown: number;
}

export interface MapModel {
  nodes: MapNode[];
  edges: MapEdge[];
  zones: BlastZone[];
  links: NetworkLink[];
  sites: SiteSummary[];
  devices: HealthCounts & { total: number };
  alertingCabinets: number;
  /** Every forecast on the map, soonest first. */
  forecasts: NodeForecast[];
  bounds: [[number, number], [number, number]] | null;
}

const EARTH_RADIUS_M = 6_371_000;
const SINGLE_NODE_RADIUS_M = 60;
const ZONE_PADDING_M = 35;
const MIN_ZONE_RADIUS_M = 70;

export function haversineMeters(a: GeoPoint, b: GeoPoint): number {
  const toRad = (value: number) => (value * Math.PI) / 180;
  const dLat = toRad(b.lat - a.lat);
  const dLon = toRad(b.lon - a.lon);
  const h =
    Math.sin(dLat / 2) ** 2 + Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat)) * Math.sin(dLon / 2) ** 2;
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
}

export function zoneForPoints(points: GeoPoint[]): { center: GeoPoint; radiusMeters: number } | null {
  if (points.length === 0) return null;
  const center = {
    lat: points.reduce((sum, point) => sum + point.lat, 0) / points.length,
    lon: points.reduce((sum, point) => sum + point.lon, 0) / points.length,
  };
  if (points.length === 1) return { center, radiusMeters: SINGLE_NODE_RADIUS_M };
  const farthest = Math.max(...points.map((point) => haversineMeters(center, point)));
  return { center, radiusMeters: Math.max(MIN_ZONE_RADIUS_M, farthest + ZONE_PADDING_M) };
}

const SEVERITY: Record<ItsHealth, number> = { online: 0, unknown: 1, degraded: 2, critical: 3, offline: 4 };

export function worstHealth(values: ItsHealth[]): ItsHealth {
  return values.reduce<ItsHealth>((worst, value) => (SEVERITY[value] > SEVERITY[worst] ? value : worst), 'online');
}

function stateFor(state: ItsFieldStateResponse | undefined, id: string): ItsNodeState {
  if (!state || !state.available) return { health: 'unknown', reasons: [], metrics: {} };
  return state.nodes[id] ?? { health: 'unknown', reasons: [], metrics: {} };
}

/** Only OPEN incidents still have firing alerts; RECOVERY_PENDING ones are already healed. */
export function isImpacting(incident: ItsIncident): boolean {
  return incident.status === 'OPEN';
}

export function buildMapModel(
  topology: ItsTopologyNode[],
  state?: ItsFieldStateResponse,
  allIncidents: ItsIncident[] = [],
): MapModel {
  // Recovering incidents keep their last blast radius for history, but must not
  // paint zones or incident roles on equipment that is working again.
  const incidents = allIncidents.filter(isImpacting);
  const byId = new Map(topology.map((node) => [node.id, node]));
  const siteName = (id: string) => byId.get(id)?.display_name ?? id;
  const cabinetOf = (node: ItsTopologyNode): string | null => {
    if (node.kind === 'cabinet') return node.id;
    for (const parent of node.parents) {
      const parentNode = byId.get(parent);
      if (parentNode?.kind === 'cabinet') return parent;
      if (parentNode) {
        const upstream = cabinetOf(parentNode);
        if (upstream) return upstream;
      }
    }
    return null;
  };

  // Incident roles per node: roots win over impacted membership.
  const links = new Map<string, NodeIncidentLink>();
  for (const incident of incidents) {
    for (const id of [
      ...(incident.blast_radius?.devices ?? []),
      ...(incident.blast_radius?.cabinets ?? []),
    ]) {
      if (!links.has(id)) links.set(id, { incidentId: incident.incident_id, title: incident.title, role: 'impacted' });
    }
  }
  for (const incident of incidents) {
    for (const id of incident.root_nodes) {
      links.set(id, { incidentId: incident.incident_id, title: incident.title, role: 'root' });
    }
  }

  const nodes: MapNode[] = [];
  for (const node of topology) {
    if (!node.geo || (node.kind !== 'cabinet' && node.kind !== 'device')) continue;
    const live = stateFor(state, node.id);
    nodes.push({
      id: node.id,
      kind: node.kind === 'cabinet' ? 'cabinet' : (node.device_type ?? 'device'),
      typeInfo: node.type ?? null,
      site: node.site,
      siteName: siteName(node.site),
      realTelemetry: byId.get(node.site)?.attributes.telemetry_source === 'real',
      geo: node.geo,
      health: live.health,
      reasons: live.reasons,
      metrics: live.metrics,
      attributes: node.attributes,
      cabinetId: cabinetOf(node),
      switchId: node.kind === 'device' ? node.parents[0] ?? null : null,
      incident: links.get(node.id) ?? null,
      score: live.score ?? null,
      grade: live.grade ?? 'unknown',
      components: live.components ?? [],
      forecasts: live.forecasts ?? [],
    });
  }

  const nodeById = new Map(nodes.map((node) => [node.id, node]));
  const edges: MapEdge[] = [];
  for (const node of nodes) {
    if (node.kind === 'cabinet' || !node.cabinetId) continue;
    const cabinet = nodeById.get(node.cabinetId);
    if (!cabinet) continue;
    edges.push({
      id: `${cabinet.id}->${node.id}`,
      from: cabinet.geo,
      to: node.geo,
      health: worstHealth([node.health, cabinet.health]),
      impacted: node.incident !== null,
    });
  }

  const zones: BlastZone[] = [];
  for (const incident of incidents) {
    const radius = incident.blast_radius;
    if (!radius) continue;
    const memberIds = [...radius.cabinets, ...radius.devices];
    const points = memberIds.map((id) => byId.get(id)?.geo).filter((geo): geo is GeoPoint => Boolean(geo));
    const zone = zoneForPoints(points);
    if (!zone) continue;
    const rootHealth = worstHealth(incident.root_nodes.map((id) => stateFor(state, id).health));
    zones.push({
      incidentId: incident.incident_id,
      title: incident.title,
      rootIds: incident.root_nodes,
      deviceIds: radius.devices,
      center: zone.center,
      radiusMeters: zone.radiusMeters,
      tone: rootHealth === 'degraded' ? 'warning' : 'danger',
      rootKind: radius.root_kind ?? null,
    });
  }

  const networkLinks: NetworkLink[] = topology
    .filter((node) => node.kind === 'uplink' || node.kind === 'switch')
    .map((node) => {
      const live = stateFor(state, node.id);
      return { id: node.id, site: node.site, kind: node.kind as 'uplink' | 'switch', health: live.health, reasons: live.reasons };
    });

  const devices = nodes.filter((node) => node.kind !== 'cabinet');
  const counts: HealthCounts = { online: 0, degraded: 0, offline: 0, unknown: 0 };
  for (const device of devices) {
    if (device.health === 'critical') counts.offline += 1;
    else counts[device.health] += 1;
  }

  const bounds = boundsOf(nodes.map((node) => node.geo));

  const membersBySite = new Map<string, MapNode[]>();
  for (const node of nodes) { const members = membersBySite.get(node.site) ?? []; members.push(node); membersBySite.set(node.site, members); }
  const sites: SiteSummary[] = [];
  for (const site of topology.filter((node) => node.kind === 'site')) {
    const members = membersBySite.get(site.id) ?? [];
    if (members.length === 0) continue;
    const memberDevices = members.filter((node) => node.kind !== 'cabinet');
    const known = members.map((node) => node.health).filter((health) => health !== 'unknown');
    const incident = incidents.find((item) => item.sites.includes(site.id));
    sites.push({
      id: site.id,
      name: site.display_name ?? site.id,
      geo: site.geo ?? zoneForPoints(members.map((node) => node.geo))!.center,
      health: known.length ? worstHealth(known) : 'unknown',
      devicesOnline: memberDevices.filter((node) => node.health === 'online').length,
      devicesTotal: memberDevices.length,
      incidentId: incident?.incident_id ?? null,
      bounds: boundsOf(members.map((node) => node.geo))!,
    });
  }

  return {
    nodes,
    edges,
    zones,
    links: networkLinks,
    sites,
    devices: { ...counts, total: devices.length },
    alertingCabinets: nodes.filter((node) => node.kind === 'cabinet' && node.health !== 'online' && node.health !== 'unknown').length,
    forecasts: nodes
      .flatMap((node) => node.forecasts.map((forecast) => ({ nodeId: node.id, kind: node.kind, siteName: node.siteName, forecast })))
      .sort((a, b) => a.forecast.eta_seconds - b.forecast.eta_seconds),
    bounds,
  };
}

export interface CorridorLine {
  id: string;
  name: string;
  health: ItsHealth;
  path: GeoPoint[];
}

const HEALTH_RANK: Record<string, number> = { online: 0, unknown: 1, degraded: 2, critical: 3, offline: 4 };

/** Corridors with fewer than two resolved sites have no line to draw and are dropped. */
export function buildCorridorLines(corridors: ItsCorridor[], sites: SiteSummary[]): CorridorLine[] {
  const byId = new Map(sites.map((site) => [site.id, site]));
  return corridors.flatMap((corridor) => {
    const members = corridor.sites.map((id) => byId.get(id)).filter((site): site is SiteSummary => Boolean(site));
    if (members.length < 2) return [];
    const health = members.reduce<ItsHealth>(
      (worst, site) => ((HEALTH_RANK[site.health] ?? 0) > (HEALTH_RANK[worst] ?? 0) ? site.health : worst),
      'online',
    );
    return [{ id: corridor.id, name: corridor.name, health, path: members.map((site) => site.geo) }];
  });
}

function boundsOf(points: GeoPoint[]): [[number, number], [number, number]] | null {
  if (points.length === 0) return null;
  return [
    [Math.min(...points.map((p) => p.lat)), Math.min(...points.map((p) => p.lon))],
    [Math.max(...points.map((p) => p.lat)), Math.max(...points.map((p) => p.lon))],
  ];
}

export const HEALTH_LABEL: Record<ItsHealth, string> = {
  online: 'Hoạt động',
  degraded: 'Suy giảm',
  critical: 'Nguy hiểm',
  offline: 'Mất kết nối',
  unknown: 'Chưa rõ',
};

export const GRADE_LABEL: Record<ItsGrade, string> = {
  good: 'Tốt',
  fair: 'Trung bình',
  poor: 'Kém',
  unknown: 'Chưa rõ',
};

export const FORECAST_LABEL: Record<ItsForecast['kind'], string> = {
  overheat: 'Quá nhiệt',
  ups_exhaustion: 'UPS cạn',
  lens_degradation: 'Suy giảm ống kính',
};

/** Same buckets as the backend `format_eta` (aiops_its.its.health). */
export function formatEta(seconds: number): string {
  const round1 = (value: number) => Math.round(value * 10) / 10;
  if (seconds < 90) return `${Math.round(seconds)} giây`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} phút`;
  if (seconds < 48 * 3600) return `${round1(seconds / 3600)} giờ`;
  return `${round1(seconds / 86400)} ngày`;
}

const LEGACY_KIND_LABEL: Record<string, string> = {
  cabinet: 'Tủ kỹ thuật',
  camera: 'Camera',
  sensor: 'Cảm biến',
  controller: 'Bộ điều khiển',
};

export function kindLabel(node: Pick<MapNode, 'kind' | 'typeInfo'>): string {
  if (node.kind === 'cabinet') return LEGACY_KIND_LABEL.cabinet;
  return node.typeInfo?.label_vi ?? LEGACY_KIND_LABEL[node.kind] ?? node.kind;
}

export interface MapLayer {
  kind: MapNodeKind;
  label: string;
  icon: string | null;
}

/** Layer toggles for the kinds actually on the map: cabinets first, then device types by label. */
export function mapLayers(model: MapModel): MapLayer[] {
  const byKind = new Map<string, MapLayer>();
  for (const node of model.nodes) {
    if (!byKind.has(node.kind)) byKind.set(node.kind, { kind: node.kind, label: kindLabel(node), icon: node.typeInfo?.icon ?? null });
  }
  const cabinet = byKind.get('cabinet');
  byKind.delete('cabinet');
  const devices = [...byKind.values()].sort((a, b) => a.label.localeCompare(b.label, 'vi'));
  return cabinet ? [cabinet, ...devices] : devices;
}

export interface MetricRow {
  label: string;
  value: string;
  tone?: 'warning' | 'danger';
}

function fmt(value: number | undefined, digits = 0, unit = ''): string {
  if (value === undefined || Number.isNaN(value)) return '—';
  return `${value.toLocaleString('vi-VN', { maximumFractionDigits: digits, minimumFractionDigits: digits })}${unit}`;
}

export function metricRows(node: MapNode): MetricRow[] {
  const m = node.metrics;
  if (node.kind === 'cabinet') {
    const mains = m.its_cabinet_power_supply_ok;
    const ups = m.its_cabinet_ups_battery_ratio;
    const temp = m.its_cabinet_temperature_celsius;
    const fan = m.its_cabinet_fan_rpm;
    return [
      {
        label: 'Nguồn lưới',
        value: mains === undefined ? '—' : mains ? 'Bình thường' : 'Mất nguồn',
        tone: mains === 0 ? 'danger' : undefined,
      },
      { label: 'UPS', value: ups === undefined ? '—' : fmt(ups * 100, 0, '%'), tone: ups !== undefined && ups < 0.2 ? 'danger' : undefined },
      {
        label: 'Nhiệt độ',
        value: fmt(temp, 1, ' °C'),
        tone: temp === undefined ? undefined : temp > 65 ? 'danger' : temp > 55 ? 'warning' : undefined,
      },
      { label: 'Quạt tản nhiệt', value: fmt(fan, 0, ' rpm'), tone: fan === 0 && mains === 1 ? 'warning' : undefined },
    ];
  }
  const rows: MetricRow[] = (node.typeInfo?.poe_watts ?? 0) > 0 ? [{ label: 'PoE', value: fmt(m.its_switch_port_poe_watts, 1, ' W') }] : [];
  if (node.kind === 'camera') {
    const bitrate = m.its_camera_bitrate_kbps;
    const baseline = m.its_camera_bitrate_baseline_kbps;
    const ratio = bitrate !== undefined && baseline ? bitrate / baseline : undefined;
    rows.unshift(
      {
        label: 'Bitrate',
        value: bitrate === undefined ? '—' : `${fmt(bitrate, 0, ' kbps')}${ratio !== undefined ? ` · ${fmt(ratio * 100, 0, '%')}` : ''}`,
        tone: ratio !== undefined && ratio < 0.6 ? 'warning' : undefined,
      },
      { label: 'FPS', value: fmt(m.its_camera_fps, 1) },
      {
        label: 'Rớt khung hình',
        value: m.its_camera_frame_drop_ratio === undefined ? '—' : fmt(m.its_camera_frame_drop_ratio * 100, 1, '%'),
        tone: (m.its_camera_frame_drop_ratio ?? 0) > 0.1 ? 'warning' : undefined,
      },
    );
  }
  for (const spec of node.typeInfo?.metrics ?? []) {
    const value = m[deviceMetricKey(spec.key)];
    const level = value === undefined ? 'ok' : metricLevel(spec, value);
    rows.push({
      label: spec.label_vi,
      value: fmt(value, 1, spec.unit),
      tone: level === 'critical' ? 'danger' : level === 'warning' ? 'warning' : undefined,
    });
  }
  return rows;
}
