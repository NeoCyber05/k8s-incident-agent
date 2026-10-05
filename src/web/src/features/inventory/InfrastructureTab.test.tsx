import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { InfrastructureTab } from './InfrastructureTab';
import { FIXTURE } from './fixtures';
import { deleteItem, InventoryApiError, saveItem } from './api';
import type { InventoryData } from './useInventory';

vi.mock('./api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api')>()),
  saveItem: vi.fn(),
  deleteItem: vi.fn(),
}));
vi.mock('./GeoPicker', () => ({ GeoPicker: () => null }));

const data = {
  deviceTypes: FIXTURE['device-types'], sites: FIXTURE.sites, uplinks: FIXTURE.uplinks,
  cabinets: FIXTURE.cabinets, switches: FIXTURE.switches, devices: FIXTURE.devices,
} as unknown as InventoryData;

function renderTab() {
  const client = new QueryClient();
  return render(<QueryClientProvider client={client}><InfrastructureTab data={data} canEdit /></QueryClientProvider>);
}

describe('InfrastructureTab', () => {
  it('renders the site tree', () => {
    renderTab();
    expect(screen.getByText('Ngã Tư Sở')).toBeInTheDocument();
    expect(screen.getByText('CB-01')).toBeInTheDocument();
    expect(screen.getByText(/SW-01/)).toBeInTheDocument();
    expect(screen.getByText(/^Uplink FIBER-NTS-01/)).toBeInTheDocument();
  });

  it('adds a switch under a cabinet with an uplink of the same site', async () => {
    vi.mocked(saveItem).mockResolvedValue({ revision: 2 });
    renderTab();
    fireEvent.click(screen.getByRole('button', { name: 'Thêm switch vào CB-01' }));
    fireEvent.change(screen.getByLabelText('Mã'), { target: { value: 'SW-09' } });
    fireEvent.change(screen.getByLabelText('Uplink'), { target: { value: 'FIBER-NTS-01' } });
    fireEvent.click(screen.getByRole('button', { name: 'Lưu' }));
    await waitFor(() =>
      expect(saveItem).toHaveBeenCalledWith('switches', 'SW-09', { cabinet_id: 'CB-01', uplink_id: 'FIBER-NTS-01' }, true),
    );
  });

  it('marks a site as real telemetry and gives its switch a probe target', async () => {
    vi.mocked(saveItem).mockResolvedValue({ revision: 2 });
    renderTab();
    fireEvent.click(screen.getByRole('button', { name: /Thêm nút giao/ }));
    fireEvent.change(screen.getByLabelText('Mã'), { target: { value: 'lab-vdt' } });
    fireEvent.change(screen.getByLabelText('Nguồn telemetry'), { target: { value: 'real' } });
    fireEvent.click(screen.getByRole('button', { name: 'Lưu' }));
    await waitFor(() =>
      expect(saveItem).toHaveBeenCalledWith('sites', 'lab-vdt', { telemetry_source: 'real' }, true),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Thêm switch vào CB-01' }));
    fireEvent.change(screen.getByLabelText('Mã'), { target: { value: 'SW-10' } });
    fireEvent.change(screen.getByLabelText('Probe host'), { target: { value: '192.168.0.1' } });
    fireEvent.change(screen.getByLabelText('Probe port'), { target: { value: '80' } });
    fireEvent.click(screen.getByRole('button', { name: 'Lưu' }));
    await waitFor(() =>
      expect(saveItem).toHaveBeenCalledWith(
        'switches', 'SW-10', { cabinet_id: 'CB-01', probe_host: '192.168.0.1', probe_port: 80 }, true,
      ),
    );
  });

  it('resets the form when another record is picked for editing', () => {
    renderTab();
    fireEvent.click(screen.getByRole('button', { name: 'Sửa CB-01' }));
    expect(screen.getByLabelText('Mã')).toHaveValue('CB-01');

    fireEvent.click(screen.getByRole('button', { name: 'Sửa SW-01' }));
    expect(screen.getByLabelText('Mã')).toHaveValue('SW-01');
  });

  it('reports a blocked delete with its dependents', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    vi.mocked(deleteItem).mockRejectedValue(new InventoryApiError(409, 'cabinets CB-01 still has dependents: SW-01', ['SW-01']));
    renderTab();
    fireEvent.click(screen.getByRole('button', { name: 'Xóa CB-01' }));
    expect(await screen.findByText(/phụ thuộc: SW-01/)).toBeInTheDocument();
  });
});
