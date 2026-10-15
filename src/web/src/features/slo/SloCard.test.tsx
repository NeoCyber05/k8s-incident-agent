import { expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { SloCard } from './SloCard';
import { sloFixture } from './fixtures';
import type { ApplicationSlo } from './types';

const renderCard = (slo: ApplicationSlo = sloFixture) => render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><SloCard slo={slo} /></MemoryRouter>);

it('shows measurement scope, attainment, budget and burn per objective', () => {
  renderCard();
  const card = screen.getByRole('article', { name: 'Hotel Reservation' });
  expect(within(card).getByText('Gateway đo lường: frontend')).toBeVisible();
  expect(within(card).getByText('≥ 99% thành công trung bình')).toBeVisible();
  expect(within(card).getByText('95% số phút P95 ≤ 300 ms')).toBeVisible();
  expect(within(card).getByText('99.5%')).toBeVisible();
  expect(within(card).getByRole('progressbar', { name: 'Ngân sách lỗi Khả dụng' })).toHaveAttribute('aria-valuenow', '50');
  expect(within(card).getByText('3×')).toHaveAttribute('data-hot', 'true');
  expect(within(card).getByRole('img', { name: 'Khả dụng 1 giờ gần nhất' })).toBeInTheDocument();
  expect(within(card).getByRole('link', { name: 'Xem dịch vụ' })).toHaveAttribute('href', '/cloud-topology?application_id=hotel-reservation');
});

it('keeps the missing objective visible even when the application state is known', () => {
  renderCard({ ...sloFixture, state: 'met', reason: 'Thiếu dữ liệu độ trễ', objectives: [{
    ...sloFixture.objectives[1], state: 'no_data', attained: null, budget_remaining: NaN,
    burn_rate_short: Infinity, burn_rate_long: null, series: [],
  }] });
  expect(screen.getByText('Đạt mục tiêu')).toBeVisible();
  expect(screen.getByText('Chưa có dữ liệu')).toBeVisible();
  expect(screen.getByText('Thiếu dữ liệu độ trễ')).toBeVisible();
  const budget = screen.getByRole('progressbar', { name: 'Ngân sách lỗi Độ trễ P95' });
  expect(budget).not.toHaveAttribute('aria-valuenow');
  expect(budget).toHaveAttribute('aria-valuetext', 'Chưa có dữ liệu');
  expect(screen.getAllByText('—')).toHaveLength(4);
  expect(screen.getByText('Chưa có lịch sử 1 giờ')).toBeVisible();
});

it('explains application no-data and encodes the topology application scope', () => {
  renderCard({ ...sloFixture, application_id: 'hotel & spa/one', service_name: null, state: 'no_data', reason: 'Không truy vấn được Prometheus', objectives: [] });
  expect(screen.getByText('Chưa có dữ liệu')).toBeVisible();
  expect(screen.getByText('Không truy vấn được Prometheus')).toBeVisible();
  expect(screen.queryByText(/Gateway đo lường/)).not.toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Xem dịch vụ' })).toHaveAttribute('href', '/cloud-topology?application_id=hotel+%26+spa%2Fone');
});

it('keeps the full hour positions and breaks history at missing slots', () => {
  const series = [1, 2, null, 3, 4, null, null, null, null, null, null, 5, 6];
  renderCard({ ...sloFixture, objectives: [{ ...sloFixture.objectives[0], series }] });
  const history = screen.getByRole('img', { name: 'Khả dụng 1 giờ gần nhất' });
  const lines = history.querySelectorAll('polyline');
  expect(lines).toHaveLength(3);
  expect(lines[0].getAttribute('points')?.split(' ').map(p => p.split(',')[0])).toEqual(['2.0', '9.7']);
  expect(lines[2].getAttribute('points')?.split(' ').map(p => p.split(',')[0])).toEqual(['86.3', '94.0']);
});

it('keeps sparse finite observations as points rather than inventing a trend', () => {
  renderCard({ ...sloFixture, objectives: [{ ...sloFixture.objectives[0], series: [1, null, 2] }] });
  const history = screen.getByRole('img', { name: 'Khả dụng 1 giờ gần nhất' });
  expect(history.querySelectorAll('polyline')).toHaveLength(0);
  expect(history.querySelectorAll('circle')).toHaveLength(2);
});
