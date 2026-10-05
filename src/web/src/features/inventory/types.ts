import type { GeoPoint, ItsMetricSpec } from '../livemap/types';

export type InventoryKind = 'device-types' | 'sites' | 'uplinks' | 'cabinets' | 'switches' | 'devices';

export interface DeviceTypeRecord {
  code: string;
  builtin: boolean;
  label_vi: string;
  icon: string;
  poe_watts: number;
  allowed_actions: string[];
  metrics: ItsMetricSpec[];
}

export interface SiteRecord {
  id: string;
  display_name?: string;
  route?: string;
  /** "real": collected by the field gateway from physical devices. */
  telemetry_source?: 'simulator' | 'real';
  geo?: GeoPoint;
}

export interface UplinkRecord {
  id: string;
  site_id: string;
  kind?: string;
  provider?: string;
}

export interface CabinetRecord {
  id: string;
  site_id: string;
  power_feed?: string;
  ups_capacity_min?: number;
  mqtt_node?: string;
  geo?: GeoPoint;
}

export interface SwitchRecord {
  id: string;
  site_id: string;
  cabinet_id: string;
  uplink_id: string | null;
  probe_host?: string;
  probe_port?: number;
}

export interface DeviceRecord {
  id: string;
  site_id: string | null;
  switch_id: string | null;
  port: string | null;
  type: string;
  model?: string;
  heading?: string;
  geo?: GeoPoint;
  installed_at?: string;
  display_name?: string;
  attributes: Record<string, unknown>;
}

export interface WriteResult {
  revision: number;
  item?: unknown;
  deleted?: string;
}

export type ImportChanges = Record<InventoryKind, { created: string[]; updated: string[]; deleted: string[] }>;

export interface ImportResult {
  revision: number;
  applied: boolean;
  changes: ImportChanges;
}
