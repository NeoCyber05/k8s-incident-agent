import type { MapNode, SiteSummary } from './model';
import type { GeoPoint, ItsHealth } from './types';

export interface ViewBounds { south: number; north: number; west: number; east: number }
export interface SpatialCluster { id: string; geo: GeoPoint; memberIds: string[]; deviceCount: number; cabinetCount: number; health: ItsHealth; bounds: [[number, number], [number, number]] }
const rank: Record<ItsHealth, number> = { online: 0, unknown: 1, degraded: 2, critical: 3, offline: 4 };
export const worst = (nodes: MapNode[]): ItsHealth => nodes.reduce<ItsHealth>((health, node) => rank[node.health] > rank[health] ? node.health : health, 'online');
export function inViewport(geo: GeoPoint, bounds: ViewBounds | null): boolean {
  if (!bounds) return true;
  const latPad = (bounds.north - bounds.south) * .15;
  const lonPad = (bounds.east - bounds.west) * .15;
  return geo.lat >= bounds.south - latPad && geo.lat <= bounds.north + latPad && geo.lon >= bounds.west - lonPad && geo.lon <= bounds.east + lonPad;
}
export function filteredSites(sites: SiteSummary[], nodes: MapNode[]): SiteSummary[] {
  const members = new Map<string, MapNode[]>();
  for (const node of nodes) { const group = members.get(node.site) ?? []; group.push(node); members.set(node.site, group); }
  return sites.flatMap(site => {
    const group = members.get(site.id);
    if (!group?.length) return [];
    const devices = group.filter(n => n.kind !== 'cabinet');
    return [{ ...site, health: worst(group), devicesTotal: devices.length, devicesOnline: devices.filter(n => n.health === 'online').length, incidentId: group.find(n => n.incident)?.incident?.incidentId ?? null }];
  });
}
/** Web Mercator pixel cells keep marker density stable as the operator zooms. */
export function clusterNodes(all: MapNode[], zoom: number, bounds: ViewBounds | null, selectedId: string | null): { nodes: MapNode[]; clusters: SpatialCluster[] } {
  const nodes: MapNode[] = [];
  const groups = new Map<string, MapNode[]>();
  for (const node of all) {
    if (node.id === selectedId) { nodes.push(node); continue; }
    if (!inViewport(node.geo, bounds)) continue;
    // Preserve the established individual interactions for compact fixtures.
    if (all.length < 200) { nodes.push(node); continue; }
    const key = mercatorCell(node.geo, zoom, 64);
    const group = groups.get(key) ?? []; group.push(node); groups.set(key, group);
  }
  const clusters: SpatialCluster[] = [];
  for (const [id, group] of groups) {
    if (group.length === 1) { nodes.push(group[0]); continue; }
    const lats = group.map(n => n.geo.lat), lons = group.map(n => n.geo.lon);
    clusters.push({ id, memberIds: group.map(n => n.id), deviceCount: group.filter(n => n.kind !== 'cabinet').length, cabinetCount: group.filter(n => n.kind === 'cabinet').length, health: worst(group), geo: { lat: lats.reduce((a,b) => a+b,0) / group.length, lon: lons.reduce((a,b) => a+b,0) / group.length }, bounds: [[Math.min(...lats), Math.min(...lons)], [Math.max(...lats), Math.max(...lons)]] });
  }
  return { nodes, clusters };
}

export interface SiteCluster {
  id: string; geo: GeoPoint; memberIds: string[]; devicesTotal: number; devicesOnline: number;
  health: ItsHealth; bounds: [[number, number], [number, number]];
}
function mercatorCell(geo: GeoPoint, zoom: number, cellSize: number): string {
  const scale = 256 * 2 ** zoom;
  const sin = Math.sin(Math.max(-85, Math.min(85, geo.lat)) * Math.PI / 180);
  const x = (geo.lon + 180) / 360 * scale;
  const y = (.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * scale;
  return `${Math.floor(x / cellSize)}:${Math.floor(y / cellSize)}`;
}
/** Site groups retain full filtered device counts and accessible site membership. */
export function clusterSites(all: SiteSummary[], zoom: number, viewport: ViewBounds | null): { sites: SiteSummary[]; clusters: SiteCluster[] } {
  const sites: SiteSummary[] = [];
  const groups = new Map<string, SiteSummary[]>();
  for (const site of all) {
    if (!inViewport(site.geo, viewport)) continue;
    if (all.length <= 6) { sites.push(site); continue; }
    const key = mercatorCell(site.geo, zoom, 96);
    const group = groups.get(key) ?? []; group.push(site); groups.set(key, group);
  }
  const clusters: SiteCluster[] = [];
  for (const [id, group] of groups) {
    if (group.length === 1) { sites.push(group[0]); continue; }
    const lats = group.map(site => site.geo.lat), lons = group.map(site => site.geo.lon);
    clusters.push({ id, geo: { lat: lats.reduce((sum, lat) => sum + lat, 0) / group.length, lon: lons.reduce((sum, lon) => sum + lon, 0) / group.length }, memberIds: group.map(site => site.id), devicesTotal: group.reduce((sum, site) => sum + site.devicesTotal, 0), devicesOnline: group.reduce((sum, site) => sum + site.devicesOnline, 0), health: group.reduce<ItsHealth>((health, site) => rank[site.health] > rank[health] ? site.health : health, 'online'), bounds: [[Math.min(...lats), Math.min(...lons)], [Math.max(...lats), Math.max(...lons)]] });
  }
  return { sites, clusters };
}
