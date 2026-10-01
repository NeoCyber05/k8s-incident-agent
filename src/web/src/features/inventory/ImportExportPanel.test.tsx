import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ImportExportPanel } from './ImportExportPanel';
import { importInventoryYaml } from './api';

vi.mock('./api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api')>()),
  importInventoryYaml: vi.fn(),
  exportInventoryYaml: vi.fn().mockResolvedValue('sites: {}\n'),
}));

const none = { created: [], updated: [], deleted: [] };
const changes = {
  'device-types': none, sites: none, uplinks: none, cabinets: none, switches: none,
  devices: { created: ['CAM-10'], updated: ['CAM-01'], deleted: [] },
};

describe('ImportExportPanel', () => {
  it('previews a dry run before applying', async () => {
    vi.mocked(importInventoryYaml)
      .mockResolvedValueOnce({ revision: 4, applied: false, changes })
      .mockResolvedValueOnce({ revision: 5, applied: true, changes });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ImportExportPanel canEdit />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Nhập YAML' }));
    const file = new File(['devices:\n  CAM-10: {type: camera}\n'], 'inv.yaml', { type: 'application/yaml' });
    fireEvent.change(screen.getByLabelText('Tệp YAML'), { target: { files: [file] } });

    expect(await screen.findByText(/\+1 ~1 −0/)).toBeInTheDocument();
    expect(importInventoryYaml).toHaveBeenLastCalledWith(expect.stringContaining('CAM-10'), 'merge', true);

    fireEvent.click(screen.getByRole('button', { name: 'Áp dụng' }));
    await waitFor(() => expect(importInventoryYaml).toHaveBeenLastCalledWith(expect.any(String), 'merge', false));
    expect(await screen.findByText(/Đã áp dụng · revision 5/)).toBeInTheDocument();
  });

  it('clears the file input so the same file can be picked again', async () => {
    vi.mocked(importInventoryYaml).mockResolvedValue({ revision: 4, applied: false, changes });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ImportExportPanel canEdit />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Nhập YAML' }));
    const input = screen.getByLabelText('Tệp YAML') as HTMLInputElement;
    const clear = vi.spyOn(input, 'value', 'set');
    const file = new File(['devices: {}\n'], 'inv.yaml', { type: 'application/yaml' });
    fireEvent.change(input, { target: { files: [file] } });

    await screen.findByText(/\+1 ~1 −0/);
    expect(clear).toHaveBeenCalledWith('');
  });

  it('hides import without a token but keeps export', () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ImportExportPanel canEdit={false} />
      </QueryClientProvider>,
    );
    expect(screen.getByRole('button', { name: 'Xuất YAML' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Nhập YAML' })).not.toBeInTheDocument();
  });
});
