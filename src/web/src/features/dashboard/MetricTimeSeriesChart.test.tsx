import { render, screen } from '@testing-library/react';
import { describe, it, expect } from 'vitest';
import { MetricTimeSeriesChart } from './MetricTimeSeriesChart';
import type { MetricSeries } from '../../api/types';

describe('MetricTimeSeriesChart', () => {
  it('keeps a constant 100 percent series on a 0 to 100 percent axis', () => {
    const { container } = render(<MetricTimeSeriesChart series={[{ metric: {}, values: [[100, '100'], [110, '100']] }]} unit="%" />);
    const ticks = Array.from(container.querySelectorAll('.chart-grid-row text'), label => Number(label.textContent?.replace('%', '').trim()));
    expect(ticks).toEqual([0, 25, 50, 75, 100]);
    expect(container.querySelector('svg.metric-svg')).toHaveStyle({ height: '200px' });
  });

  it('recalculates the axis when the unit changes without changing samples', () => {
    const series: MetricSeries[] = [{ metric: {}, values: [[100, '100'], [110, '100']] }];
    const { container, rerender } = render(<MetricTimeSeriesChart series={series} unit="%" />);
    rerender(<MetricTimeSeriesChart series={series} unit="ms" />);
    const ticks = Array.from(container.querySelectorAll('.chart-grid-row text'), label => parseFloat(label.textContent ?? ''));
    expect(Math.max(...ticks)).toBeGreaterThan(100);
  });

  it('renders honest empty state when there are no metric samples in time range', () => {
    const emptySeries: MetricSeries[] = [];
    render(
      <MetricTimeSeriesChart
        series={emptySeries}
        title="Lưu lượng mạng"
        unit="req/s"
      />,
    );

    expect(screen.getByText('Chưa có mẫu trong khoảng thời gian này')).toBeInTheDocument();
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(document.querySelector('svg.metric-svg')).not.toBeInTheDocument();
  });

  it('renders honest empty state when series contains empty values array', () => {
    const emptyValuesSeries: MetricSeries[] = [
      {
        metric: { service: 'frontend' },
        values: [],
      },
    ];
    render(
      <MetricTimeSeriesChart
        series={emptyValuesSeries}
        title="Lỗi 5xx"
        unit="%"
      />,
    );

    expect(screen.getByText('Chưa có mẫu trong khoảng thời gian này')).toBeInTheDocument();
    expect(document.querySelector('svg.metric-svg')).not.toBeInTheDocument();
  });

  it('renders chart svg and displays numeric 0 when series contains zero-valued samples', () => {
    const zeroSeries: MetricSeries[] = [
      {
        metric: { service: 'frontend' },
        values: [
          [1725426000, '0'],
          [1725426030, '0'],
          [1725426060, '0'],
        ],
      },
    ];
    render(
      <MetricTimeSeriesChart
        series={zeroSeries}
        title="Tỷ lệ lỗi"
        unit="%"
      />,
    );

    expect(screen.queryByText('Chưa có mẫu trong khoảng thời gian này')).not.toBeInTheDocument();
    expect(document.querySelector('svg.metric-svg')).toBeInTheDocument();

    // Zero is a real observed value, not missing
    const zeroTexts = screen.getAllByText(/0 %/);
    expect(zeroTexts.length).toBeGreaterThan(0);
  });

  it('uses service names in the legend instead of full Prometheus labels', () => {
    const series: MetricSeries[] = [
      {
        metric: { __name__: 'app:http_requests:rate1m', application: 'hotel-reservation', namespace: 'test-hotel-reservation', service: 'frontend' },
        values: [[1725426000, '1']],
      },
      {
        metric: { application: 'hotel-reservation', destination_canonical_service: 'geo', telemetry_source: 'aiopslab-cluster' },
        values: [[1725426000, '2']],
      },
    ];

    render(<MetricTimeSeriesChart series={series} unit="req/s" />);

    expect(screen.getByText('frontend')).toBeInTheDocument();
    expect(screen.getByText('geo')).toBeInTheDocument();
    expect(screen.queryByText(/application="hotel-reservation"/)).not.toBeInTheDocument();
    expect(screen.getByText('frontend').closest('.legend-item')).toHaveAttribute('title', expect.stringContaining('application="hotel-reservation"'));
  });
});
