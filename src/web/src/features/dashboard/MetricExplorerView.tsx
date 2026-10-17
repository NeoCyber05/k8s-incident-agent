import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Play, RotateCw, Terminal, SlidersHorizontal, Table } from 'lucide-react';
import { fetchTelemetryQueryRange } from './api';
import { MetricTimeSeriesChart } from './MetricTimeSeriesChart';

const PRESETS = [
  {
    name: 'Throughput (RPS)',
    query: 'sum by (service) (rate(http_requests_total[1m]))',
    unit: 'req/s',
  },
  {
    name: '5xx Error Rate',
    query: 'sum by (service) (rate(http_requests_total{status=~"5.."}[1m]))',
    unit: 'req/s',
  },
  {
    name: 'Latency p95 (ms)',
    query: 'histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket[1m]))) * 1000',
    unit: 'ms',
  },
  {
    name: 'Process Memory (MB)',
    query: 'process_resident_memory_bytes / 1024 / 1024',
    unit: 'MB',
  },
  {
    name: 'Scrape Duration (ms)',
    query: 'scrape_duration_seconds * 1000',
    unit: 'ms',
  },
];

interface MetricExplorerViewProps {
  timeRangeMinutes: number;
  refreshInterval?: number;
}

export const MetricExplorerView: React.FC<MetricExplorerViewProps> = ({
  timeRangeMinutes,
  refreshInterval = 15000,
}) => {
  const [activeQuery, setActiveQuery] = useState(PRESETS[0].query);
  const [currentUnit, setCurrentUnit] = useState(PRESETS[0].unit);
  const [submittedQuery, setSubmittedQuery] = useState(PRESETS[0].query);

  const step = timeRangeMinutes <= 15 ? '10s' : timeRangeMinutes <= 60 ? '30s' : '1m';

  const { data, isLoading, isFetching, isError, error, refetch } = useQuery({
    queryKey: ['telemetry', 'explorer', submittedQuery, timeRangeMinutes],
    queryFn: () => {
      const nowSec = Math.floor(Date.now() / 1000);
      return fetchTelemetryQueryRange({
        query: submittedQuery,
        start: nowSec - timeRangeMinutes * 60,
        end: nowSec,
        step,
      });
    },
    enabled: !!submittedQuery,
    refetchInterval: refreshInterval || false,
  });

  const handleRunQuery = (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (activeQuery.trim()) {
      setSubmittedQuery(activeQuery.trim());
    }
  };

  const handleSelectPreset = (preset: typeof PRESETS[0]) => {
    setActiveQuery(preset.query);
    setCurrentUnit(preset.unit);
    setSubmittedQuery(preset.query);
  };

  return (
    <section className="metric-explorer-panel" aria-label="Khám phá chỉ số">
      <div className="section-title-row">
        <div>
          <h3>Khám phá chỉ số</h3>
        </div>
        <button
          type="button"
          className="button button-ghost"
          onClick={() => refetch()}
          disabled={isFetching}
        >
          <RotateCw size={13} className={isFetching ? 'is-spinning' : ''} />
          <span>Làm mới</span>
        </button>
      </div>

      <div className="explorer-controls">
        <div className="preset-strip">
          <span className="preset-label">
            <SlidersHorizontal size={12} /> Mẫu:
          </span>
          {PRESETS.map((p) => (
            <button
              key={p.name}
              type="button"
              className={`preset-btn ${submittedQuery === p.query ? 'is-active' : ''}`}
              onClick={() => handleSelectPreset(p)}
            >
              {p.name}
            </button>
          ))}
        </div>

        <form onSubmit={handleRunQuery} className="promql-input-bar">
          <div className="promql-field-wrapper">
            <Terminal size={14} className="promql-icon" />
            <input
              aria-label="Biểu thức truy vấn metrics"
              type="text"
              value={activeQuery}
              onChange={(e) => setActiveQuery(e.target.value)}
              placeholder="Nhập biểu thức truy vấn (ví dụ: sum(rate(http_requests_total[1m])))"
              className="promql-input mono"
            />
          </div>
          <button type="submit" className="button button-primary" disabled={isLoading}>
            <Play size={13} />
            <span>Chạy truy vấn</span>
          </button>
        </form>
      </div>

      <div className="explorer-chart-container">
        {isLoading ? <p role="status">Đang tải chỉ số…</p> : isError ? <p role="alert">Không truy vấn được chỉ số. {error.message} <button type="button" className="dashboard-inline-action" onClick={() => refetch()}>Thử lại</button></p> :
        <MetricTimeSeriesChart
          series={data?.result || []}
          title={`Kết quả: ${submittedQuery}`}
          unit={currentUnit}
          height={260}
          className="explorer-chart"
        />}
      </div>

      {!isError && data?.result && data.result.length > 0 && (
        <div className="explorer-table-card">
          <div className="explorer-table-header">
            <Table size={13} />
            <strong>Chi tiết chuỗi số liệu trả về ({data.result.length} series)</strong>
          </div>
          <div className="table-scroll explorer-table-scroll">
            <table className="incident-table explorer-data-table">
              <thead>
                <tr>
                  <th>Metric Labels</th>
                  <th>Giá trị mới nhất</th>
                  <th>Số mẫu (Samples)</th>
                </tr>
              </thead>
              <tbody>
                {data.result.map((s, idx) => {
                  const lastVal = s.values && s.values.length > 0 ? s.values[s.values.length - 1][1] : '0';
                  return (
                    <tr key={idx}>
                      <td className="mono explorer-metric-labels">
                        {Object.entries(s.metric).map(([k, v]) => (
                          <span key={k} className="metric-tag">
                            {k}=<b>"{v}"</b>
                          </span>
                        ))}
                      </td>
                      <td className="mono font-semibold">{parseFloat(lastVal).toFixed(3)} {currentUnit}</td>
                      <td className="mono subtle">{s.values?.length || 0} points</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
};
