import type {
  ItsCorridorResponse,
  ItsFieldStateResponse,
  ItsHeatmapResponse,
  ItsIncidentListResponse,
  ItsNearbyResponse,
  ItsNodeAssessment,
  ItsTopologyResponse,
} from './types';

const API_BASE = '/api/v1/its';

export class ItsModuleDisabledError extends Error {
  constructor() {
    super('ITS module is disabled');
    this.name = 'ItsModuleDisabledError';
  }
}

async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`);
  if (res.status === 404) throw new ItsModuleDisabledError();
  if (!res.ok) throw new Error(`Failed to fetch ${path}: ${res.statusText}`);
  return res.json();
}

export const fetchItsTopology = () => getJson<ItsTopologyResponse>('/topology');
export const fetchItsFieldState = () => getJson<ItsFieldStateResponse>('/state');
export const fetchItsActiveIncidents = () => getJson<ItsIncidentListResponse>('/incidents?status=ACTIVE&limit=50');
export const fetchItsOpenIncidents = () => getJson<ItsIncidentListResponse>('/incidents?status=OPEN&limit=100');
export const fetchItsNodeAssessment = (nodeId: string) =>
  getJson<ItsNodeAssessment>(`/nodes/${encodeURIComponent(nodeId)}/assessment`);
export const fetchItsCorridors = () => getJson<ItsCorridorResponse>('/corridors');
export const fetchItsHeatmap = (hours = 168) => getJson<ItsHeatmapResponse>(`/heatmap?hours=${hours}`);

export const NEARBY_RADIUS_M = 300;
export const fetchItsNearbyDevices = (nodeId: string) =>
  getJson<ItsNearbyResponse>(
    `/geo/nodes/${encodeURIComponent(nodeId)}/nearby?radius_m=${NEARBY_RADIUS_M}&kind=device&limit=5`,
  );

export const itsQueryKeys = {
  topology: ['its', 'topology'] as const,
  state: ['its', 'state'] as const,
  incidents: ['its', 'incidents', 'active'] as const,
  assessment: (nodeId: string) => ['its', 'assessment', nodeId] as const,
  corridors: ['its', 'corridors'] as const,
  heatmap: (hours: number) => ['its', 'heatmap', hours] as const,
  nearby: (nodeId: string) => ['its', 'nearby', nodeId] as const,
};
