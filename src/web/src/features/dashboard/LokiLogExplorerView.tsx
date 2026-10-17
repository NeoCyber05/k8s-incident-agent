import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Filter, RotateCw } from 'lucide-react';
import { StatePanel } from '../../components/StatePanel';
import { PeekPanel } from '../../components/PeekPanel';
import type { TelemetryLogEntry } from '../../api/types';
import { fetchTelemetryLogs } from './api';

interface LokiLogExplorerViewProps {
  activeServices?: string[];
  refreshInterval?: number;
  timeRangeMinutes?: number;
}

export const LokiLogExplorerView: React.FC<LokiLogExplorerViewProps> = ({
  activeServices = [],
  refreshInterval = 10000,
  timeRangeMinutes = 15,
}) => {
  const [selectedService, setSelectedService] = useState<string>('all');
  const [searchFilter, setSearchFilter] = useState<string>('');
  const [logLimit, setLogLimit] = useState<number>(50);
  const [selectedLog, setSelectedLog] = useState<TelemetryLogEntry | null>(null);

  const logqlQuery =
    selectedService === 'all'
      ? '{service=~".+"}'
      : `{service=${JSON.stringify(selectedService)}}`;

  const { data, isLoading, isFetching, isError, error, refetch } = useQuery({
    queryKey: ['telemetry', 'logs', logqlQuery, logLimit, timeRangeMinutes],
    queryFn: () => {
      const end = Date.now() * 1e6;
      return fetchTelemetryLogs({ query: logqlQuery, limit: logLimit, start: end - timeRangeMinutes * 60 * 1e9, end });
    },
    refetchInterval: refreshInterval || false,
  });

  const rawLogs = data?.items || [];
  const filteredLogs = rawLogs.filter((item) => {
    if (!searchFilter.trim()) return true;
    const term = searchFilter.toLowerCase();
    return (
      item.line.toLowerCase().includes(term) ||
      JSON.stringify(item.stream).toLowerCase().includes(term)
    );
  });

  const errorCount = rawLogs.filter(
    (l) => l.line.toLowerCase().includes('error') || l.stream.level === 'error',
  ).length;
  const warnCount = rawLogs.filter(
    (l) => l.line.toLowerCase().includes('warn') || l.stream.level === 'warn',
  ).length;
  const infoCount = rawLogs.filter(
    (l) => l.line.toLowerCase().includes('info') || l.stream.level === 'info',
  ).length;

  return (
    <section className="loki-explorer-panel" aria-label="Nhật ký hệ thống">
      <div className="section-title-row">
        <div>
          <h3>Nhật ký hệ thống</h3>
        </div>
      </div>

      <div className="log-stats-bar">
        <div className="log-stat-card">
          <span className="log-stat-label">Tổng số dòng</span>
          <strong>{isLoading || isError ? 'Chưa có dữ liệu' : rawLogs.length}</strong>
        </div>
        <div className="log-stat-card">
          <span className="log-stat-label text-danger">ERROR</span>
          <strong className="text-danger">{isLoading || isError ? 'Chưa có dữ liệu' : errorCount}</strong>
        </div>
        <div className="log-stat-card">
          <span className="log-stat-label text-warning">WARN</span>
          <strong className="text-warning">{isLoading || isError ? 'Chưa có dữ liệu' : warnCount}</strong>
        </div>
        <div className="log-stat-card">
          <span className="log-stat-label">INFO</span>
          <strong>{isLoading || isError ? 'Chưa có dữ liệu' : infoCount}</strong>
        </div>
      </div>

      <div className="loki-toolbar">
        <div className="loki-filter-group">
          <label htmlFor="service-select" className="filter-label">
            Dịch vụ
          </label>
          <select
            id="service-select"
            className="select"
            value={selectedService}
            onChange={(e) => setSelectedService(e.target.value)}
          >
            <option value="all">Mọi dịch vụ ({activeServices.length})</option>
            {activeServices.map((svc) => (
              <option key={svc} value={svc}>
                {svc}
              </option>
            ))}
          </select>
        </div>

        <div className="loki-search-field">
          <Filter size={13} className="search-icon" />
          <input
            aria-label="Lọc nhật ký"
            type="search"
            placeholder="Lọc dòng log (ví dụ: error, timeout, 500)…"
            value={searchFilter}
            onChange={(e) => setSearchFilter(e.target.value)}
            className="search-input"
          />
        </div>

        <div className="loki-filter-group">
          <label htmlFor="limit-select" className="filter-label">
            Giới hạn
          </label>
          <select
            id="limit-select"
            className="select"
            value={logLimit}
            onChange={(e) => setLogLimit(Number(e.target.value))}
          >
            <option value={25}>25 dòng</option>
            <option value={50}>50 dòng</option>
            <option value={100}>100 dòng</option>
            <option value={200}>200 dòng</option>
          </select>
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

      <div className="loki-terminal-window">
        <div className="terminal-header">
          <span className="terminal-title mono">Truy vấn: {logqlQuery}</span>
          <span className="terminal-count subtle">
            Hiển thị {filteredLogs.length} / {rawLogs.length} dòng
          </span>
        </div>

        <div className="terminal-body">
          {isLoading ? (
            <StatePanel
              state="loading"
              title="Đang nạp nhật ký"
              description="Đang nạp luồng nhật ký."
            />
          ) : isError ? (
            <StatePanel
              state="error"
              title="Không truy vấn được nhật ký"
              description={(error as Error).message}
              action={
                <button type="button" className="button" onClick={() => refetch()}>
                  Thử lại
                </button>
              }
            />
          ) : filteredLogs.length === 0 ? (
            <StatePanel
              state="empty"
              title="Không có quan sát log"
              description="Không tìm thấy bản ghi phù hợp với bộ lọc. Đây không phải giá trị 0 giả."
            />
          ) : (
            filteredLogs.map((item, idx) => {
              const lineLower = item.line.toLowerCase();
              const isErr = lineLower.includes('error') || item.stream.level === 'error';
              const isWarn = lineLower.includes('warn') || item.stream.level === 'warn';
              const tsDate = new Date(Number(item.timestamp.slice(0, 13)));
              const timeStr = tsDate.toLocaleTimeString([], {
                hour: '2-digit',
                minute: '2-digit',
                second: '2-digit',
              });

              return (
                <button
                  type="button"
                  key={idx}
                  onClick={() => setSelectedLog(item)}
                  aria-label={`Mở bản ghi ${timeStr}: ${item.line}`}
                  className={`log-line-entry ${
                    isErr ? 'log-level-error' : isWarn ? 'log-level-warn' : 'log-level-info'
                  }`}
                >
                  <span className="log-ts mono">{timeStr}</span>
                  <span className="log-svc-tag mono">
                    {item.stream.service || item.stream.container || 'svc'}
                  </span>
                  <span className="log-msg mono">{item.line}</span>
                </button>
              );
            })
          )}
        </div>
      </div>
      <PeekPanel open={selectedLog !== null} onClose={() => setSelectedLog(null)} title="Chi tiết bản ghi" eyebrow="Nhật ký hệ thống"
        ariaLabel="Chi tiết bản ghi nhật ký" focusKey={selectedLog?.timestamp} scrollKey={selectedLog?.timestamp}>
        {selectedLog && <>
          <p className="dashboard-detail-caption">{new Date(Number(selectedLog.timestamp.slice(0, 13))).toLocaleString('vi-VN')}</p>
          <pre className="dashboard-log-detail">{selectedLog.line}</pre>
          <h3>Nhãn nguồn</h3>
          <dl className="dashboard-log-labels">{Object.entries(selectedLog.stream).map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
        </>}
      </PeekPanel>
    </section>
  );
};
