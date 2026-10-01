import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { DeviceTypeForm } from './DeviceTypeForm';
import type { DeviceTypeRecord } from './types';

const camera: DeviceTypeRecord = {
  code: 'camera', builtin: true, label_vi: 'Camera giám sát', icon: 'cctv', poe_watts: 9.5,
  allowed_actions: ['reboot_device', 'reset_poe_port'], metrics: [],
};

describe('DeviceTypeForm', () => {
  it('creates a type with one metric', async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<DeviceTypeForm initial={null} onSubmit={onSubmit} onCancel={() => undefined} />);
    fireEvent.change(screen.getByLabelText('Mã loại'), { target: { value: 'vms' } });
    fireEvent.change(screen.getByLabelText('Tên hiển thị'), { target: { value: 'Biển báo VMS' } });
    fireEvent.change(screen.getByLabelText('Biểu tượng'), { target: { value: 'signpost' } });
    fireEvent.change(screen.getByLabelText('PoE (W)'), { target: { value: '25' } });
    fireEvent.click(screen.getByLabelText('Khởi động lại'));
    fireEvent.click(screen.getByRole('button', { name: 'Thêm metric' }));
    fireEvent.change(screen.getByLabelText('Mã metric 1'), { target: { value: 'pixel_fault_pct' } });
    fireEvent.change(screen.getByLabelText('Nhãn metric 1'), { target: { value: 'Điểm ảnh lỗi' } });
    fireEvent.change(screen.getByLabelText('Đơn vị metric 1'), { target: { value: '%' } });
    fireEvent.change(screen.getByLabelText('Ngưỡng cảnh báo metric 1'), { target: { value: '5' } });
    fireEvent.change(screen.getByLabelText('Ngưỡng nghiêm trọng metric 1'), { target: { value: '15' } });
    fireEvent.click(screen.getByRole('button', { name: 'Lưu' }));

    await waitFor(() => expect(onSubmit).toHaveBeenCalled());
    expect(onSubmit).toHaveBeenCalledWith(
      'vms',
      {
        label_vi: 'Biển báo VMS', icon: 'signpost', poe_watts: 25, allowed_actions: ['reboot_device'],
        metrics: [{ key: 'pixel_fault_pct', label_vi: 'Điểm ảnh lỗi', unit: '%', direction: 'above', warning: 5, critical: 15 }],
      },
      true,
    );
  });

  it('blocks thresholds in the wrong order', () => {
    const onSubmit = vi.fn();
    render(<DeviceTypeForm initial={null} onSubmit={onSubmit} onCancel={() => undefined} />);
    fireEvent.change(screen.getByLabelText('Mã loại'), { target: { value: 'vms' } });
    fireEvent.change(screen.getByLabelText('Tên hiển thị'), { target: { value: 'VMS' } });
    fireEvent.click(screen.getByRole('button', { name: 'Thêm metric' }));
    fireEvent.change(screen.getByLabelText('Mã metric 1'), { target: { value: 'x' } });
    fireEvent.change(screen.getByLabelText('Ngưỡng cảnh báo metric 1'), { target: { value: '20' } });
    fireEvent.change(screen.getByLabelText('Ngưỡng nghiêm trọng metric 1'), { target: { value: '15' } });
    fireEvent.click(screen.getByRole('button', { name: 'Lưu' }));
    expect(screen.getByRole('alert')).toHaveTextContent('ngưỡng cảnh báo');
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('blocks duplicate metric keys', () => {
    const onSubmit = vi.fn();
    render(<DeviceTypeForm initial={null} onSubmit={onSubmit} onCancel={() => undefined} />);
    fireEvent.change(screen.getByLabelText('Mã loại'), { target: { value: 'vms' } });
    fireEvent.change(screen.getByLabelText('Tên hiển thị'), { target: { value: 'VMS' } });
    for (const index of [1, 2]) {
      fireEvent.click(screen.getByRole('button', { name: 'Thêm metric' }));
      fireEvent.change(screen.getByLabelText(`Mã metric ${index}`), { target: { value: 'x' } });
      fireEvent.change(screen.getByLabelText(`Ngưỡng cảnh báo metric ${index}`), { target: { value: '5' } });
      fireEvent.change(screen.getByLabelText(`Ngưỡng nghiêm trọng metric ${index}`), { target: { value: '15' } });
    }
    fireEvent.click(screen.getByRole('button', { name: 'Lưu' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Mã metric "x" bị trùng');
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it('accepts decimal values in numeric inputs', () => {
    render(<DeviceTypeForm initial={null} onSubmit={vi.fn()} onCancel={() => undefined} />);
    fireEvent.click(screen.getByRole('button', { name: 'Thêm metric' }));
    expect(screen.getByLabelText('PoE (W)')).toHaveAttribute('step', 'any');
    expect(screen.getByLabelText('PoE (W)')).toHaveAttribute('max', '90');
    for (const label of ['Ngưỡng cảnh báo', 'Ngưỡng nghiêm trọng', 'Min bình thường', 'Max bình thường', 'Min lỗi', 'Max lỗi']) {
      expect(screen.getByLabelText(`${label} metric 1`)).toHaveAttribute('step', 'any');
    }
    expect(screen.getByLabelText('Mã metric 1')).not.toHaveAttribute('step');
  });

  it('locks everything but label and icon for built-in types', () => {
    render(<DeviceTypeForm initial={camera} onSubmit={vi.fn()} onCancel={() => undefined} />);
    expect(screen.getByLabelText('PoE (W)')).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Thêm metric' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Tên hiển thị')).not.toBeDisabled();
  });
});
