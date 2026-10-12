import React, { useState } from 'react';
import { Pencil, Plus, Trash2 } from 'lucide-react';
import { iconForKind } from '../livemap/catalog';
import { DeviceTypeForm } from './DeviceTypeForm';
import { FIELD_ACTION_LABEL } from './inventoryModel';
import type { DeviceTypeRecord } from './types';
import { describeError, useInventoryWrite, type InventoryData } from './useInventory';

export const DeviceTypesTab: React.FC<{ data: InventoryData; canEdit: boolean }> = ({ data, canEdit }) => {
  const write = useInventoryWrite();
  const [editing, setEditing] = useState<DeviceTypeRecord | 'new' | null>(null);
  const [error, setError] = useState('');
  const usage = (code: string) => data.devices.filter((item) => item.type === code).length;

  const remove = async (code: string) => {
    if (!window.confirm(`Xóa loại ${code}?`)) return;
    setError('');
    try {
      await write.mutateAsync({ action: 'delete', kind: 'device-types', id: code });
    } catch (err) {
      setError(describeError(err));
    }
  };

  return (
    <section className="inventory-section">
      <div className="inventory-filters">
        <span>{data.deviceTypes.length} loại thiết bị</span>
        {canEdit ? <button type="button" onClick={() => setEditing('new')}><Plus size={14} /> Thêm loại</button> : null}
      </div>
      {error ? <p className="inventory-error" role="alert">{error}</p> : null}
      {editing ? (
        <DeviceTypeForm
          key={editing === 'new' ? 'new' : editing.code}
          initial={editing === 'new' ? null : editing}
          onCancel={() => setEditing(null)}
          onSubmit={async (code, body, create) => {
            await write.mutateAsync({ action: 'save', kind: 'device-types', id: code, body, create });
            setEditing(null);
          }}
        />
      ) : null}
      <table className="inventory-table">
        <thead>
          <tr><th>Loại</th><th>Mã</th><th>Metric (cảnh báo / nghiêm trọng)</th><th>Hành động</th><th>Thiết bị</th><th /></tr>
        </thead>
        <tbody>
          {data.deviceTypes.map((item) => {
            const Icon = iconForKind(item.code, item.icon);
            return (
              <tr key={item.code}>
                <td><span className="inventory-type"><Icon size={14} aria-hidden="true" />{item.label_vi}</span></td>
                <td>{item.code}{item.builtin ? ' · built-in' : ''}</td>
                <td>
                  {item.metrics.length === 0
                    ? '—'
                    : item.metrics.map((metric) => (
                        <div key={metric.key}>
                          <code>{metric.key}</code> {metric.direction === 'above' ? '>' : '<'} {metric.warning}/{metric.critical}{metric.unit}
                          {metric.meaning === 'environment' ? ' · cảnh báo môi trường' : ''}
                        </div>
                      ))}
                </td>
                <td>{item.allowed_actions.map((action) => FIELD_ACTION_LABEL[action] ?? action).join(', ') || '—'}</td>
                <td>{usage(item.code)}</td>
                <td className="inventory-actions">
                  {canEdit ? (
                    <>
                      <button type="button" aria-label={`Sửa ${item.code}`} onClick={() => setEditing(item)}><Pencil size={14} /></button>
                      {item.builtin ? null : (
                        <button type="button" aria-label={`Xóa ${item.code}`} onClick={() => void remove(item.code)}><Trash2 size={14} /></button>
                      )}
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
