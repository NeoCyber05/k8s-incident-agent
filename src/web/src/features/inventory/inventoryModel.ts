import type { ItsMetricSpec } from '../livemap/types';
import type { CabinetRecord, DeviceRecord, SiteRecord, SwitchRecord, UplinkRecord } from './types';

export const MAX_SWITCH_PORTS = 24;
const METRIC_KEY_RE = /^[a-z][a-z0-9_]{0,47}$/;
export const ID_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
export const TYPE_CODE_RE = /^[a-z][a-z0-9_]{1,31}$/;

export const FIELD_ACTION_LABEL: Record<string, string> = {
  reboot_device: 'Khởi động lại',
  reset_poe_port: 'Reset cổng PoE',
};

const text = (value: string) => value.trim() || undefined;
const num = (value: string) => (value.trim() === '' ? undefined : Number(value));

export function finiteOrNull(value: string): number | null {
  if (value.trim() === '') return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

export function geoFromInputs(lat: string, lon: string): { lat: number; lon: number } | undefined {
  const parsedLat = finiteOrNull(lat);
  const parsedLon = finiteOrNull(lon);
  if (parsedLat === null || parsedLon === null) return undefined;
  if (Math.abs(parsedLat) > 90 || Math.abs(parsedLon) > 180) return undefined;
  return { lat: parsedLat, lon: parsedLon };
}

export function freePorts(switchId: string, devices: DeviceRecord[], editingId: string | null, max = MAX_SWITCH_PORTS): string[] {
  const used = new Set(
    devices.filter((item) => item.switch_id === switchId && item.id !== editingId).map((item) => item.port),
  );
  return Array.from({ length: max }, (_, index) => String(index + 1)).filter((port) => !used.has(port));
}

export interface DeviceFormValues {
  type: string;
  switchId: string;
  port: string;
  model: string;
  heading: string;
  installedAt: string;
  lat: string;
  lon: string;
  baselineKbps: string;
  otherAttributes: Record<string, unknown>;
  displayName?: string;
}

export function buildDeviceBody(values: DeviceFormValues): Record<string, unknown> {
  const attributes: Record<string, unknown> = { ...values.otherAttributes };
  delete attributes.baseline_bitrate_kbps;
  const baseline = num(values.baselineKbps);
  if (values.type === 'camera' && baseline !== undefined && Number.isFinite(baseline)) {
    attributes.baseline_bitrate_kbps = baseline;
  }
  const body: Record<string, unknown> = {
    type: values.type,
    switch_id: values.switchId,
    port: values.port,
    display_name: text(values.displayName ?? ''),
    model: text(values.model),
    heading: text(values.heading),
    installed_at: text(values.installedAt),
    geo: geoFromInputs(values.lat, values.lon),
    attributes,
  };
  return Object.fromEntries(Object.entries(body).filter(([, value]) => value !== undefined));
}

export interface MetricRow {
  key: string;
  label_vi: string;
  unit: string;
  direction: 'above' | 'below';
  warning: string;
  critical: string;
  meaning?: 'device_health' | 'environment';
  simNormalMin: string;
  simNormalMax: string;
  simFaultMin: string;
  simFaultMax: string;
}

export const emptyMetricRow = (): MetricRow => ({
  key: '', label_vi: '', unit: '', direction: 'above', warning: '', critical: '',
  simNormalMin: '', simNormalMax: '', simFaultMin: '', simFaultMax: '',
});

export function metricRowFromSpec(spec: ItsMetricSpec): MetricRow {
  const pair = (range?: [number, number]) => (range ? range.map(String) : ['', '']);
  const [simNormalMin, simNormalMax] = pair(spec.sim?.normal);
  const [simFaultMin, simFaultMax] = pair(spec.sim?.fault);
  return {
    key: spec.key, label_vi: spec.label_vi, unit: spec.unit, direction: spec.direction,
    warning: String(spec.warning), critical: String(spec.critical),
    meaning: spec.meaning ?? 'device_health',
    simNormalMin, simNormalMax, simFaultMin, simFaultMax,
  };
}

/** Mirrors aiops_its.its.catalog._metric so most mistakes are caught before the request. */
export function metricRowError(row: MetricRow): string | null {
  if (!METRIC_KEY_RE.test(row.key)) return `Mã metric "${row.key}" phải là chữ thường, số, gạch dưới`;
  const warning = num(row.warning);
  const critical = num(row.critical);
  if (warning === undefined || critical === undefined || !Number.isFinite(warning) || !Number.isFinite(critical)) {
    return `${row.key}: cần nhập ngưỡng cảnh báo và nghiêm trọng`;
  }
  if ((row.direction === 'above' && warning > critical) || (row.direction === 'below' && warning < critical)) {
    return `${row.key}: ngưỡng cảnh báo không được tệ hơn ngưỡng nghiêm trọng`;
  }
  const simRanges: [string, string][] = [
    [row.simNormalMin, row.simNormalMax],
    [row.simFaultMin, row.simFaultMax],
  ];
  for (const [min, max] of simRanges) {
    const low = num(min);
    const high = num(max);
    if ((low !== undefined && !Number.isFinite(low)) || (high !== undefined && !Number.isFinite(high))) {
      return `${row.key}: giá trị mô phỏng phải là số hợp lệ`;
    }
    if (low !== undefined && high !== undefined && low > high) {
      return `${row.key}: khoảng mô phỏng có min lớn hơn max`;
    }
  }
  return null;
}

export function duplicateMetricKey(rows: MetricRow[]): string | null {
  const seen = new Set<string>();
  for (const row of rows) {
    const key = row.key.trim();
    if (seen.has(key)) return key;
    seen.add(key);
  }
  return null;
}

function range(min: string, max: string): [number, number] | undefined {
  const low = num(min);
  const high = num(max);
  return low !== undefined && high !== undefined ? [low, high] : undefined;
}

export interface DeviceTypeFormValues {
  label_vi: string;
  icon: string;
  poe_watts: string;
  allowed_actions: string[];
  metrics: MetricRow[];
}

/** Callers must run `metricRowError` on every row first; thresholds are coerced with `Number()` without re-validation. */
export function buildDeviceTypeBody(values: DeviceTypeFormValues): Record<string, unknown> {
  return {
    label_vi: values.label_vi.trim(),
    icon: values.icon,
    poe_watts: num(values.poe_watts) ?? 0,
    allowed_actions: values.allowed_actions,
    metrics: values.metrics.map((row) => {
      const normal = range(row.simNormalMin, row.simNormalMax);
      const fault = range(row.simFaultMin, row.simFaultMax);
      const sim = { ...(normal ? { normal } : {}), ...(fault ? { fault } : {}) };
      return {
        key: row.key.trim(),
        label_vi: row.label_vi.trim() || row.key.trim(),
        unit: row.unit,
        direction: row.direction,
        warning: Number(row.warning),
        critical: Number(row.critical),
        ...(row.meaning === 'environment' ? { meaning: row.meaning } : {}),
        ...(normal || fault ? { sim } : {}),
      };
    }),
  };
}

export interface SiteTree {
  site: SiteRecord;
  uplinks: UplinkRecord[];
  cabinets: { cabinet: CabinetRecord; switches: SwitchRecord[] }[];
}

export function siteTree(
  sites: SiteRecord[], uplinks: UplinkRecord[], cabinets: CabinetRecord[], switches: SwitchRecord[],
): SiteTree[] {
  return sites.map((site) => ({
    site,
    uplinks: uplinks.filter((item) => item.site_id === site.id),
    cabinets: cabinets
      .filter((item) => item.site_id === site.id)
      .map((cabinet) => ({ cabinet, switches: switches.filter((item) => item.cabinet_id === cabinet.id) })),
  }));
}
