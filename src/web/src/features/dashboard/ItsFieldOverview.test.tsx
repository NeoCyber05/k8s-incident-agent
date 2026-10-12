import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { forecastState, topologyFixture } from '../livemap/fixtures';
import type { ItsCorridor } from '../livemap/types';
import { ItsFieldOverview } from './ItsFieldOverview';

const corridors: ItsCorridor[] = [
  { id: 'truong-chinh', name: 'Trường Chinh', sites: ['nga-tu-so', 'nga-tu-vong'] },
];

function renderOverview(props: Partial<React.ComponentProps<typeof ItsFieldOverview>> = {}) {
  const onSelectCorridor = vi.fn();
  render(
    <MemoryRouter>
      <ItsFieldOverview
        topology={topologyFixture}
        state={forecastState}
        corridors={corridors}
        corridorId=""
        onSelectCorridor={onSelectCorridor}
        {...props}
      />
    </MemoryRouter>,
  );
  return { onSelectCorridor };
}

describe('ItsFieldOverview', () => {
  it('shows the health strip with average score', () => {
    renderOverview();
    const strip = screen.getByRole('list', { name: 'Trạng thái thiết bị' });
    expect(within(strip).getByText('Mất kết nối').parentElement).toHaveTextContent('4');
    expect(within(strip).getByText('Suy giảm').parentElement).toHaveTextContent('2');
    expect(screen.getByLabelText('Điểm sức khỏe trung bình')).toHaveTextContent('69');
  });

  it('groups by device type', () => {
    renderOverview();
    const types = screen.getByRole('region', { name: 'Theo loại thiết bị' });
    expect(within(types).getByText('Camera')).toBeInTheDocument();
    expect(within(types).getByText('0/3')).toBeInTheDocument();
  });

  it('lists corridors and selects one on click', () => {
    const { onSelectCorridor } = renderOverview();
    const area = screen.getByRole('region', { name: 'Theo tuyến' });
    fireEvent.click(within(area).getByRole('button', { name: /Trường Chinh/ }));
    expect(onSelectCorridor).toHaveBeenCalledWith('truong-chinh');
  });

  it('switches the area block to sites when a corridor is selected', () => {
    renderOverview({ corridorId: 'truong-chinh' });
    const area = screen.getByRole('region', { name: 'Theo site' });
    expect(within(area).getByText('Ngã Tư Sở')).toBeInTheDocument();
  });

  it('shows forecasts soonest first with ETA', () => {
    renderOverview();
    const items = within(screen.getByRole('region', { name: 'Dự báo sự cố' })).getAllByRole('listitem');
    expect(items[0]).toHaveTextContent('CB-02');
    expect(items[0]).toHaveTextContent('Quá nhiệt');
    expect(items[0]).toHaveTextContent('~3 phút');
  });

  it('links attention items to the map', () => {
    renderOverview();
    const attention = screen.getByRole('region', { name: 'Thiết bị cần chú ý' });
    expect(within(attention).getByRole('link', { name: /CB-01/ })).toHaveAttribute('href', '/map?node=CB-01');
  });

  it('shows empty copy when nothing needs attention', () => {
    renderOverview({ state: { observed_at: '2026-09-28T08:00:05Z', available: true, nodes: {} }, topology: topologyFixture.filter((n) => n.kind !== 'device' && n.kind !== 'cabinet') });
    expect(screen.getByText('Chưa có dự báo bất thường.')).toBeInTheDocument();
    expect(screen.getByText('Tất cả thiết bị hoạt động bình thường.')).toBeInTheDocument();
  });

  it('reports missing field telemetry', () => {
    renderOverview({ state: { observed_at: '2026-09-28T08:00:05Z', available: false, nodes: {} } });
    expect(screen.getByRole('status')).toHaveTextContent('Chưa có telemetry hiện trường');
  });
});
