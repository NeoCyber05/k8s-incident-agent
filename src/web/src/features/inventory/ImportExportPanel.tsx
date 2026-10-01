import React, { useState } from 'react';
import { Download, Upload } from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { exportInventoryYaml, importInventoryYaml, inventoryQueryKeys } from './api';
import type { ImportResult } from './types';
import { describeError } from './useInventory';

const KIND_LABEL: Record<string, string> = {
  'device-types': 'Loại thiết bị', sites: 'Nút giao', uplinks: 'Uplink', cabinets: 'Tủ', switches: 'Switch', devices: 'Thiết bị',
};

function readFile(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ''));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(file);
  });
}

export const ImportExportPanel: React.FC<{ canEdit: boolean }> = ({ canEdit }) => {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<'merge' | 'replace'>('merge');
  const [yaml, setYaml] = useState('');
  const [preview, setPreview] = useState<ImportResult | null>(null);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');

  const download = async () => {
    setError('');
    try {
      const text = await exportInventoryYaml();
      const url = URL.createObjectURL(new Blob([text], { type: 'application/yaml' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = 'its_inventory.yaml';
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(describeError(err));
    }
  };

  const dryRun = async (text: string, nextMode = mode) => {
    setError('');
    setStatus('');
    setPreview(null);
    try {
      setPreview(await importInventoryYaml(text, nextMode, true));
    } catch (err) {
      setError(describeError(err));
    }
  };

  const onFile = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const input = event.target;
    const file = input.files?.[0];
    if (!file) return;
    input.value = '';
    let text: string;
    try {
      text = await readFile(file);
    } catch (err) {
      setError(describeError(err));
      return;
    }
    setYaml(text);
    await dryRun(text);
  };

  const apply = async () => {
    setError('');
    try {
      const result = await importInventoryYaml(yaml, mode, false);
      setStatus(`Đã áp dụng · revision ${result.revision}`);
      setPreview(null);
      void queryClient.invalidateQueries({ queryKey: inventoryQueryKeys.all });
      void queryClient.invalidateQueries({ queryKey: ['its'] });
    } catch (err) {
      setError(describeError(err));
    }
  };

  return (
    <div className="inventory-filters">
      <button type="button" onClick={() => void download()}><Download size={14} /> Xuất YAML</button>
      {canEdit ? <button type="button" onClick={() => setOpen((value) => !value)}><Upload size={14} /> Nhập YAML</button> : null}
      {open && canEdit ? (
        <div className="inventory-form inventory-form-wide">
          <label>Tệp YAML<input aria-label="Tệp YAML" type="file" accept=".yaml,.yml" onChange={(e) => void onFile(e)} /></label>
          <label>Chế độ
            <select
              aria-label="Chế độ nhập"
              value={mode}
              onChange={(e) => {
                const next = e.target.value as 'merge' | 'replace';
                setMode(next);
                if (yaml) void dryRun(yaml, next);
              }}
            >
              <option value="merge">Gộp (thêm/cập nhật, không xóa)</option>
              <option value="replace">Thay thế toàn bộ (xóa node không có trong tệp)</option>
            </select>
          </label>
          {preview ? (
            <div className="inventory-form-wide inventory-diff">
              <strong>Xem trước thay đổi:</strong>
              <ul>
                {Object.entries(preview.changes).map(([kind, change]) => (
                  <li key={kind}>
                    {KIND_LABEL[kind] ?? kind}: +{change.created.length} ~{change.updated.length} −{change.deleted.length}
                    {change.deleted.length ? ` (xóa: ${change.deleted.join(', ')})` : ''}
                  </li>
                ))}
              </ul>
              <button type="button" onClick={() => void apply()}>Áp dụng</button>
            </div>
          ) : null}
          {status ? <span>{status}</span> : null}
        </div>
      ) : null}
      {error ? <span className="inventory-error" role="alert">{error}</span> : null}
    </div>
  );
};
