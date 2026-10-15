import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Activity, ArrowRight, ArrowUpRight, Database, Gauge, Network, Timer } from 'lucide-react';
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

export function DashboardSignals({ data, pending, failed, timeRangeMinutes, refreshInterval, showSignals, showSources, onLogs, onRetry }: {
  data?: DashboardOverviewResponse;
  pending: boolean;
  failed: boolean;
  timeRangeMinutes: number;
  refreshInterval: number;
  showSignals: boolean;
  showSources: boolean;
  onLogs: () => void;
  onRetry: () => void;
}) {
  const [selection, setSelection] = useState<string | null>(null);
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
  const title = signal?.label ?? 'Nguồn dữ liệu';

  return <>
    {showSignals && <section className="dashboard-signals" aria-label="Chỉ số vận hành">
      {SIGNALS.map(({ key, label, unit, icon: Icon }) => {
        const value = available ? data.golden_signals[key] : null;
        return <button type="button" className="dashboard-signal" key={key} onClick={() => setSelection(key)}
          aria-label={`Xem biểu đồ ${label}`} aria-expanded={selection === key}>
          <span className="dashboard-signal-label"><Icon size={15} />{label}<ArrowUpRight size={14} /></span>
          <span className="dashboard-signal-value">{pending ? 'Đang tải…' : value != null && Number.isFinite(value)
            ? <>{value.toLocaleString('vi-VN', { maximumFractionDigits: 2 })}<small>{unit}</small></> : <small>Chưa có dữ liệu</small>}</span>
          <span className="dashboard-signal-foot">Mở biểu đồ & chi tiết</span>
        </button>;
      })}
    </section>}

    {showSources && <section className="dash-panel dashboard-sources" aria-label="Luồng quan sát">
      <header className="dash-panel-head"><Network size={16} /><h2>Luồng quan sát</h2>
        <button type="button" className="dash-panel-link dashboard-text-button" onClick={() => setSelection('sources')}>Chi tiết nguồn <ArrowUpRight size={14} /></button>
      </header>
      <div className="dashboard-flow">
        <button type="button" className="dashboard-flow-node" onClick={() => setSelection('sources')}>
          <span className="dashboard-flow-icon"><Network size={21} /></span>
          <span><strong>Đích giám sát</strong><small>{available ? `${data.targets.up_count}/${data.targets.total_count} đích UP` : 'Chưa có dữ liệu'}</small></span>
          <span className="dashboard-source-state" data-state={available ? data.targets.total_count === 0 ? 'unknown' : data.targets.up_count === data.targets.total_count ? 'up' : 'down' : 'unknown'} />
        </button>
        <ArrowRight className="dashboard-flow-arrow" size={22} aria-hidden="true" />
        <button type="button" className="dashboard-flow-node" onClick={() => setSelection('request_rate_rps')}>
          <span className="dashboard-flow-icon"><Activity size={21} /></span>
          <span><strong>Metrics</strong><small>{available ? `${data.services.length} dịch vụ trong danh mục` : 'Chưa có dữ liệu'}</small></span>
          <ArrowUpRight size={14} />
        </button>
        <span className="dashboard-flow-divider" aria-hidden="true" />
        <button type="button" className="dashboard-flow-node" onClick={onLogs}>
          <span className="dashboard-flow-icon"><Database size={21} /></span>
          <span><strong>Nhật ký tập trung</strong><small>{available ? `${data.loki.stream_count} luồng · ${data.loki.status}` : 'Chưa có dữ liệu'}</small></span>
          <span className="dashboard-source-state" data-state={available ? data.loki.status.toUpperCase() === 'UP' ? 'up' : data.loki.status.toUpperCase() === 'DOWN' ? 'down' : 'unknown' : 'unknown'} />
        </button>
      </div>
      <p className="dashboard-flow-note">Nguồn thu thập và trạng thái hiện tại. Mở từng khối để xem chi tiết.</p>
    </section>}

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
        <h3>Đích thu thập metrics</h3>
        {data.targets.items.length === 0 ? <p className="muted">Chưa có đích giám sát.</p> : <ul className="dashboard-target-list">
          {data.targets.items.map(target => <li key={`${target.job}/${target.instance}`}>
            <div><strong>{target.job}</strong><span className="dashboard-target-status" data-state={target.health.toLowerCase()}>{target.health.toUpperCase()}</span></div>
            <code>{target.instance}</code><small>Lần thu thập: {target.last_scrape ? new Date(target.last_scrape).toLocaleString('vi-VN') : 'Chưa có'} · {target.last_duration_ms.toLocaleString('vi-VN')} ms</small>
          </li>)}
        </ul>}
        <Link className="button" to="/cloud-topology"><Network size={15} />Mở sơ đồ dịch vụ<ArrowUpRight size={14} /></Link>
      </>}
    </PeekPanel>
  </>;
}
