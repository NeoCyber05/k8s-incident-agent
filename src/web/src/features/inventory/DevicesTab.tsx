import React, { useMemo, useState } from 'react';
import { Pencil, Plus, Trash2 } from 'lucide-react';
import { iconForKind } from '../livemap/catalog';
import { DeviceForm } from './DeviceForm';
import type { DeviceRecord } from './types';
import { describeError, useInventoryWrite, type InventoryData } from './useInventory';

export const DevicesTab: React.FC<{ data: InventoryData; canEdit: boolean }> = ({ data, canEdit }) => {
  const write = useInventoryWrite();
  const [editing, setEditing] = useState<DeviceRecord | 'new' | null>(null);
  const [site, setSite] = useState('');
  const [type, setType] = useState('');
  const [query, setQuery] = useState('');
  const [error, setError] = useState('');
  const types = useMemo(() => new Map(data.deviceTypes.map((item) => [item.code, item])), [data.deviceTypes]);
  const siteName = (id: string | null) => data.sites.find((item) => item.id === id)?.display_name ?? id ?? '—';

  const rows = data.devices.filter(
    (item) =>
      (!site || item.site_id === site) &&
      (!type || item.type === type) &&
      (!query || item.id.toLowerCase().includes(query.trim().toLowerCase())),
  );

  const remove = async (id: string) => {
    if (!window.confirm(`Xóa thiết bị ${id}?`)) return;
    setError('');
    try {
      await write.mutateAsync({ action: 'delete', kind: 'devices', id });
    } catch (err) {
      setError(describeError(err));
    }
  };

  return (
    <section className="inventory-section">
      <div className="inventory-filters">
        <select aria-label="Lọc nút giao" value={site} onChange={(e) => setSite(e.target.value)}>
          <option value="">Mọi nút giao</option>
          {data.sites.map((item) => <option key={item.id} value={item.id}>{item.display_name ?? item.id}</option>)}
        </select>
        <select aria-label="Lọc loại" value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">Mọi loại</option>
          {data.deviceTypes.map((item) => <option key={item.code} value={item.code}>{item.label_vi}</option>)}
        </select>
        <input aria-label="Tìm mã thiết bị" placeholder="Tìm mã…" value={query} onChange={(e) => setQuery(e.target.value)} />
        <span>{rows.length}/{data.devices.length} thiết bị</span>
        {canEdit ? (
          <button type="button" onClick={() => setEditing('new')}><Plus size={14} /> Thêm thiết bị</button>
        ) : null}
      </div>
      {error ? <p className="inventory-error" role="alert">{error}</p> : null}
      {editing ? (
        <DeviceForm
          key={editing === 'new' ? 'new' : editing.id}
          data={data}
          initial={editing === 'new' ? null : editing}
          onCancel={() => setEditing(null)}
          onSubmit={async (id, body, create) => {
            await write.mutateAsync({ action: 'save', kind: 'devices', id, body, create });
            setEditing(null);
          }}
        />
      ) : null}
      <table className="inventory-table">
        <thead>
          <tr><th>Mã</th><th>Loại</th><th>Nút giao</th><th>Switch · cổng</th><th>Model</th><th /></tr>
        </thead>
        <tbody>
          {rows.map((item) => {
            const spec = types.get(item.type);
            const Icon = iconForKind(item.type, spec?.icon);
            return (
              <tr key={item.id}>
                <td>{item.id}</td>
                <td><span className="inventory-type"><Icon size={14} aria-hidden="true" />{spec?.label_vi ?? item.type}</span></td>
                <td>{siteName(item.site_id)}</td>
                <td>{item.switch_id} · {item.port}</td>
                <td>{item.model ?? '—'}</td>
                <td className="inventory-actions">
                  {canEdit ? (
                    <>
                      <button type="button" aria-label={`Sửa ${item.id}`} onClick={() => setEditing(item)}><Pencil size={14} /></button>
                      <button type="button" aria-label={`Xóa ${item.id}`} onClick={() => void remove(item.id)}><Trash2 size={14} /></button>
                    </>
                  ) : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
};
