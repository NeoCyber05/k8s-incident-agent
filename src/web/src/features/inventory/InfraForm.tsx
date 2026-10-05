import React, { useState } from 'react';
import { geoFromInputs, ID_RE } from './inventoryModel';
import type { CabinetRecord, SiteRecord, SwitchRecord, UplinkRecord } from './types';
import { describeError, type InventoryData } from './useInventory';

export type InfraKind = 'sites' | 'uplinks' | 'cabinets' | 'switches';

export interface InfraFormTarget {
  kind: InfraKind;
  /** Existing record when editing. */
  record?: SiteRecord | UplinkRecord | CabinetRecord | SwitchRecord;
  /** Parent id when creating: site for uplinks/cabinets, cabinet for switches. */
  parentId?: string;
}

const KIND_TITLE: Record<InfraKind, string> = { sites: 'nút giao', uplinks: 'uplink', cabinets: 'tủ', switches: 'switch' };

const optional = (value: string) => value.trim() || undefined;
const optionalNumber = (value: string) => (value.trim() === '' ? undefined : Number(value));

export const InfraForm: React.FC<{
  data: InventoryData;
  target: InfraFormTarget;
  onSubmit: (id: string, body: Record<string, unknown>, create: boolean) => Promise<void>;
  onCancel: () => void;
}> = ({ data, target, onSubmit, onCancel }) => {
  const record = (target.record ?? {}) as Record<string, any>;
  const create = target.record === undefined;
  const [id, setId] = useState<string>(record.id ?? '');
  const [name, setName] = useState<string>(record.display_name ?? '');
  const [route, setRoute] = useState<string>(record.route ?? '');
  const [lat, setLat] = useState<string>(record.geo ? String(record.geo.lat) : '');
  const [lon, setLon] = useState<string>(record.geo ? String(record.geo.lon) : '');
  const [linkKind, setLinkKind] = useState<string>(record.kind ?? 'fiber');
  const [provider, setProvider] = useState<string>(record.provider ?? '');
  const [powerFeed, setPowerFeed] = useState<string>(record.power_feed ?? '');
  const [ups, setUps] = useState<string>(record.ups_capacity_min !== undefined ? String(record.ups_capacity_min) : '');
  const [uplinkId, setUplinkId] = useState<string>(record.uplink_id ?? '');
  const [telemetrySource, setTelemetrySource] = useState<string>(record.telemetry_source ?? 'simulator');
  const [mqttNode, setMqttNode] = useState<string>(record.mqtt_node ?? '');
  const [probeHost, setProbeHost] = useState<string>(record.probe_host ?? '');
  const [probePort, setProbePort] = useState<string>(record.probe_port !== undefined ? String(record.probe_port) : '');
  const [error, setError] = useState('');

  const siteId: string = record.site_id ?? target.parentId ?? '';
  const cabinetId: string = record.cabinet_id ?? target.parentId ?? '';
  const switchSite = data.cabinets.find((item) => item.id === cabinetId)?.site_id;
  const geo = geoFromInputs(lat, lon);

  const body = (): Record<string, unknown> => {
    const raw: Record<string, unknown> =
      target.kind === 'sites'
        ? {
            display_name: optional(name),
            route: optional(route),
            telemetry_source: telemetrySource === 'real' ? 'real' : undefined,
            geo,
          }
        : target.kind === 'uplinks'
          ? { site_id: siteId, kind: optional(linkKind), provider: optional(provider) }
          : target.kind === 'cabinets'
            ? {
                site_id: siteId,
                power_feed: optional(powerFeed),
                ups_capacity_min: optionalNumber(ups),
                mqtt_node: optional(mqttNode),
                geo,
              }
            : {
                cabinet_id: cabinetId,
                uplink_id: optional(uplinkId),
                probe_host: optional(probeHost),
                probe_port: optionalNumber(probePort),
              };
    return Object.fromEntries(Object.entries(raw).filter(([, value]) => value !== undefined));
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!ID_RE.test(id)) return setError('Mã chỉ gồm chữ, số, dấu chấm, gạch ngang, gạch dưới');
    setError('');
    try {
      await onSubmit(id, body(), create);
    } catch (err) {
      setError(describeError(err));
    }
  };

  return (
    <form className="inventory-form" onSubmit={submit} aria-label={`${create ? 'Thêm' : 'Sửa'} ${KIND_TITLE[target.kind]}`}>
      <label>Mã<input aria-label="Mã" value={id} disabled={!create} onChange={(e) => setId(e.target.value)} /></label>
      {target.kind === 'sites' ? (
        <>
          <label>Tên hiển thị<input aria-label="Tên hiển thị" value={name} onChange={(e) => setName(e.target.value)} /></label>
          <label>Tuyến đường<input aria-label="Tuyến đường" value={route} onChange={(e) => setRoute(e.target.value)} /></label>
          <label>Nguồn telemetry
            <select aria-label="Nguồn telemetry" value={telemetrySource} onChange={(e) => setTelemetrySource(e.target.value)}>
              <option value="simulator">Mô phỏng</option>
              <option value="real">Thiết bị thật</option>
            </select>
          </label>
        </>
      ) : null}
      {target.kind === 'uplinks' ? (
        <>
          <label>Loại kết nối
            <select aria-label="Loại kết nối" value={linkKind} onChange={(e) => setLinkKind(e.target.value)}>
              <option value="fiber">Cáp quang</option>
              <option value="lte">4G/LTE</option>
              <option value="microwave">Vi ba</option>
            </select>
          </label>
          <label>Nhà cung cấp<input aria-label="Nhà cung cấp" value={provider} onChange={(e) => setProvider(e.target.value)} /></label>
        </>
      ) : null}
      {target.kind === 'cabinets' ? (
        <>
          <label>Lộ nguồn EVN<input aria-label="Lộ nguồn EVN" value={powerFeed} onChange={(e) => setPowerFeed(e.target.value)} /></label>
          <label>UPS (phút)<input aria-label="UPS (phút)" type="number" min={0} value={ups} onChange={(e) => setUps(e.target.value)} /></label>
          <label>MQTT node<input aria-label="MQTT node" value={mqttNode} onChange={(e) => setMqttNode(e.target.value)} /></label>
        </>
      ) : null}
      {target.kind === 'switches' ? (
        <>
          <label>Uplink
            <select aria-label="Uplink" value={uplinkId} onChange={(e) => setUplinkId(e.target.value)}>
              <option value="">— không —</option>
              {data.uplinks.filter((item) => item.site_id === switchSite).map((item) => (
                <option key={item.id} value={item.id}>{item.id}</option>
              ))}
            </select>
          </label>
          <label>Probe host<input aria-label="Probe host" value={probeHost} onChange={(e) => setProbeHost(e.target.value)} /></label>
          <label>Probe port
            <input aria-label="Probe port" type="number" min={1} max={65535} value={probePort} onChange={(e) => setProbePort(e.target.value)} />
          </label>
        </>
      ) : null}
      {target.kind === 'sites' || target.kind === 'cabinets' ? (
        <>
          <label>Vĩ độ<input aria-label="Vĩ độ" value={lat} onChange={(e) => setLat(e.target.value)} /></label>
          <label>Kinh độ<input aria-label="Kinh độ" value={lon} onChange={(e) => setLon(e.target.value)} /></label>
        </>
      ) : null}
      <div className="inventory-form-footer">
        {error ? <span className="inventory-error" role="alert">{error}</span> : null}
        <button type="button" onClick={onCancel}>Hủy</button>
        <button type="submit">Lưu</button>
      </div>
    </form>
  );
};
