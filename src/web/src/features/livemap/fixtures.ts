import type { ItsFieldStateResponse, ItsIncident, ItsNodeAssessment, ItsTopologyNode } from './types';

const node = (partial: Partial<ItsTopologyNode> & Pick<ItsTopologyNode, 'id' | 'kind' | 'site'>): ItsTopologyNode => ({
  parents: [],
  display_name: null,
  device_type: null,
  geo: null,
  attributes: {},
  ...partial,
});

export const topologyFixture: ItsTopologyNode[] = [
  node({ id: 'nga-tu-so', kind: 'site', site: 'nga-tu-so', display_name: 'Ngã Tư Sở', geo: { lat: 21.003, lon: 105.82 } }),
  node({ id: 'FIBER-NTS-01', kind: 'uplink', site: 'nga-tu-so', parents: ['nga-tu-so'] }),
  node({ id: 'CB-01', kind: 'cabinet', site: 'nga-tu-so', parents: ['nga-tu-so'], geo: { lat: 21.0031, lon: 105.8199 }, attributes: { power_feed: 'EVN-HN-DD-0412' } }),
  node({ id: 'SW-01', kind: 'switch', site: 'nga-tu-so', parents: ['CB-01', 'FIBER-NTS-01'], geo: { lat: 21.0031, lon: 105.8199 } }),
  node({
    id: 'CAM-01',
    kind: 'device',
    site: 'nga-tu-so',
    parents: ['SW-01'],
    device_type: 'camera',
    geo: { lat: 21.0032, lon: 105.8198 },
    attributes: { model: 'Hikvision DS-2CD2T47G2', heading: 'Trường Chinh', switch_port: '1' },
  }),
  node({ id: 'CAM-02', kind: 'device', site: 'nga-tu-so', parents: ['SW-01'], device_type: 'camera', geo: { lat: 21.0028, lon: 105.8203 } }),
  node({ id: 'IOT-01', kind: 'device', site: 'nga-tu-so', parents: ['SW-01'], device_type: 'sensor', geo: { lat: 21.003, lon: 105.8201 } }),
  node({ id: 'nga-tu-vong', kind: 'site', site: 'nga-tu-vong', display_name: 'Ngã Tư Vọng', geo: { lat: 20.9965, lon: 105.841 } }),
  node({ id: 'CB-02', kind: 'cabinet', site: 'nga-tu-vong', parents: ['nga-tu-vong'], geo: { lat: 20.9966, lon: 105.8411 } }),
  node({ id: 'SW-02', kind: 'switch', site: 'nga-tu-vong', parents: ['CB-02'], geo: { lat: 20.9966, lon: 105.8411 } }),
  node({ id: 'CAM-03', kind: 'device', site: 'nga-tu-vong', parents: ['SW-02'], device_type: 'camera', geo: { lat: 20.9967, lon: 105.8409 } }),
];

export const powerOutageState: ItsFieldStateResponse = {
  observed_at: '2026-09-28T08:00:05Z',
  available: true,
  nodes: {
    'CB-01': {
      health: 'offline',
      reasons: ['Mất nguồn lưới, UPS đã cạn'],
      metrics: { its_cabinet_power_supply_ok: 0, its_cabinet_ups_battery_ratio: 0, its_cabinet_temperature_celsius: 34.2, its_cabinet_fan_rpm: 0 },
    },
    'SW-01': { health: 'offline', reasons: ['Switch không phản hồi'], metrics: { its_switch_up: 0 } },
    'FIBER-NTS-01': { health: 'online', reasons: [], metrics: { its_uplink_up: 1 } },
    'CAM-01': { health: 'offline', reasons: ['Mất tín hiệu RTSP/ping'], metrics: { its_device_up: 0, its_switch_port_poe_watts: 0 } },
    'CAM-02': { health: 'offline', reasons: ['Mất tín hiệu RTSP/ping'], metrics: { its_device_up: 0 } },
    'IOT-01': { health: 'offline', reasons: ['Mất tín hiệu RTSP/ping'], metrics: { its_device_up: 0 } },
    'CB-02': { health: 'online', reasons: [], metrics: { its_cabinet_power_supply_ok: 1, its_cabinet_temperature_celsius: 35.1 } },
    'SW-02': { health: 'online', reasons: [], metrics: { its_switch_up: 1 } },
    'CAM-03': {
      health: 'degraded',
      reasons: ['Bitrate còn 50% so với chuẩn'],
      metrics: {
        its_device_up: 1,
        its_camera_bitrate_kbps: 1536,
        its_camera_bitrate_baseline_kbps: 3072,
        its_camera_fps: 24.1,
        its_camera_frame_drop_ratio: 0.03,
        its_switch_port_poe_watts: 9.4,
      },
    },
  },
};

export const powerOutageIncident: ItsIncident = {
  incident_id: 'inc-1',
  title: 'Ngã Tư Sở · CB-01 · ITSCabinetPowerFailure',
  status: 'OPEN',
  opened_at: '2026-09-28T08:00:00Z',
  sites: ['nga-tu-so'],
  root_nodes: ['CB-01'],
  roots: ['ITSCabinetPowerFailure@CB-01'],
  symptom_count: 3,
  root_alerts: [
    {
      alert_id: 'a-1',
      alert_name: 'ITSCabinetPowerFailure',
      node_id: 'CB-01',
      analysis: {
        run_id: 'run-1',
        state: 'COMPLETED',
        summary: 'Tủ CB-01 mất nguồn lưới, UPS cạn khiến toàn bộ thiết bị phía sau mất kết nối.',
        top_cause: 'Mất nguồn lưới tủ CB-01',
        confidence: 0.92,
        causal_chain: [{ from_node: 'CB-01', to_node: 'SW-01', mechanism: 'UPS cạn, switch PoE mất điện' }],
      },
    },
  ],
  blast_radius: {
    root_id: 'CB-01',
    root_kind: 'cabinet',
    devices: ['CAM-01', 'CAM-02', 'IOT-01'],
    switches: ['SW-01'],
    cabinets: ['CB-01'],
    sites: ['nga-tu-so'],
    geo_bbox: [21.0028, 105.8198, 21.0032, 105.8203],
  },
  updated_at: '2026-09-28T08:00:04Z',
};

/** CB-02 fan failed: still online but heating toward the critical limit; CAM-03 lens drifting. */
export const forecastState: ItsFieldStateResponse = {
  ...powerOutageState,
  nodes: {
    ...powerOutageState.nodes,
    'CB-02': {
      health: 'degraded',
      reasons: ['Quạt tản nhiệt ngừng quay'],
      metrics: { its_cabinet_power_supply_ok: 1, its_cabinet_temperature_celsius: 48, its_cabinet_fan_rpm: 0 },
      score: 66,
      grade: 'fair',
      components: [
        { key: 'power', label: 'Nguồn điện', score: 100, weight: 0.35, detail: 'Nguồn lưới ổn định' },
        { key: 'thermal', label: 'Nhiệt độ', score: 85, weight: 0.35, detail: '48.0°C' },
        { key: 'cooling', label: 'Tản nhiệt', score: 0, weight: 0.1, detail: 'Quạt ngừng quay' },
        { key: 'trend', label: 'Xu hướng', score: 4.7, weight: 0.2, detail: 'Dự báo quá nhiệt 65°C sau ~3 phút (đang tăng 6.0°C/phút)' },
      ],
      forecasts: [
        {
          kind: 'overheat',
          metric: 'its_cabinet_temperature_celsius',
          current: 48,
          threshold: 65,
          slope_per_second: 0.1,
          eta_seconds: 170,
          message: 'Dự báo quá nhiệt 65°C sau ~3 phút (đang tăng 6.0°C/phút)',
        },
      ],
    },
    'CAM-03': {
      ...powerOutageState.nodes['CAM-03'],
      score: 72,
      grade: 'fair',
      components: [],
      forecasts: [
        {
          kind: 'lens_degradation',
          metric: 'its_camera_bitrate_kbps',
          current: 1536,
          threshold: 1843.2,
          slope_per_second: -1,
          eta_seconds: 1200,
          message: 'Dự báo bitrate xuống dưới 60% chuẩn sau ~20 phút — lên lịch vệ sinh ống kính',
        },
      ],
    },
  },
};

export const powerOutageAssessment: ItsNodeAssessment = {
  node_id: 'CAM-01',
  available: true,
  summary: 'Most upstream failure for CAM-01: CB-01 (mains lost, UPS exhausted), affecting 3 device(s).',
  suspected_root: { node_id: 'CB-01', reason: 'mains lost, UPS exhausted' },
  root_kind: 'cabinet',
  remote_remediation_applicable: false,
  healthy_upstream: ['FIBER-NTS-01'],
  recommended_action: { tool: 'its_create_field_work_order', node_id: 'CB-01', category: 'power', priority: 'P1' },
  blast_radius: powerOutageIncident.blast_radius,
};

export const cameraHangAssessment: ItsNodeAssessment = {
  node_id: 'CAM-01',
  available: true,
  summary: 'Most upstream failure for CAM-01: CAM-01 (device unreachable), affecting 1 device(s).',
  suspected_root: { node_id: 'CAM-01', reason: 'device unreachable' },
  root_kind: 'device',
  remote_remediation_applicable: true,
  healthy_upstream: ['SW-01', 'CB-01', 'FIBER-NTS-01'],
  recommended_action: { tool: 'its_reset_poe_port', device_id: 'CAM-01', switch_id: 'SW-01', switch_port: '1' },
  blast_radius: { ...powerOutageIncident.blast_radius!, root_id: 'CAM-01', root_kind: 'device', devices: ['CAM-01'] },
};
