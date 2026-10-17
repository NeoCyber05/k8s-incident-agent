import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Activity, ArrowUpRight, Database, Gauge, Network, Timer } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { DashboardOverviewResponse } from '../../api/types';
import { PeekPanel } from '../../components/PeekPanel';
import { StatePanel } from '../../components/StatePanel';
import { fetchTelemetryQueryRange } from './api';
import { MetricTimeSeriesChart } from './MetricTimeSeriesChart';

const SIGNALS = [
  { key: 'request_rate_rps', label: 'Lưu lượng', unit: 'req/s', icon: Activity,
    query: 'sum(rate(http_requests_total[1m]))' },
  { key: 'p95_latency_ms', label: 'Độ trễ p95', unit: 'ms', icon: Timer,
    query: 'histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket[1m]))) * 1000' },
  { key: 'error_rate_percent', label: 'Tỷ lệ lỗi', unit: '%', icon: Gauge,
    query: '100 * sum(rate(http_requests_total{status=~"5.."}[1m])) / sum(rate(http_requests_total[1m]))' },
  { key: 'resident_memory_mb', label: 'Bộ nhớ tiến trình', unit: 'MB', icon: Database,
    query: 'sum(process_resident_memory_bytes) / 1024 / 1024' },
] as const;

const TRENDS = [
  { key: 'device_availability', label: 'Thiết bị trực tuyến', unit: '%', query: '100 * avg(its_device_up)' },
  ...SIGNALS,
] as const;

export function DashboardSignals({ data, pending, failed, timeRangeMinutes, refreshInterval, onRetry }: {
  data?: DashboardOverviewResponse;
  pending: boolean;
  failed: boolean;
  timeRangeMinutes: number;
  refreshInterval: number;
  onRetry: () => void;
}) {
  const [selection, setSelection] = useState<string | null>(null);
  const [trendKey, setTrendKey] = useState<(typeof TRENDS)[number]['key']>('device_availability');
  const trend = TRENDS.find(item => item.key === trendKey)!;
  const signal = SIGNALS.find(item => item.key === selection);
  const history = useQuery({
    queryKey: ['dashboard', 'signal', signal?.key, timeRangeMinutes],
    queryFn: () => {
      const end = Math.floor(Date.now() / 1000);
      return fetchTelemetryQueryRange({ query: signal!.query, start: end - timeRangeMinutes * 60, end,
        step: timeRangeMinutes <= 15 ? '10s' : timeRangeMinutes <= 60 ? '30s' : '1m' });
    },
    enabled: Boolean(signal),
    refetchInterval: refreshInterval || false,
  });
  const available = !pending && !failed && data;
  const title = signal?.label ?? 'Endpoint Prometheus';
  const trendHistory = useQuery({
    queryKey: ['dashboard', 'signal', trend.key, timeRangeMinutes],
    queryFn: () => {
      const end = Math.floor(Date.now() / 1000);
      return fetchTelemetryQueryRange({ query: trend.query, start: end - timeRangeMinutes * 60, end,
        step: timeRangeMinutes <= 15 ? '10s' : timeRangeMinutes <= 60 ? '30s' : '1m' });
    },
    refetchInterval: refreshInterval || false,
  });
  const targetCounts = { up: 0, down: 0, unknown: 0 };
  if (available) data.targets.items.forEach(target => {
    const health = target.health.toLowerCase();
    targetCounts[health === 'up' ? 'up' : health === 'down' ? 'down' : 'unknown']++;
  });
  const total = targetCounts.up + targetCounts.down + targetCounts.unknown;
  const upPercent = total > 0 ? Math.round(targetCounts.up / total * 100) : null;

  return <>
    <section className="dashboard-signals" aria-label="Chỉ số vận hành">
      {SIGNALS.map(({ key, label, unit, icon: Icon }) => {
        const value = available ? data.golden_signals[key] : null;
        return <button type="button" className="dashboard-signal" key={key} onClick={() => setSelection(key)}
          aria-label={`Xem biểu đồ ${label}`} aria-expanded={selection === key}>
          <span className="dashboard-signal-label"><Icon size={15} />{label}<ArrowUpRight size={14} /></span>
          <span className="dashboard-signal-value">{pending ? 'Đang tải…' : value != null && Number.isFinite(value)
            ? <>{value.toLocaleString('vi-VN', { maximumFractionDigits: 2 })}<small>{unit}</small></> : <small>Chưa có dữ liệu</small>}</span>
          <span className="dashboard-signal-foot">Xem chi tiết <ArrowUpRight size={11} /></span>
        </button>;
      })}
    </section>

    <div className="dashboard-analytics-grid">
      <section className="dash-panel dashboard-trends" aria-label="Chỉ số theo thời gian">
        <header className="dash-panel-head"><h2>Chỉ số theo thời gian</h2>
          <span className="dashboard-window">{timeRangeMinutes < 60 ? `${timeRangeMinutes} phút` : `${timeRangeMinutes / 60} giờ`} gần nhất</span>
        </header>
        <div className="dashboard-trend-tabs" aria-label="Chọn chỉ số biểu đồ">
          {TRENDS.map(item => <button type="button" key={item.key} aria-pressed={trendKey === item.key}
            onClick={() => setTrendKey(item.key)}>{item.label}</button>)}
        </div>
        {trendKey === 'device_availability' && <p className="dashboard-chart-caption">Tỷ lệ thiết bị ITS trực tuyến trong số thiết bị có dữ liệu giám sát.</p>}
        {trendHistory.isPending ? <StatePanel state="loading" title="Đang tải diễn biến chỉ số" /> : trendHistory.isError ?
          <StatePanel state="error" title="Không tải được diễn biến chỉ số" description={trendHistory.error.message}
            action={<button type="button" className="button" onClick={() => trendHistory.refetch()}>Thử lại diễn biến</button>} /> :
          <MetricTimeSeriesChart series={trendHistory.data?.result ?? []} unit={trend.unit} title={trend.label} height={230} />}
      </section>

      <section className="dash-panel dashboard-coverage" aria-label="Trạng thái endpoint Prometheus">
        <header className="dash-panel-head"><div><span className="dashboard-section-kicker">Prometheus</span><h2>Trạng thái endpoint</h2></div>
          <button type="button" className="dashboard-text-button" aria-label="Xem endpoint Prometheus" onClick={() => setSelection('sources')}><ArrowUpRight size={16} /></button>
        </header>
        <p className="dashboard-chart-caption">Theo kết quả scrape gần nhất của Prometheus.</p>
        <div className="dashboard-donut-wrap">
          <svg viewBox="0 0 160 160" className="dashboard-donut" role="img" aria-label={available && total > 0 ? `${targetCounts.up} UP, ${targetCounts.down} DOWN, ${targetCounts.unknown} UNKNOWN` : 'Chưa có dữ liệu endpoint'}>
            <circle cx="80" cy="80" r="65" className="dashboard-donut-track" />
            {available && total > 0 && (['up', 'down', 'unknown'] as const).map((health, index, keys) => <circle key={health} cx="80" cy="80" r="65" pathLength="100"
              className="dashboard-donut-segment" data-health={health} strokeDasharray={`${targetCounts[health] / total * 100} 100`}
              strokeDashoffset={-keys.slice(0, index).reduce((sum, key) => sum + targetCounts[key] / total * 100, 0)} />)}
          </svg>
          <div className="dashboard-donut-center"><strong>{pending ? '…' : upPercent == null ? 'N/A' : `${upPercent}%`}</strong><span>endpoint UP</span></div>
        </div>
        <ul className="dashboard-coverage-legend">
          {([['up', 'UP'], ['down', 'DOWN'], ['unknown', 'UNKNOWN']] as const).map(([key, label]) =>
            <li key={key} data-health={key}><span>{label}</span><strong>{available ? targetCounts[key] : 'Chưa có'}</strong></li>)}
        </ul>
        <button type="button" className="dashboard-coverage-detail" onClick={() => setSelection('sources')}>Xem {available ? total : ''} endpoint <ArrowUpRight size={13} /></button>
      </section>
    </div>

    <PeekPanel open={selection !== null} onClose={() => setSelection(null)} title={title} eyebrow="Tổng quan vận hành"
      ariaLabel={`Chi tiết ${title}`} focusKey={selection ?? ''} scrollKey={selection ?? ''}>
      {!available ? <StatePanel state={pending ? 'loading' : 'unavailable'} title={pending ? 'Đang tải dữ liệu' : 'Chưa lấy được dữ liệu tổng quan'}
        action={<button className="button" onClick={onRetry}>Thử lại</button>} /> : signal ? <>
        <div className="dashboard-detail-value"><span>Giá trị tại thời điểm tổng quan</span>
          <strong>{data.golden_signals[signal.key]?.toLocaleString('vi-VN', { maximumFractionDigits: 2 }) ?? 'Chưa có dữ liệu'} <small>{signal.unit}</small></strong>
          <time dateTime={data.timestamp}>{new Date(data.timestamp).toLocaleString('vi-VN')}</time>
        </div>
        <p className="dashboard-detail-caption">Biểu đồ {timeRangeMinutes} phút gần nhất · truy vấn trực tiếp nguồn metrics</p>
        {history.isPending ? <StatePanel state="loading" title="Đang tải biểu đồ" /> : history.isError ?
          <StatePanel state="error" title="Không tải được biểu đồ" description={history.error.message}
            action={<button className="button" onClick={() => history.refetch()}>Thử lại biểu đồ</button>} /> :
          <MetricTimeSeriesChart series={history.data?.result ?? []} unit={signal.unit} title={signal.label} height={240} />}
        <details className="dashboard-query-detail"><summary>Biểu thức truy vấn</summary><code>{signal.query}</code></details>
      </> : <>
        <h3>Endpoint metrics</h3>
        {data.targets.items.length === 0 ? <p className="muted">Chưa có endpoint giám sát.</p> : <ul className="dashboard-target-list">
          {data.targets.items.map(target => <li key={`${target.job}/${target.instance}`}>
            <div><strong>{target.job}</strong><span className="dashboard-target-status" data-state={target.health.toLowerCase()}>{target.health.toUpperCase()}</span></div>
            <code>{target.instance}</code><small>Scrape gần nhất: {target.last_scrape ? new Date(target.last_scrape).toLocaleString('vi-VN') : 'Chưa có'} · {target.last_duration_ms.toLocaleString('vi-VN')} ms</small>
          </li>)}
        </ul>}
        <Link className="button" to="/cloud-topology"><Network size={15} />Mở sơ đồ dịch vụ<ArrowUpRight size={14} /></Link>
      </>}
    </PeekPanel>
  </>;
}
