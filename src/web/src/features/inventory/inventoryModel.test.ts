import { describe, expect, it } from 'vitest';
import {
  buildDeviceBody, buildDeviceTypeBody, duplicateMetricKey, emptyMetricRow, finiteOrNull, freePorts, metricRowError, metricRowFromSpec,
} from './inventoryModel';
import type { DeviceRecord } from './types';

const device = (id: string, switchId: string, port: string): DeviceRecord => ({
  id, site_id: 's1', switch_id: switchId, port, type: 'camera', attributes: {},
});

describe('inventoryModel', () => {
  it('lists free ports and keeps the edited device port', () => {
    const devices = [device('A', 'SW-1', '1'), device('B', 'SW-1', '3'), device('C', 'SW-2', '2')];
    expect(freePorts('SW-1', devices, null, 5)).toEqual(['2', '4', '5']);
    expect(freePorts('SW-1', devices, 'B', 5)).toEqual(['2', '3', '4', '5']);
  });

  it('builds a device body with camera baseline and geo', () => {
    expect(
      buildDeviceBody({
        type: 'camera', switchId: 'SW-1', port: '4', model: ' Axis ', heading: '', installedAt: '2026-10-01',
        lat: '21.0031', lon: '105.82', baselineKbps: '4096', otherAttributes: { foo: 'bar' },
      }),
    ).toEqual({
      type: 'camera', switch_id: 'SW-1', port: '4', model: 'Axis', installed_at: '2026-10-01',
      geo: { lat: 21.0031, lon: 105.82 }, attributes: { foo: 'bar', baseline_bitrate_kbps: 4096 },
    });
  });

  describe('buildDeviceBody geo and display_name', () => {
    const base = {
      type: 'vms', switchId: 'SW-1', port: '4', model: '', heading: '', installedAt: '',
      lat: '', lon: '', baselineKbps: '', otherAttributes: {},
    };

    it.each([
      ['comma decimal', '21,0278', '105.82'],
      ['dash only', '-', '105.82'],
      ['bad longitude', '21.0278', 'abc'],
      ['latitude out of range', '91', '105.82'],
      ['longitude out of range', '21.0278', '181'],
      ['empty latitude', '', '105.82'],
    ])('omits geo for %s', (_name, lat, lon) => {
      const body = buildDeviceBody({ ...base, lat, lon });
      expect(body).not.toHaveProperty('geo');
      expect(JSON.stringify(body)).not.toContain('null');
    });

    it('keeps geo on the range boundaries', () => {
      expect(buildDeviceBody({ ...base, lat: '-90', lon: '180' }).geo).toEqual({ lat: -90, lon: 180 });
    });

    it('includes display_name only when provided', () => {
      expect(buildDeviceBody({ ...base, displayName: ' Biển A ' }).display_name).toBe('Biển A');
      expect(buildDeviceBody({ ...base, displayName: '' })).not.toHaveProperty('display_name');
      expect(buildDeviceBody(base)).not.toHaveProperty('display_name');
    });
  });

  it('parses finite numbers or null', () => {
    expect(finiteOrNull('21.5')).toBe(21.5);
    expect(finiteOrNull('21,5')).toBeNull();
    expect(finiteOrNull('-')).toBeNull();
    expect(finiteOrNull(' ')).toBeNull();
  });

  it('builds a device-type body; sim ranges only when complete', () => {
    const row = { ...emptyMetricRow(), key: 'pixel_fault_pct', label_vi: 'Điểm ảnh lỗi', unit: '%', direction: 'above' as const,
      warning: '5', critical: '15', simNormalMin: '0', simNormalMax: '2', simFaultMin: '', simFaultMax: '' };
    expect(
      buildDeviceTypeBody({ label_vi: 'VMS', icon: 'signpost', poe_watts: '25', allowed_actions: ['reboot_device'], metrics: [row] }),
    ).toEqual({
      label_vi: 'VMS', icon: 'signpost', poe_watts: 25, allowed_actions: ['reboot_device'],
      metrics: [{ key: 'pixel_fault_pct', label_vi: 'Điểm ảnh lỗi', unit: '%', direction: 'above', warning: 5, critical: 15, sim: { normal: [0, 2] } }],
    });
  });

  it('validates metric rows like the backend', () => {
    const base = { ...emptyMetricRow(), key: 'x', label_vi: 'X', warning: '20', critical: '15' };
    expect(metricRowError({ ...base, direction: 'above' })).toMatch(/cảnh báo/);
    expect(metricRowError({ ...base, direction: 'below' })).toBeNull();
    expect(metricRowError({ ...base, key: 'Bad Key' })).toMatch(/Mã metric/);
  });

  it('keeps environmental meaning when editing and saving a sensor type', () => {
    const spec = { key: 'water_level_m', label_vi: 'Mực nước', unit: 'm', direction: 'above' as const, warning: 0.3, critical: 0.6, meaning: 'environment' as const };
    const row = metricRowFromSpec(spec);
    const body = buildDeviceTypeBody({ label_vi: 'Mực nước', icon: 'gauge', poe_watts: '0', allowed_actions: [], metrics: [row] });
    expect(body.metrics).toEqual([spec]);
  });

  it('rejects non-finite thresholds and invalid simulation ranges', () => {
    const base = { ...emptyMetricRow(), key: 'x', label_vi: 'X', warning: '5', critical: '15' };
    expect(metricRowError({ ...base, warning: 'Infinity' })).toMatch(/ngưỡng/);
    expect(metricRowError({ ...base, critical: '-Infinity', direction: 'below' })).toMatch(/ngưỡng/);
    expect(metricRowError({ ...base, simNormalMin: 'abc' })).toMatch(/mô phỏng/);
    expect(metricRowError({ ...base, simFaultMax: 'Infinity' })).toMatch(/mô phỏng/);
    expect(metricRowError({ ...base, simNormalMin: '5', simNormalMax: '1' })).toMatch(/mô phỏng/);
    expect(metricRowError({ ...base, simFaultMin: '9', simFaultMax: '3' })).toMatch(/mô phỏng/);
    expect(metricRowError({ ...base, simNormalMin: '1', simNormalMax: '5', simFaultMin: '5', simFaultMax: '5' })).toBeNull();
    expect(metricRowError({ ...base, simNormalMin: '1' })).toBeNull();
  });

  it('finds the first duplicated metric key', () => {
    const row = (key: string) => ({ ...emptyMetricRow(), key });
    expect(duplicateMetricKey([row('a'), row('b'), row('a'), row('b')])).toBe('a');
    expect(duplicateMetricKey([row('a'), row('b')])).toBeNull();
    expect(duplicateMetricKey([])).toBeNull();
  });

  it('omits a non-finite camera baseline', () => {
    const base = {
      type: 'camera', switchId: 'SW-1', port: '4', model: '', heading: '', installedAt: '',
      lat: '', lon: '', otherAttributes: {},
    };
    expect(buildDeviceBody({ ...base, baselineKbps: 'Infinity' }).attributes).toEqual({});
    expect(buildDeviceBody({ ...base, baselineKbps: 'abc' }).attributes).toEqual({});
    expect(buildDeviceBody({ ...base, baselineKbps: '2048' }).attributes).toEqual({ baseline_bitrate_kbps: 2048 });
  });
});
