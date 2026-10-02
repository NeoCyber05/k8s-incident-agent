import type { LucideIcon } from 'lucide-react';
import { Cctv, CloudSun, Cpu, Gauge, Radio, ScanLine, ServerCog, Signpost, TrafficCone } from 'lucide-react';
import type { ItsMetricSpec } from './types';

/** Icon names allowed by the backend catalog (aiops_its.its.catalog.DEVICE_ICONS). */
export const DEVICE_ICONS: Record<string, LucideIcon> = {
  cctv: Cctv,
  'scan-line': ScanLine,
  radio: Radio,
  'traffic-cone': TrafficCone,
  signpost: Signpost,
  'cloud-sun': CloudSun,
  gauge: Gauge,
  cpu: Cpu,
};
export const DEVICE_ICON_NAMES = Object.keys(DEVICE_ICONS);

// Topology served before the catalog existed carries no `type`; keep its old glyphs.
const LEGACY_ICON: Record<string, string> = { camera: 'cctv', sensor: 'radio', controller: 'cpu' };

export function iconForKind(kind: string, iconName?: string | null): LucideIcon {
  if (kind === 'cabinet') return ServerCog;
  return DEVICE_ICONS[iconName ?? LEGACY_ICON[kind] ?? 'cpu'] ?? Cpu;
}

export type MetricLevel = 'ok' | 'warning' | 'critical';

/** Same rule as MetricSpec.level in aiops_its.its.catalog (strict comparison). */
export function metricLevel(spec: ItsMetricSpec, value: number): MetricLevel {
  const worse = (limit: number) => (spec.direction === 'above' ? value > limit : value < limit);
  if (worse(spec.critical)) return 'critical';
  if (worse(spec.warning)) return 'warning';
  return 'ok';
}

/** Key of a catalog metric inside ItsNodeState.metrics (see aiops_its.its.live.device_metric_key). */
export const deviceMetricKey = (key: string) => `its_device_metric:${key}`;
