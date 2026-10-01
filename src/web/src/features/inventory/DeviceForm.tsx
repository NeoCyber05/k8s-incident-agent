import React, { useMemo, useState } from 'react';
import { GeoPicker } from './GeoPicker';
import { buildDeviceBody, finiteOrNull, freePorts, ID_RE } from './inventoryModel';
import type { DeviceRecord } from './types';
import { describeError, type InventoryData } from './useInventory';

interface Props {
  data: InventoryData;
  initial: DeviceRecord | null;
  onSubmit: (id: string, body: Record<string, unknown>, create: boolean) => Promise<void>;
  onCancel: () => void;
}

export const DeviceForm: React.FC<Props> = ({ data, initial, onSubmit, onCancel }) => {
  const initialCabinet = data.switches.find((item) => item.id === initial?.switch_id)?.cabinet_id ?? '';
  const { baseline_bitrate_kbps: initialBaseline, ...otherAttributes } = initial?.attributes ?? {};
  const [id, setId] = useState(initial?.id ?? '');
  const [type, setType] = useState(initial?.type ?? '');
  const [siteId, setSiteId] = useState(initial?.site_id ?? '');
  const [cabinetId, setCabinetId] = useState(initialCabinet);
  const [switchId, setSwitchId] = useState(initial?.switch_id ?? '');
  const [port, setPort] = useState(initial?.port ?? '');
  const [model, setModel] = useState(initial?.model ?? '');
  const [heading, setHeading] = useState(initial?.heading ?? '');
  const [installedAt, setInstalledAt] = useState(initial?.installed_at ?? '');
  const [lat, setLat] = useState(initial?.geo ? String(initial.geo.lat) : '');
  const [lon, setLon] = useState(initial?.geo ? String(initial.geo.lon) : '');
  const [baselineKbps, setBaselineKbps] = useState(initialBaseline !== undefined ? String(initialBaseline) : '');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const cabinets = data.cabinets.filter((item) => item.site_id === siteId);
  const switches = data.switches.filter((item) => item.cabinet_id === cabinetId);
  const ports = useMemo(() => {
    if (!switchId) return [];
    const free = freePorts(switchId, data.devices, initial?.id ?? null);
    return port && !free.includes(port) ? [...free, port] : free;
  }, [switchId, data.devices, initial, port]);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!ID_RE.test(id)) return setError('Mã thiết bị chỉ gồm chữ, số, dấu chấm, gạch ngang, gạch dưới');
    if (!type || !switchId || !port) return setError('Chọn loại, switch và cổng');
    setBusy(true);
    setError('');
    try {
      await onSubmit(
        id,
        buildDeviceBody({ type, switchId, port, model, heading, installedAt, lat, lon, baselineKbps, otherAttributes, displayName: initial?.display_name ?? '' }),
        initial === null,
      );
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="inventory-form" onSubmit={submit} aria-label={initial ? `Sửa ${initial.id}` : 'Thêm thiết bị'}>
      <label>Mã thiết bị
        <input aria-label="Mã thiết bị" value={id} disabled={initial !== null} onChange={(e) => setId(e.target.value)} />
      </label>
      <label>Loại
        <select aria-label="Loại" value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">— chọn —</option>
          {data.deviceTypes.map((item) => <option key={item.code} value={item.code}>{item.label_vi}</option>)}
        </select>
      </label>
      <label>Nút giao
        <select aria-label="Nút giao" value={siteId} onChange={(e) => { setSiteId(e.target.value); setCabinetId(''); setSwitchId(''); setPort(''); }}>
          <option value="">— chọn —</option>
          {data.sites.map((item) => <option key={item.id} value={item.id}>{item.display_name ?? item.id}</option>)}
        </select>
      </label>
      <label>Tủ
        <select aria-label="Tủ" value={cabinetId} onChange={(e) => { setCabinetId(e.target.value); setSwitchId(''); setPort(''); }}>
          <option value="">— chọn —</option>
          {cabinets.map((item) => <option key={item.id} value={item.id}>{item.id}</option>)}
        </select>
      </label>
      <label>Switch
        <select aria-label="Switch" value={switchId} onChange={(e) => { setSwitchId(e.target.value); setPort(''); }}>
          <option value="">— chọn —</option>
          {switches.map((item) => <option key={item.id} value={item.id}>{item.id}</option>)}
        </select>
      </label>
      <label>Cổng
        <select aria-label="Cổng" value={port} onChange={(e) => setPort(e.target.value)}>
          <option value="">— chọn —</option>
          {ports.map((item) => <option key={item} value={item}>{item}</option>)}
        </select>
      </label>
      <label>Model<input aria-label="Model" value={model} onChange={(e) => setModel(e.target.value)} /></label>
      <label>Hướng<input aria-label="Hướng" value={heading} onChange={(e) => setHeading(e.target.value)} /></label>
      <label>Ngày lắp<input aria-label="Ngày lắp" type="date" value={installedAt} onChange={(e) => setInstalledAt(e.target.value)} /></label>
      {type === 'camera' ? (
        <label>Bitrate chuẩn (kbps)
          <input aria-label="Bitrate chuẩn (kbps)" type="number" min={0} value={baselineKbps} onChange={(e) => setBaselineKbps(e.target.value)} />
        </label>
      ) : null}
      <label>Vĩ độ<input aria-label="Vĩ độ" value={lat} onChange={(e) => setLat(e.target.value)} /></label>
      <label>Kinh độ<input aria-label="Kinh độ" value={lon} onChange={(e) => setLon(e.target.value)} /></label>
      <div className="inventory-form-wide">
        <GeoPicker
          lat={finiteOrNull(lat)}
          lon={finiteOrNull(lon)}
          onPick={(pickedLat, pickedLon) => { setLat(String(pickedLat)); setLon(String(pickedLon)); }}
        />
      </div>
      <div className="inventory-form-footer">
        {error ? <span className="inventory-error" role="alert">{error}</span> : null}
        <button type="button" onClick={onCancel}>Hủy</button>
        <button type="submit" disabled={busy}>Lưu</button>
      </div>
    </form>
  );
};
