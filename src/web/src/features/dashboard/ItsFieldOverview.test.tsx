import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { forecastState, topologyFixture } from '../livemap/fixtures';
import { ItsFieldOverview } from './ItsFieldOverview';

function renderOverview(props: Partial<React.ComponentProps<typeof ItsFieldOverview>> = {}) {
  render(
    <MemoryRouter>
      <ItsFieldOverview
        topology={topologyFixture}
        state={forecastState}
        {...props}
      />
    </MemoryRouter>,
  );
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

  it('groups devices by intersection', () => {
    renderOverview();
    const area = screen.getByRole('region', { name: 'Theo nút giao' });
    expect(within(area).getByText('Ngã Tư Sở')).toBeInTheDocument();
    expect(within(area).getByText('Ngã Tư Vọng')).toBeInTheDocument();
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
    expect(screen.getByText('Chưa có thiết bị cần chú ý trong dữ liệu hiện tại.')).toBeInTheDocument();
  });

  it('reports missing field telemetry', () => {
    renderOverview({ state: { observed_at: '2026-09-28T08:00:05Z', available: false, nodes: {} } });
    expect(screen.getByRole('status')).toHaveTextContent('Chưa có telemetry hiện trường');
  });

  it('opens only the selected intersection with device metrics, reasons and map links', () => {
    renderOverview();
    const trigger = screen.getByRole('button', { name: 'Xem nút giao Ngã Tư Vọng' });
    trigger.focus();
    fireEvent.click(trigger);
    const detail = screen.getByRole('complementary', { name: 'Chi tiết nút giao Ngã Tư Vọng' });
    expect(within(detail).getByRole('link', { name: 'CAM-03' })).toHaveAttribute('href', '/map?node=CAM-03');
    expect(within(detail).queryByRole('link', { name: 'CAM-01' })).not.toBeInTheDocument();
    expect(within(detail).getByText('Quạt tản nhiệt ngừng quay')).toBeInTheDocument();
    expect(within(detail).getByText('its_cabinet_temperature_celsius')).toBeInTheDocument();
    expect(within(detail).getByRole('link', { name: 'Mở trên bản đồ ITS' })).toHaveAttribute('href', '/map?node=nga-tu-vong');
    fireEvent.click(within(detail).getByRole('button', { name: 'Đóng chi tiết' }));
    expect(trigger).toHaveFocus();
  });

  it('keeps missing device states unknown in the intersection detail', () => {
    renderOverview({ state: { ...forecastState, nodes: {} } });
    fireEvent.click(screen.getByRole('button', { name: 'Xem nút giao Ngã Tư Vọng' }));
    const detail = screen.getByRole('complementary', { name: 'Chi tiết nút giao Ngã Tư Vọng' });
    expect(within(detail).getAllByText('Chưa rõ')).toHaveLength(2);
    expect(within(detail).queryByText('Hoạt động')).not.toBeInTheDocument();
    expect(screen.queryByText('Tất cả thiết bị hoạt động bình thường.')).not.toBeInTheDocument();
  });
});
