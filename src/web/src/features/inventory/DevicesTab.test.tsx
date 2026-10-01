import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { DevicesTab } from './DevicesTab';
import { FIXTURE } from './fixtures';
import type { InventoryData } from './useInventory';

vi.mock('./GeoPicker', () => ({ GeoPicker: () => null }));

const data = {
  deviceTypes: FIXTURE['device-types'], sites: FIXTURE.sites, uplinks: FIXTURE.uplinks,
  cabinets: FIXTURE.cabinets, switches: FIXTURE.switches, devices: FIXTURE.devices,
} as unknown as InventoryData;

describe('DevicesTab', () => {
  it('resets the form when another device is picked for editing', () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <DevicesTab data={data} canEdit />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Sửa CAM-01' }));
    expect(screen.getByLabelText('Mã thiết bị')).toHaveValue('CAM-01');
    expect(screen.getByLabelText('Model')).toHaveValue('Hikvision');

    fireEvent.click(screen.getByRole('button', { name: 'Sửa VMS-01' }));
    expect(screen.getByLabelText('Mã thiết bị')).toHaveValue('VMS-01');
    expect(screen.getByLabelText('Model')).toHaveValue('');
  });
});
