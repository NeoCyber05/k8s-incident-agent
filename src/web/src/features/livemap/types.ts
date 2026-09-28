export type ItsNodeKind = 'site' | 'uplink' | 'cabinet' | 'switch' | 'device';
export type ItsDeviceType = 'camera' | 'sensor' | 'controller';
export type ItsHealth = 'online' | 'degraded' | 'critical' | 'offline' | 'unknown';

export interface GeoPoint {
  lat: number;
  lon: number;
}

export interface ItsTopologyNode {
  id: string;
  kind: ItsNodeKind;
  site: string;
  parents: string[];
  display_name: string | null;
  device_type: ItsDeviceType | null;
  geo: GeoPoint | null;
  attributes: Record<string, string>;
}

export interface ItsTopologyResponse {
  nodes: ItsTopologyNode[];
}

export type ItsGrade = 'good' | 'fair' | 'poor' | 'unknown';
export type ItsForecastKind = 'overheat' | 'ups_exhaustion' | 'lens_degradation';

export interface ItsScoreComponent {
  key: string;
  label: string;
  score: number;
  weight: number;
  detail: string;
}

/** Linear-trend extrapolation of one metric to its alert threshold. */
export interface ItsForecast {
  kind: ItsForecastKind;
  metric: string;
  current: number;
  threshold: number;
  slope_per_second: number;
  eta_seconds: number;
  message: string;
}

export interface ItsNodeState {
  health: ItsHealth;
  reasons: string[];
  metrics: Record<string, number>;
  /** 0-100 health score; null when there is no telemetry. */
  score?: number | null;
  grade?: ItsGrade;
  components?: ItsScoreComponent[];
  forecasts?: ItsForecast[];
}

export interface ItsFieldStateResponse {
  observed_at: string;
  available: boolean;
  nodes: Record<string, ItsNodeState>;
}

export interface ItsBlastRadius {
  root_id: string;
  root_kind: ItsNodeKind;
  devices: string[];
  switches: string[];
  cabinets: string[];
  sites: string[];
  geo_bbox: [number, number, number, number] | null;
}

export interface ItsCausalLink {
  from_node: string;
  to_node: string;
  mechanism: string;
}

export interface ItsRootAnalysis {
  run_id: string;
  state: string;
  summary: string | null;
  top_cause: string | null;
  confidence: number | null;
  causal_chain: ItsCausalLink[];
}

export interface ItsRootAlert {
  alert_id: string;
  alert_name: string | null;
  node_id: string | null;
  analysis: ItsRootAnalysis | null;
}

export interface ItsIncident {
  incident_id: string;
  title: string;
  status: 'OPEN' | 'RECOVERY_PENDING' | 'CLOSED';
  opened_at: string | null;
  /** Set while RECOVERY_PENDING: every alert has resolved; closes automatically at this time. */
  close_after?: string | null;
  sites: string[];
  root_nodes: string[];
  roots: string[];
  symptom_count: number;
  root_alerts: ItsRootAlert[];
  blast_radius: ItsBlastRadius | null;
  updated_at: string | null;
}

export interface ItsIncidentListResponse {
  incidents: ItsIncident[];
}
