import { describe, expect, it } from 'vitest';
import { forecastState, powerOutageState, topologyFixture } from '../livemap/fixtures';
import type { ItsCorridor } from '../livemap/types';
import {
  attentionList,
  averageScore,
  fieldAssets,
  filterByCorridor,
  groupByCorridor,
  groupBySite,
  groupByType,
  healthCounts,
  topForecasts,
} from './itsOverviewModel';

const corridors: ItsCorridor[] = [
  { id: 'truong-chinh', name: 'Trường Chinh', sites: ['nga-tu-so', 'nga-tu-vong'] },
  { id: 'tay-son', name: 'Tây Sơn', sites: ['nga-tu-so'] },
];

describe('itsOverviewModel', () => {
  it('keeps only devices and cabinets as field assets', () => {
    const ids = fieldAssets(topologyFixture).map((n) => n.id).sort();
    expect(ids).toEqual(['CAM-01', 'CAM-02', 'CAM-03', 'CB-01', 'CB-02', 'IOT-01']);
  });

  it('filters assets by corridor sites and passes everything through without a corridor', () => {
    const assets = fieldAssets(topologyFixture);
    expect(filterByCorridor(assets, corridors[1]).map((n) => n.id).sort()).toEqual(['CAM-01', 'CAM-02', 'CB-01', 'IOT-01']);
    expect(filterByCorridor(assets, undefined)).toHaveLength(6);
  });

  it('counts health and treats missing state as unknown', () => {
    const assets = fieldAssets(topologyFixture);
    expect(healthCounts(assets, powerOutageState.nodes)).toEqual({ online: 1, degraded: 1, critical: 0, offline: 4, unknown: 0 });
    expect(healthCounts(assets, {})).toEqual({ online: 0, degraded: 0, critical: 0, offline: 0, unknown: 6 });
  });

  it('averages only numeric scores', () => {
    const assets = fieldAssets(topologyFixture);
    expect(averageScore(assets, forecastState.nodes)).toBe(69);
    expect(averageScore(assets, powerOutageState.nodes)).toBeNull();
  });

  it('groups by device type with cabinets as their own group, largest first', () => {
    const rows = groupByType(fieldAssets(topologyFixture), powerOutageState.nodes);
    expect(rows.map((r) => [r.key, r.label, r.online, r.total])).toEqual([
      ['camera', 'Camera', 0, 3],
      ['cabinet', 'Tủ kỹ thuật', 1, 2],
      ['sensor', 'Cảm biến', 0, 1],
    ]);
    expect(rows[0].counts).toEqual({ online: 0, degraded: 1, critical: 0, offline: 2, unknown: 0 });
  });

  it('summarises corridors and sites by problem count and average score', () => {
    const assets = fieldAssets(topologyFixture);
    const byCorridor = groupByCorridor(assets, forecastState.nodes, corridors);
    expect(byCorridor.map((r) => [r.key, r.problem, r.total, r.avgScore])).toEqual([
      ['truong-chinh', 6, 6, 69],
      ['tay-son', 4, 4, null],
    ]);

    const bySite = groupBySite(assets, powerOutageState.nodes, topologyFixture);
    expect(bySite.map((r) => [r.key, r.label, r.problem, r.total])).toEqual([
      ['nga-tu-so', 'Ngã Tư Sở', 4, 4],
      ['nga-tu-vong', 'Ngã Tư Vọng', 1, 2],
    ]);
  });

  it('lists forecasts soonest first and caps the list', () => {
    const rows = topForecasts(fieldAssets(topologyFixture), forecastState.nodes, 6);
    expect(rows.map((r) => [r.nodeId, r.forecast.kind])).toEqual([
      ['CB-02', 'overheat'],
      ['CAM-03', 'lens_degradation'],
    ]);
    expect(topForecasts(fieldAssets(topologyFixture), forecastState.nodes, 1)).toHaveLength(1);
  });

  it('ranks attention items by severity then score and skips healthy assets', () => {
    const rows = attentionList(fieldAssets(topologyFixture), forecastState.nodes, 8);
    expect(rows.map((r) => r.nodeId)).toEqual(['CB-01', 'CAM-01', 'CAM-02', 'IOT-01', 'CB-02', 'CAM-03']);
    expect(rows[0].reason).toBe('Mất nguồn lưới, UPS đã cạn');
    expect(attentionList(fieldAssets(topologyFixture), forecastState.nodes, 2)).toHaveLength(2);
  });
});
