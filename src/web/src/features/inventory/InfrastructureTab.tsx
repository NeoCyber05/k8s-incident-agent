import React, { useState } from 'react';
import { Pencil, Plus, Trash2 } from 'lucide-react';
import { InfraForm, type InfraFormTarget, type InfraKind } from './InfraForm';
import { siteTree } from './inventoryModel';
import { describeError, useInventoryWrite, type InventoryData } from './useInventory';

export const InfrastructureTab: React.FC<{ data: InventoryData; canEdit: boolean }> = ({ data, canEdit }) => {
  const write = useInventoryWrite();
  const [target, setTarget] = useState<InfraFormTarget | null>(null);
  const [error, setError] = useState('');
  const tree = siteTree(data.sites, data.uplinks, data.cabinets, data.switches);
  const deviceCount = (switchId: string) => data.devices.filter((item) => item.switch_id === switchId).length;

  const remove = async (kind: InfraKind, id: string) => {
    if (!window.confirm(`Xóa ${id}?`)) return;
    setError('');
    try {
      await write.mutateAsync({ action: 'delete', kind, id });
    } catch (err) {
      setError(describeError(err));
    }
  };

  const actions = (kind: InfraKind, record: { id: string }) =>
    canEdit ? (
      <span className="inventory-actions">
        <button type="button" aria-label={`Sửa ${record.id}`} onClick={() => setTarget({ kind, record: record as never })}><Pencil size={13} /></button>
        <button type="button" aria-label={`Xóa ${record.id}`} onClick={() => void remove(kind, record.id)}><Trash2 size={13} /></button>
      </span>
    ) : null;

  const add = (kind: InfraKind, parentId: string | undefined, label: string) =>
    canEdit ? (
      <button type="button" aria-label={label} onClick={() => setTarget({ kind, parentId })}><Plus size={13} /></button>
    ) : null;

  return (
    <section className="inventory-section">
      <div className="inventory-filters">
        <span>{data.sites.length} nút giao · {data.cabinets.length} tủ · {data.switches.length} switch · {data.uplinks.length} uplink</span>
        {canEdit ? <button type="button" onClick={() => setTarget({ kind: 'sites' })}><Plus size={14} /> Thêm nút giao</button> : null}
      </div>
      {error ? <p className="inventory-error" role="alert">{error}</p> : null}
      {target ? (
        <InfraForm
          key={`${target.kind}:${target.record?.id ?? `new:${target.parentId ?? ''}`}`}
          data={data}
          target={target}
          onCancel={() => setTarget(null)}
          onSubmit={async (id, body, create) => {
            await write.mutateAsync({ action: 'save', kind: target.kind, id, body, create });
            setTarget(null);
          }}
        />
      ) : null}
      <ul className="inventory-tree">
        {tree.map(({ site, uplinks, cabinets }) => (
          <li key={site.id}>
            <div className="inventory-tree-row">
              <strong>{site.display_name ?? site.id}</strong>
              <span>
                {add('uplinks', site.id, `Thêm uplink vào ${site.id}`)}
                {add('cabinets', site.id, `Thêm tủ vào ${site.id}`)}
                {actions('sites', site)}
              </span>
            </div>
            <ul>
              {uplinks.map((uplink) => (
                <li key={uplink.id} className="inventory-tree-row">
                  <span>Uplink {uplink.id} · {uplink.kind ?? '—'}{uplink.provider ? ` · ${uplink.provider}` : ''}</span>
                  {actions('uplinks', uplink)}
                </li>
              ))}
              {cabinets.map(({ cabinet, switches }) => (
                <li key={cabinet.id}>
                  <div className="inventory-tree-row">
                    <span>{cabinet.id}</span>
                    <span>{add('switches', cabinet.id, `Thêm switch vào ${cabinet.id}`)}{actions('cabinets', cabinet)}</span>
                  </div>
                  <ul>
                    {switches.map((item) => (
                      <li key={item.id} className="inventory-tree-row">
                        <span>Switch {item.id} · uplink {item.uplink_id ?? '—'} · {deviceCount(item.id)} thiết bị</span>
                        {actions('switches', item)}
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </section>
  );
};
