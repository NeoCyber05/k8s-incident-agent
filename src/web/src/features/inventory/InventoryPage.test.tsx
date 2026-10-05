import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { InventoryPage } from './InventoryPage';
import { InventoryApiError, listItems } from './api';
import { FIXTURE } from './fixtures';

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return { ...actual, listItems: vi.fn(), saveItem: vi.fn(), deleteItem: vi.fn() };
});
vi.mock('./GeoPicker', () => ({ GeoPicker: () => <div data-testid="geo-picker" /> }));

function renderInventory() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <InventoryPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.mocked(listItems).mockImplementation(async (kind) => FIXTURE[kind] as never);
});
afterEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
});

describe('InventoryPage', () => {
  it('lists devices with their catalog label, read-only without a token', async () => {
    renderInventory();
    expect(await screen.findByText('VMS-01')).toBeInTheDocument();
    expect(screen.getAllByText('Biển báo điện tử VMS').length).toBeGreaterThan(0);
    expect(screen.queryByRole('button', { name: 'Thêm thiết bị' })).not.toBeInTheDocument();
  });

  it('enables editing once a token is saved', async () => {
    renderInventory();
    await screen.findByText('VMS-01');
    fireEvent.change(screen.getByLabelText('Admin token'), { target: { value: 'secret' } });
    fireEvent.click(screen.getByRole('button', { name: 'Lưu token' }));
    expect(screen.getByRole('button', { name: 'Thêm thiết bị' })).toBeInTheDocument();
    expect(localStorage.getItem('its_inventory_admin_token')).toBe('secret');
  });

  it('switches to the device-type catalog tab', async () => {
    renderInventory();
    await screen.findByText('VMS-01');
    fireEvent.click(screen.getByRole('tab', { name: 'Loại thiết bị' }));
    expect(await screen.findByText('pixel_fault_pct')).toBeInTheDocument();
  });

  it('explains a disabled ITS module', async () => {
    vi.mocked(listItems).mockRejectedValue(new InventoryApiError(404, 'ITS module is disabled'));
    renderInventory();
    expect(await screen.findByText('Module ITS chưa bật')).toBeInTheDocument();
  });
});
