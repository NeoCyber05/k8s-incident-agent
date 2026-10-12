import { describe, expect, it } from 'vitest';
import { buildMapModel } from './model';
import { topologyFixture } from './fixtures';
import { clusterNodes, clusterSites, filteredSites } from './clustering';

const seed = buildMapModel(topologyFixture).nodes.find(n => n.kind === 'camera')!;
const nodes = Array.from({ length: 7000 }, (_, i) => ({ ...seed, id: `CITY-${i}`, geo: { lat: 21 + (i % 100) * .00001, lon: 105 + Math.floor(i / 100) * .00001 }, health: i === 6999 ? 'offline' as const : 'online' as const }));
describe('city spatial grouping', () => {
  it('retains every member and worst severity in bounded groups', () => {
    const result = clusterNodes(nodes, 16, null, null);
    expect(result.nodes.length + result.clusters.reduce((sum, c) => sum + c.memberIds.length, 0)).toBe(7000);
    expect(result.clusters.length).toBeLessThan(100);
    expect(result.clusters.some(c => c.health === 'offline')).toBe(true);
  });
  it('culls the viewport but preserves the selected member individually', () => {
    const result = clusterNodes(nodes, 16, { south: 20, north: 20.1, west: 104, east: 104.1 }, 'CITY-6999');
    expect(result.nodes.map(n => n.id)).toEqual(['CITY-6999']);
    expect(result.clusters).toHaveLength(0);
  });
  it('uses exactly the filtered set for site counts and severity', () => {
    const model = buildMapModel(topologyFixture);
    const filtered = model.nodes.filter(n => n.kind === 'camera').slice(0, 1).map(n => ({ ...n, health: 'degraded' as const }));
    const sites = filteredSites(model.sites, filtered);
    expect(sites).toHaveLength(1);
    expect(sites[0].devicesTotal).toBe(1);
    expect(sites[0].health).toBe('degraded');
  });
});

it('reports device and cabinet counts separately in a spatial group', () => {
  const result = clusterNodes([...nodes, { ...seed, id: 'CAB-CITY', kind: 'cabinet', geo: nodes[0].geo }], 16, null, null);
  expect(result.clusters.reduce((sum, c) => sum + c.deviceCount, 0)).toBe(7000);
  expect(result.clusters.reduce((sum, c) => sum + c.cabinetCount, 0)).toBe(1);
});

describe('city site overview', () => {
  const siteSeed = buildMapModel(topologyFixture).sites[0];
  const sites = Array.from({ length: 500 }, (_, i) => ({ ...siteSeed, id: `SITE-${i}`, geo: { lat: 21 + Math.floor(i / 25) * .004, lon: 105 + (i % 25) * .004 }, devicesTotal: 14, devicesOnline: 14, health: i === 499 ? 'offline' as const : 'online' as const }));
  it('bounds dense city markers while retaining 500 sites and all 7000 devices', () => {
    const grouped = clusterSites(sites, 12, null);
    expect(grouped.sites.length + grouped.clusters.length).toBeLessThan(120);
    expect(grouped.sites.length + grouped.clusters.reduce((sum, c) => sum + c.memberIds.length, 0)).toBe(500);
    expect(grouped.sites.reduce((sum, s) => sum + s.devicesTotal, 0) + grouped.clusters.reduce((sum, c) => sum + c.devicesTotal, 0)).toBe(7000);
    expect([...grouped.sites, ...grouped.clusters].some(c => c.health === 'offline')).toBe(true);
    const dense = clusterSites(sites.map(site => ({ ...site, geo: sites[0].geo })), 12, null);
    expect(dense.clusters[0].health).toBe('offline');
  });
  it('preserves small site layouts and consumes full filtered counts', () => {
    expect(clusterSites(sites.slice(0, 6), 12, null).sites).toHaveLength(6);
    const grouped = clusterSites(sites.map(s => ({ ...s, devicesTotal: 2, devicesOnline: 1 })), 12, null);
    expect(grouped.sites.reduce((sum, s) => sum + s.devicesTotal, 0) + grouped.clusters.reduce((sum, c) => sum + c.devicesTotal, 0)).toBe(1000);
    expect(grouped.sites.reduce((sum, s) => sum + s.devicesOnline, 0) + grouped.clusters.reduce((sum, c) => sum + c.devicesOnline, 0)).toBe(500);
    expect(clusterSites(sites, 12, { south: 19, north: 19.1, west: 102, east: 102.1 }).clusters).toHaveLength(0);
  });
});
