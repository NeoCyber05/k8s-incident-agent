import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { DeviceForm } from './DeviceForm';
import { FIXTURE } from './fixtures';
import type { InventoryData } from './useInventory';

vi.mock('./GeoPicker', () => ({
  GeoPicker: ({ lat, lon, onPick }: { lat: number | null; lon: number | null; onPick: (lat: number, lon: number) => void }) => (
    <>
      <span data-testid="geo-props">{`${lat}|${lon}`}</span>
      <button type="button" onClick={() => onPick(21.0035, 105.8205)}>Chọn trên bản đồ</button>
    </>
  ),
}));

const data = {
  deviceTypes: FIXTURE['device-types'], sites: FIXTURE.sites, uplinks: FIXTURE.uplinks,
  cabinets: FIXTURE.cabinets, switches: FIXTURE.switches, devices: FIXTURE.devices,
} as unknown as InventoryData;

describe('DeviceForm', () => {
  it('offers only free ports and submits the device body', async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<DeviceForm data={data} initial={null} onSubmit={onSubmit} onCancel={() => undefined} />);

    fireEvent.change(screen.getByLabelText('Mã thiết bị'), { target: { value: 'CAM-10' } });
    fireEvent.change(screen.getByLabelText('Loại'), { target: { value: 'camera' } });
    fireEvent.change(screen.getByLabelText('Nút giao'), { target: { value: 'nga-tu-so' } });
    fireEvent.change(screen.getByLabelText('Tủ'), { target: { value: 'CB-01' } });
    fireEvent.change(screen.getByLabelText('Switch'), { target: { value: 'SW-01' } });
    const ports = Array.from((screen.getByLabelText('Cổng') as HTMLSelectElement).options).map((option) => option.value);
    expect(ports).not.toContain('1');
    expect(ports).not.toContain('2');
    fireEvent.change(screen.getByLabelText('Cổng'), { target: { value: '3' } });
    fireEvent.change(screen.getByLabelText('Bitrate chuẩn (kbps)'), { target: { value: '4096' } });
    fireEvent.click(screen.getByRole('button', { name: 'Chọn trên bản đồ' }));
    fireEvent.click(screen.getByRole('button', { name: 'Lưu' }));

    await waitFor(() => expect(onSubmit).toHaveBeenCalled());
    expect(onSubmit).toHaveBeenCalledWith('CAM-10', {
      type: 'camera', switch_id: 'SW-01', port: '3', geo: { lat: 21.0035, lon: 105.8205 },
      attributes: { baseline_bitrate_kbps: 4096 },
    }, true);
  });

  it('keeps the original display_name when editing', async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    const named = { ...data.devices[1], display_name: 'Biển báo Ngã Tư Sở' };
    render(<DeviceForm data={data} initial={named} onSubmit={onSubmit} onCancel={() => undefined} />);
    fireEvent.click(screen.getByRole('button', { name: 'Lưu' }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalled());
    expect(onSubmit.mock.calls[0][1]).toMatchObject({ display_name: 'Biển báo Ngã Tư Sở' });
  });

  it('does not crash or send geo for non-numeric coordinates', async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(<DeviceForm data={data} initial={data.devices[0]} onSubmit={onSubmit} onCancel={() => undefined} />);
    fireEvent.change(screen.getByLabelText('Vĩ độ'), { target: { value: '21,0278' } });
    fireEvent.change(screen.getByLabelText('Kinh độ'), { target: { value: '-' } });
    expect(screen.getByTestId('geo-props')).toHaveTextContent('null|null');
    fireEvent.click(screen.getByRole('button', { name: 'Lưu' }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalled());
    expect(onSubmit.mock.calls[0][1]).not.toHaveProperty('geo');
  });

  it('keeps a port outside the free list selectable', () => {
    const onDevice = { ...data.devices[0], port: '30' };
    render(<DeviceForm data={data} initial={onDevice} onSubmit={vi.fn()} onCancel={() => undefined} />);
    const select = screen.getByLabelText('Cổng') as HTMLSelectElement;
    expect(Array.from(select.options).map((option) => option.value)).toContain('30');
    expect(select.value).toBe('30');
  });

  it('shows the API error and keeps the form open', async () => {
    const onSubmit = vi.fn().mockRejectedValue(Object.assign(new Error('port 3 on SW-01 is used by X'), { dependents: ['X'] }));
    render(<DeviceForm data={data} initial={data.devices[0]} onSubmit={onSubmit} onCancel={() => undefined} />);
    fireEvent.click(screen.getByRole('button', { name: 'Lưu' }));
    expect(await screen.findByText(/phụ thuộc: X/)).toBeInTheDocument();
    expect(screen.getByLabelText('Mã thiết bị')).toBeDisabled();
  });
});
