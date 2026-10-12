import React, { useState } from 'react';
import { Trash2 } from 'lucide-react';
import { DEVICE_ICON_NAMES, iconForKind } from '../livemap/catalog';
import {
  buildDeviceTypeBody, duplicateMetricKey, emptyMetricRow, FIELD_ACTION_LABEL, metricRowError, metricRowFromSpec, TYPE_CODE_RE, type MetricRow,
} from './inventoryModel';
import type { DeviceTypeRecord } from './types';
import { describeError } from './useInventory';

export const DeviceTypeForm: React.FC<{
  initial: DeviceTypeRecord | null;
  onSubmit: (code: string, body: Record<string, unknown>, create: boolean) => Promise<void>;
  onCancel: () => void;
}> = ({ initial, onSubmit, onCancel }) => {
  const locked = initial?.builtin ?? false;
  const [code, setCode] = useState(initial?.code ?? '');
  const [label, setLabel] = useState(initial?.label_vi ?? '');
  const [icon, setIcon] = useState(initial?.icon ?? 'cpu');
  const [poe, setPoe] = useState(initial ? String(initial.poe_watts) : '0');
  const [actions, setActions] = useState<string[]>(initial?.allowed_actions ?? []);
  const [metrics, setMetrics] = useState<MetricRow[]>(initial?.metrics.map(metricRowFromSpec) ?? []);
  const [error, setError] = useState('');
  const Preview = iconForKind(code || 'device', icon);

  const updateMetric = (index: number, patch: Partial<MetricRow>) =>
    setMetrics((rows) => rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  const toggleAction = (action: string) =>
    setActions((current) => (current.includes(action) ? current.filter((item) => item !== action) : [...current, action].sort()));

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!TYPE_CODE_RE.test(code)) return setError('Mã loại: chữ thường, số, gạch dưới (2–32 ký tự)');
    if (!label.trim()) return setError('Cần tên hiển thị');
    const problem = metrics.map(metricRowError).find(Boolean);
    if (problem) return setError(problem);
    const duplicate = duplicateMetricKey(metrics);
    if (duplicate) return setError(`Mã metric "${duplicate}" bị trùng`);
    setError('');
    try {
      await onSubmit(
        code,
        buildDeviceTypeBody({ label_vi: label, icon, poe_watts: poe, allowed_actions: actions, metrics }),
        initial === null,
      );
    } catch (err) {
      setError(describeError(err));
    }
  };

  const cell = (index: number, field: keyof MetricRow, aria: string, type = 'text') => (
    <input
      aria-label={`${aria} metric ${index + 1}`}
      type={type}
      step={type === 'number' ? 'any' : undefined}
      value={metrics[index][field] as string}
      onChange={(e) => updateMetric(index, { [field]: e.target.value } as Partial<MetricRow>)}
    />
  );

  return (
    <form className="inventory-form" onSubmit={submit} aria-label={initial ? `Sửa loại ${initial.code}` : 'Thêm loại thiết bị'}>
      <label>Mã loại<input aria-label="Mã loại" value={code} disabled={initial !== null} onChange={(e) => setCode(e.target.value)} /></label>
      <label>Tên hiển thị<input aria-label="Tên hiển thị" value={label} onChange={(e) => setLabel(e.target.value)} /></label>
      <label>Biểu tượng
        <span className="inventory-type">
          <Preview size={16} aria-hidden="true" />
          <select aria-label="Biểu tượng" value={icon} onChange={(e) => setIcon(e.target.value)}>
            {DEVICE_ICON_NAMES.map((name) => <option key={name} value={name}>{name}</option>)}
          </select>
        </span>
      </label>
      <label>PoE (W)<input aria-label="PoE (W)" type="number" min={0} max={90} step="any" value={poe} disabled={locked} onChange={(e) => setPoe(e.target.value)} /></label>
      <fieldset className="inventory-form-wide" disabled={locked}>
        <legend>Hành động từ xa được phép</legend>
        {Object.entries(FIELD_ACTION_LABEL).map(([action, text]) => (
          <label key={action} style={{ flexDirection: 'row', alignItems: 'center' }}>
            <input type="checkbox" checked={actions.includes(action)} onChange={() => toggleAction(action)} aria-label={text} />
            {text}
          </label>
        ))}
      </fieldset>
      <div className="inventory-form-wide">
        {locked ? (
          <p>Loại built-in: ngưỡng và metric được xử lý bởi rule riêng (bitrate, khung hình, ống kính).</p>
        ) : (
          <>
            <table className="inventory-metrics">
              <thead>
                <tr>
                  <th>Mã</th><th>Nhãn</th><th>Đơn vị</th><th>Ý nghĩa</th><th>Chiều xấu</th><th>Cảnh báo</th><th>Nghiêm trọng</th>
                  <th>Mô phỏng bình thường</th><th>Mô phỏng lỗi</th><th />
                </tr>
              </thead>
              <tbody>
                {metrics.map((row, index) => (
                  <tr key={index}>
                    <td>{cell(index, 'key', 'Mã')}</td>
                    <td>{cell(index, 'label_vi', 'Nhãn')}</td>
                    <td>{cell(index, 'unit', 'Đơn vị')}</td>
                    <td>
                      <select aria-label={`Ý nghĩa metric ${index + 1}`} value={row.meaning ?? 'device_health'} onChange={(e) => updateMetric(index, { meaning: e.target.value as 'device_health' | 'environment' })}>
                        <option value="device_health">Sức khỏe thiết bị</option>
                        <option value="environment">Điều kiện môi trường</option>
                      </select>
                    </td>
                    <td>
                      <select
                        aria-label={`Chiều metric ${index + 1}`}
                        value={row.direction}
                        onChange={(e) => updateMetric(index, { direction: e.target.value as MetricRow['direction'] })}
                      >
                        <option value="above">Cao là xấu</option>
                        <option value="below">Thấp là xấu</option>
                      </select>
                    </td>
                    <td>{cell(index, 'warning', 'Ngưỡng cảnh báo', 'number')}</td>
                    <td>{cell(index, 'critical', 'Ngưỡng nghiêm trọng', 'number')}</td>
                    <td>{cell(index, 'simNormalMin', 'Min bình thường', 'number')}{cell(index, 'simNormalMax', 'Max bình thường', 'number')}</td>
                    <td>{cell(index, 'simFaultMin', 'Min lỗi', 'number')}{cell(index, 'simFaultMax', 'Max lỗi', 'number')}</td>
                    <td>
                      <button type="button" aria-label={`Xóa metric ${index + 1}`} onClick={() => setMetrics((rows) => rows.filter((_, i) => i !== index))}>
                        <Trash2 size={13} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <button type="button" onClick={() => setMetrics((rows) => [...rows, emptyMetricRow()])}>Thêm metric</button>
          </>
        )}
      </div>
      <div className="inventory-form-footer">
        {error ? <span className="inventory-error" role="alert">{error}</span> : null}
        <button type="button" onClick={onCancel}>Hủy</button>
        <button type="submit">Lưu</button>
      </div>
    </form>
  );
};
