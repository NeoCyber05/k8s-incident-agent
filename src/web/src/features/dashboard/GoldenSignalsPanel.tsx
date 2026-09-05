import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { Activity, AlertTriangle, Clock, Cpu, Zap } from 'lucide-react';
import { fetchCanonicalSignalRange } from './api';
import { MetricTimeSeriesChart } from './MetricTimeSeriesChart';
import { GoldenSignals } from '../../api/types';

interface GoldenSignalsPanelProps {
  currentSignals?: GoldenSignals;
  timeRangeMinutes: number;
  applicationId: string;
  sourceId: string;
}

export const GoldenSignalsPanel: React.FC<GoldenSignalsPanelProps> = ({
  currentSignals,
  timeRangeMinutes,
  applicationId,
  sourceId,
}) => {
  const nowSec = Math.floor(Date.now() / 1000);
  const startSec = nowSec - timeRangeMinutes * 60;
  const step = timeRangeMinutes <= 15 ? '10s' : timeRangeMinutes <= 60 ? '30s' : '1m';

  // 1. Throughput Query
  const throughputQuery = useQuery({
    queryKey: ['telemetry', 'throughput', applicationId, sourceId, timeRangeMinutes],
    queryFn: () =>
      fetchCanonicalSignalRange({
        signal: 'traffic', applicationId, sourceId,
        start: startSec,
        end: nowSec,
        step,
      }),
    refetchInterval: 10000,
  });

  // 2. Error Rate Query
  const errorRateQuery = useQuery({
    queryKey: ['telemetry', 'error_rate', applicationId, sourceId, timeRangeMinutes],
    queryFn: () =>
      fetchCanonicalSignalRange({
        signal: 'errors', applicationId, sourceId,
        start: startSec,
        end: nowSec,
        step,
      }),
    refetchInterval: 10000,
  });

  // 3. Latency Query
  const latencyQuery = useQuery({
    queryKey: ['telemetry', 'latency', applicationId, sourceId, timeRangeMinutes],
    queryFn: () =>
      fetchCanonicalSignalRange({
        signal: 'latency_p95', applicationId, sourceId,
        start: startSec,
        end: nowSec,
        step,
      }),
    refetchInterval: 10000,
  });

  // 4. Memory / Saturation Query
  const memoryQuery = useQuery({
    queryKey: ['telemetry', 'saturation', applicationId, sourceId, timeRangeMinutes],
    queryFn: () =>
      fetchCanonicalSignalRange({
        signal: 'saturation', applicationId, sourceId,
        start: startSec,
        end: nowSec,
        step,
      }),
    refetchInterval: 10000,
  });

  return (
    <section className="golden-signals-workspace" aria-label="System Metrics">
      <div className="section-title-row">
        <div>
          <h3>System Metrics</h3>
          <p className="subtle">
            Key operational telemetry: Throughput, Errors, Latency, and Saturation
          </p>
        </div>
        <div className="telemetry-badge-pill">
          <Activity size={13} className="is-pulse" />
          <span>Prometheus</span>
        </div>
      </div>

      <div className="signals-grid">
        {/* Signal 1: Traffic / Throughput */}
        <div className="signal-card">
          <div className="signal-card-top">
            <div className="signal-icon traffic-icon">
              <Zap size={16} />
            </div>
            <div>
              <span className="signal-name">Traffic</span>
              <div className="signal-metric-val">
                <strong>{currentSignals?.request_rate_rps?.toFixed(2) || '0.00'}</strong>
                <span className="unit">req/s</span>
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

        {/* Signal 2: Errors */}
        <div className="signal-card">
          <div className="signal-card-top">
            <div className="signal-icon error-icon">
              <AlertTriangle size={16} />
            </div>
            <div>
              <span className="signal-name">Errors (5xx)</span>
              <div className="signal-metric-val">
                <strong
                  className={
                    currentSignals && currentSignals.error_rate_percent > 0
                      ? 'text-danger'
                      : ''
                  }
                >
                  {currentSignals?.error_rate_percent?.toFixed(2) || '0.00'}
                </strong>
                <span className="unit">%</span>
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

        {/* Signal 3: Latency */}
        <div className="signal-card">
          <div className="signal-card-top">
            <div className="signal-icon latency-icon">
              <Clock size={16} />
            </div>
            <div>
              <span className="signal-name">Latency (p95)</span>
              <div className="signal-metric-val">
                <strong>{currentSignals?.p95_latency_ms?.toFixed(1) || '0.0'}</strong>
                <span className="unit">ms</span>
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

        {/* Signal 4: Saturation */}
        <div className="signal-card">
          <div className="signal-card-top">
            <div className="signal-icon saturation-icon">
              <Cpu size={16} />
            </div>
            <div>
              <span className="signal-name">Saturation (Memory)</span>
              <div className="signal-metric-val">
                <strong>
                  {currentSignals?.resident_memory_mb?.toFixed(1) || '0.0'}
                </strong>
                <span className="unit">MB</span>
              </div>
            </div>
          </div>
          <div className="signal-chart-wrapper">
            <MetricTimeSeriesChart
              series={memoryQuery.data?.result || []}
              unit="MB"
              color="#7d9eac"
              height={140}
            />
          </div>
        </div>
      </div>
    </section>
  );
};
