import type {
  ItsCorridor,
  ItsForecast,
  ItsHealth,
  ItsNodeState,
  ItsTopologyNode,
} from '../livemap/types';

export type HealthCounts = Record<ItsHealth, number>;
type StateMap = Record<string, ItsNodeState>;

export interface TypeRow {
  key: string;
  label: string;
  online: number;
  total: number;
  counts: HealthCounts;
}

export interface AreaRow {
  key: string;
  label: string;
  problem: number;
  total: number;
  avgScore: number | null;
}

export interface ForecastRow {
  nodeId: string;
  label: string;
  forecast: ItsForecast;
}

export interface AttentionRow {
  nodeId: string;
  label: string;
  health: ItsHealth;
  reason: string | null;
  score: number | null;
}

const PROBLEM: ReadonlySet<ItsHealth> = new Set(['degraded', 'critical', 'offline']);
const SEVERITY_RANK: Record<ItsHealth, number> = { offline: 0, critical: 1, degraded: 2, unknown: 3, online: 3 };
const ATTENTION_SCORE = 70;
const TYPE_LABEL: Record<string, string> = {
  cabinet: 'Tủ kỹ thuật',
  camera: 'Camera',
  sensor: 'Cảm biến',
  controller: 'Bộ điều khiển',
  unknown: 'Chưa phân loại',
};

const emptyCounts = (): HealthCounts => ({ online: 0, degraded: 0, critical: 0, offline: 0, unknown: 0 });
const healthOf = (node: ItsTopologyNode, state: StateMap): ItsHealth => state[node.id]?.health ?? 'unknown';
const scoreOf = (node: ItsTopologyNode, state: StateMap): number | null => {
  const score = state[node.id]?.score;
  return typeof score === 'number' ? score : null;
};

export const nodeLabel = (node: ItsTopologyNode): string => node.display_name ?? node.id;

export function fieldAssets(nodes: ItsTopologyNode[]): ItsTopologyNode[] {
  return nodes.filter((node) => node.kind === 'device' || node.kind === 'cabinet');
}

export function filterByCorridor(assets: ItsTopologyNode[], corridor: ItsCorridor | undefined): ItsTopologyNode[] {
  if (!corridor) return assets;
  const sites = new Set(corridor.sites);
  return assets.filter((node) => sites.has(node.site));
}

export function healthCounts(assets: ItsTopologyNode[], state: StateMap): HealthCounts {
  const counts = emptyCounts();
  for (const node of assets) counts[healthOf(node, state)] += 1;
  return counts;
}

export function averageScore(assets: ItsTopologyNode[], state: StateMap): number | null {
  const scores = assets.map((node) => scoreOf(node, state)).filter((s): s is number => s !== null);
  if (scores.length === 0) return null;
  return Math.round(scores.reduce((sum, s) => sum + s, 0) / scores.length);
}

function typeKey(node: ItsTopologyNode): string {
  return node.kind === 'cabinet' ? 'cabinet' : node.device_type ?? 'unknown';
}

function typeLabel(node: ItsTopologyNode, key: string): string {
  if (key === 'cabinet') return TYPE_LABEL.cabinet;
  return node.type?.label_vi ?? TYPE_LABEL[key] ?? key;
}

export function groupByType(assets: ItsTopologyNode[], state: StateMap): TypeRow[] {
  const rows = new Map<string, TypeRow>();
  for (const node of assets) {
    const key = typeKey(node);
    const row = rows.get(key) ?? { key, label: typeLabel(node, key), online: 0, total: 0, counts: emptyCounts() };
    const health = healthOf(node, state);
    row.counts[health] += 1;
    row.total += 1;
    if (health === 'online') row.online += 1;
    rows.set(key, row);
  }
  return [...rows.values()].sort((a, b) => b.total - a.total);
}

function areaRow(key: string, label: string, members: ItsTopologyNode[], state: StateMap): AreaRow {
  return {
    key,
    label,
    problem: members.filter((node) => PROBLEM.has(healthOf(node, state))).length,
    total: members.length,
    avgScore: averageScore(members, state),
  };
}

export function groupByCorridor(assets: ItsTopologyNode[], state: StateMap, corridors: ItsCorridor[]): AreaRow[] {
  return corridors.map((corridor) => areaRow(corridor.id, corridor.name, filterByCorridor(assets, corridor), state));
}

export function groupBySite(assets: ItsTopologyNode[], state: StateMap, topology: ItsTopologyNode[]): AreaRow[] {
  const siteNames = new Map(topology.filter((n) => n.kind === 'site').map((n) => [n.id, nodeLabel(n)]));
  const bySite = new Map<string, ItsTopologyNode[]>();
  for (const node of assets) bySite.set(node.site, [...(bySite.get(node.site) ?? []), node]);
  return [...bySite.entries()].map(([site, members]) => areaRow(site, siteNames.get(site) ?? site, members, state));
}

export function topForecasts(assets: ItsTopologyNode[], state: StateMap, limit: number): ForecastRow[] {
  return assets
    .flatMap((node) => (state[node.id]?.forecasts ?? []).map((forecast) => ({ nodeId: node.id, label: nodeLabel(node), forecast })))
    .sort((a, b) => a.forecast.eta_seconds - b.forecast.eta_seconds)
    .slice(0, limit);
}

export function attentionList(assets: ItsTopologyNode[], state: StateMap, limit: number): AttentionRow[] {
  return assets
    .map((node) => ({
      nodeId: node.id,
      label: nodeLabel(node),
      health: healthOf(node, state),
      reason: state[node.id]?.reasons[0] ?? null,
      score: scoreOf(node, state),
    }))
    .filter((row) => PROBLEM.has(row.health) || (row.score !== null && row.score < ATTENTION_SCORE))
    .sort((a, b) => SEVERITY_RANK[a.health] - SEVERITY_RANK[b.health] || (a.score ?? 101) - (b.score ?? 101))
    .slice(0, limit);
}
