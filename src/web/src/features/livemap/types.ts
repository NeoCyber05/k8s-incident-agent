export type ItsNodeKind = 'site' | 'uplink' | 'cabinet' | 'switch' | 'device';
export type ItsDeviceType = string;

export interface ItsMetricSpec {
  key: string;
  label_vi: string;
  unit: string;
  direction: 'above' | 'below';
  warning: number;
  critical: number;
  meaning?: 'device_health' | 'environment';
  sim?: { normal?: [number, number]; fault?: [number, number] };
}

export interface ItsDeviceTypeInfo {
  code: string;
  builtin: boolean;
  label_vi: string;
  icon: string;
  poe_watts: number;
  allowed_actions: string[];
  metrics: ItsMetricSpec[];
}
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
  /** Device-type catalog entry; present on device nodes only. */
  type?: ItsDeviceTypeInfo;
}

export interface ItsTopologyResponse {
  nodes: ItsTopologyNode[];
}

/** One asset from the MongoDB 2dsphere projection, nearest first. */
export interface ItsNearbyAsset {
  id: string;
  kind: ItsNodeKind;
  site_id: string;
  display_name: string | null;
  device_type: string | null;
  lat: number;
  lon: number;
  distance_m: number;
}

export interface ItsNearbyResponse {
  node_id: string;
  radius_m: number;
  assets: ItsNearbyAsset[];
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
  predictive?: boolean;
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
  predictive?: boolean;
}

export interface ItsIncidentListResponse {
  incidents: ItsIncident[];
}

export interface ItsCorridor {
  id: string;
  name: string;
  sites: string[];
}

export interface ItsCorridorResponse {
  corridors: ItsCorridor[];
}

export interface ItsHeatPoint {
  node_id: string;
  lat: number;
  lon: number;
  count: number;
  weight: number;
}

export interface ItsHeatmapResponse {
  window_hours: number;
  points: ItsHeatPoint[];
}

export interface ItsRecommendedAction {
  tool: 'its_reset_poe_port' | 'its_create_field_work_order' | string;
  device_id?: string;
  switch_id?: string | null;
  switch_port?: string | null;
  node_id?: string;
  category?: string;
  priority?: string;
}

/** The agent's topology verdict (locate_its_upstream_failure) for one node. */
export interface ItsNodeAssessment {
  node_id: string;
  available: boolean;
  summary: string;
  suspected_root: { node_id: string; reason: string } | null;
  root_kind: ItsNodeKind | null;
  remote_remediation_applicable: boolean;
  healthy_upstream: string[];
  recommended_action: ItsRecommendedAction | null;
  blast_radius: ItsBlastRadius | null;
}
