import type { ItsFieldStateResponse, ItsIncidentListResponse, ItsTopologyResponse } from './types';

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

export const itsQueryKeys = {
  topology: ['its', 'topology'] as const,
  state: ['its', 'state'] as const,
  incidents: ['its', 'incidents', 'active'] as const,
};
