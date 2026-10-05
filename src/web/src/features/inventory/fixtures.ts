export const FIXTURE: Record<string, unknown[]> = {
  'device-types': [
    { code: 'camera', builtin: true, label_vi: 'Camera giám sát', icon: 'cctv', poe_watts: 9.5, allowed_actions: ['reboot_device', 'reset_poe_port'], metrics: [] },
    { code: 'vms', builtin: false, label_vi: 'Biển báo điện tử VMS', icon: 'signpost', poe_watts: 25, allowed_actions: ['reboot_device'],
      metrics: [{ key: 'pixel_fault_pct', label_vi: 'Điểm ảnh lỗi', unit: '%', direction: 'above', warning: 5, critical: 15 }] },
  ],
  sites: [{ id: 'nga-tu-so', display_name: 'Ngã Tư Sở' }],
  uplinks: [{ id: 'FIBER-NTS-01', site_id: 'nga-tu-so', kind: 'fiber' }],
  cabinets: [{ id: 'CB-01', site_id: 'nga-tu-so' }],
  switches: [{ id: 'SW-01', site_id: 'nga-tu-so', cabinet_id: 'CB-01', uplink_id: 'FIBER-NTS-01' }],
  devices: [
    { id: 'CAM-01', site_id: 'nga-tu-so', switch_id: 'SW-01', port: '1', type: 'camera', model: 'Hikvision', attributes: {} },
    { id: 'VMS-01', site_id: 'nga-tu-so', switch_id: 'SW-01', port: '2', type: 'vms', attributes: {} },
  ],
};
