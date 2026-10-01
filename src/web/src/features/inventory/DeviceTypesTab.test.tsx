import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { DeviceTypesTab } from './DeviceTypesTab';
import { FIXTURE } from './fixtures';
import type { InventoryData } from './useInventory';

const data = {
  deviceTypes: FIXTURE['device-types'], sites: FIXTURE.sites, uplinks: FIXTURE.uplinks,
  cabinets: FIXTURE.cabinets, switches: FIXTURE.switches, devices: FIXTURE.devices,
} as unknown as InventoryData;

describe('DeviceTypesTab', () => {
  it('resets the form when another type is picked for editing', () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <DeviceTypesTab data={data} canEdit />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Sửa camera' }));
    expect(screen.getByLabelText('Mã loại')).toHaveValue('camera');

    fireEvent.click(screen.getByRole('button', { name: 'Sửa vms' }));
    expect(screen.getByLabelText('Mã loại')).toHaveValue('vms');
    expect(screen.getByLabelText('Tên hiển thị')).toHaveValue('Biển báo điện tử VMS');
  });
});
