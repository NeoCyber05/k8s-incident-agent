import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { Activity, AlertTriangle, Clock, Cpu, Zap } from 'lucide-react';
import { StatePanel } from '../../components/StatePanel';
import { fetchCanonicalSignalRange } from './api';
import { MetricTimeSeriesChart } from './MetricTimeSeriesChart';
import { GoldenSignals } from '../../api/types';

interface GoldenSignalsPanelProps {
  currentSignals?: GoldenSignals;
  timeRangeMinutes: number;
  applicationId: string;
  sourceId: string;
  refreshInterval?: number;
}

function formatSignal(value: number | null | undefined, digits: number): string | null {
  if (value == null || Number.isNaN(value)) return null;
  return value.toFixed(digits);
}

export const GoldenSignalsPanel: React.FC<GoldenSignalsPanelProps> = ({
  currentSignals,
  timeRangeMinutes,
  applicationId,
  sourceId,
  refreshInterval = 10000,
}) => {
  const nowSec = Math.floor(Date.now() / 1000);
  const startSec = nowSec - timeRangeMinutes * 60;
  const step = timeRangeMinutes <= 15 ? '10s' : timeRangeMinutes <= 60 ? '30s' : '1m';

  const throughputQuery = useQuery({
    queryKey: ['telemetry', 'throughput', applicationId, sourceId, timeRangeMinutes],
    queryFn: () =>
      fetchCanonicalSignalRange({
        signal: 'traffic',
        applicationId,
        sourceId,
        start: startSec,
        end: nowSec,
        step,
      }),
    refetchInterval: refreshInterval || false,
  });

  const errorRateQuery = useQuery({
    queryKey: ['telemetry', 'error_rate', applicationId, sourceId, timeRangeMinutes],
    queryFn: () =>
      fetchCanonicalSignalRange({
        signal: 'errors',
        applicationId,
        sourceId,
        start: startSec,
        end: nowSec,
        step,
      }),
    refetchInterval: refreshInterval || false,
  });

  const latencyQuery = useQuery({
    queryKey: ['telemetry', 'latency', applicationId, sourceId, timeRangeMinutes],
    queryFn: () =>
      fetchCanonicalSignalRange({
        signal: 'latency_p95',
        applicationId,
        sourceId,
        start: startSec,
        end: nowSec,
        step,
      }),
    refetchInterval: refreshInterval || false,
  });

  const memoryQuery = useQuery({
    queryKey: ['telemetry', 'saturation', applicationId, sourceId, timeRangeMinutes],
    queryFn: () =>
      fetchCanonicalSignalRange({
        signal: 'saturation',
        applicationId,
        sourceId,
        start: startSec,
        end: nowSec,
        step,
      }),
    refetchInterval: refreshInterval || false,
  });

  const traffic = formatSignal(currentSignals?.request_rate_rps, 2);
  const errors = formatSignal(currentSignals?.error_rate_percent, 2);
  const latency = formatSignal(currentSignals?.p95_latency_ms, 1);
  const saturation = formatSignal(currentSignals?.cpu_cores_total, 4);
  const hasCurrentSignals = Boolean(currentSignals && [
    currentSignals.request_rate_rps,
    currentSignals.error_rate_percent,
    currentSignals.p95_latency_ms,
    currentSignals.cpu_cores_total,
  ].some((value) => value != null));
  const rangeFailed =
    throughputQuery.isError || errorRateQuery.isError || latencyQuery.isError || memoryQuery.isError;

  return (
    <section className="golden-signals-workspace" aria-label="Số liệu hệ thống">
      <div className="section-title-row">
        <div>
          <h3>Số liệu hệ thống</h3>
          <p className="subtle">Lưu lượng, lỗi, độ trễ và bão hòa. Giá trị 0 là quan sát thật, không phải chỗ trống.</p>
        </div>
        <div className="telemetry-badge-pill">
          <Activity size={13} />
          <span>Prometheus</span>
        </div>
      </div>

      {rangeFailed && (
        <StatePanel
          state="error"
          title="Không truy vấn được tín hiệu chuẩn"
          description="Một hoặc nhiều chuỗi PromQL không trả về. Thử lại khoảng thời gian hiện tại."
          action={
            <button
              type="button"
              className="button"
              onClick={() => {
                throughputQuery.refetch();
                errorRateQuery.refetch();
                latencyQuery.refetch();
                memoryQuery.refetch();
              }}
            >
              Thử lại
            </button>
          }
        />
      )}

      {!hasCurrentSignals && !rangeFailed && (
        <StatePanel
          state="insufficient"
          title="Chưa đủ mẫu telemetry"
          description="Tổng quan chưa có tín hiệu vàng. Hệ thống có thể chưa scrape hoặc nguồn đang im."
        />
      )}

      <div className="signals-grid">
        <div className="signal-card">
          <div className="signal-card-top">
            <div className="signal-icon">
              <Zap size={16} />
            </div>
            <div>
              <span className="signal-name">Lưu lượng</span>
              <div className="signal-metric-val">
                {traffic == null ? (
                  <span className="signal-missing">Chưa có mẫu</span>
                ) : (
                  <>
                    <strong>{traffic}</strong>
                    <span className="unit">req/s</span>
                  </>
                )}
              </div>
            </div>
          </div>
          <div className="signal-chart-wrapper">
            <MetricTimeSeriesChart
              series={throughputQuery.data?.result || []}
              unit="req/s"
              color="#79a9c2"
              height={140}
            />
          </div>
        </div>

        <div className="signal-card">
          <div className="signal-card-top">
            <div className="signal-icon">
              <AlertTriangle size={16} />
            </div>
            <div>
              <span className="signal-name">Lỗi (5xx)</span>
              <div className="signal-metric-val">
                {errors == null ? (
                  <span className="signal-missing">Chưa có mẫu</span>
                ) : (
                  <>
                    <strong className={currentSignals?.error_rate_percent != null && currentSignals.error_rate_percent > 0 ? 'text-danger' : ''}>
                      {errors}
                    </strong>
                    <span className="unit">%</span>
                  </>
                )}
              </div>
            </div>
          </div>
          <div className="signal-chart-wrapper">
            <MetricTimeSeriesChart
              series={errorRateQuery.data?.result || []}
              unit="%"
              color="#d4865e"
              height={140}
            />
          </div>
        </div>

        <div className="signal-card">
          <div className="signal-card-top">
            <div className="signal-icon">
              <Clock size={16} />
            </div>
            <div>
              <span className="signal-name">Độ trễ (p95)</span>
              <div className="signal-metric-val">
                {latency == null ? (
                  <span className="signal-missing">Chưa có mẫu</span>
                ) : (
                  <>
                    <strong>{latency}</strong>
                    <span className="unit">ms</span>
                  </>
                )}
              </div>
            </div>
          </div>
          <div className="signal-chart-wrapper">
            <MetricTimeSeriesChart
              series={latencyQuery.data?.result || []}
              unit="ms"
              color="#9a8bc4"
              height={140}
            />
          </div>
        </div>

        <div className="signal-card">
          <div className="signal-card-top">
            <div className="signal-icon">
              <Cpu size={16} />
            </div>
            <div>
              <span className="signal-name">CPU namespace</span>
              <div className="signal-metric-val">
                {saturation == null ? (
                  <span className="signal-missing">Chưa có mẫu</span>
                ) : (
                  <>
                    <strong>{saturation}</strong>
                    <span className="unit">core</span>
                  </>
                )}
              </div>
            </div>
          </div>
          <div className="signal-chart-wrapper">
            <MetricTimeSeriesChart
              series={memoryQuery.data?.result || []}
              unit="core"
              color="#7d9eac"
              height={140}
            />
          </div>
        </div>
      </div>
    </section>
  );
};
