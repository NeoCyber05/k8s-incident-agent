import React from 'react';
import { Link } from 'react-router-dom';
import {
  AlertOctagon,
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Clock,
  HelpCircle,
  RotateCw,
} from 'lucide-react';
import type { K8sPodHealthSummary } from './types';

interface PodHealthChartProps {
  health?: K8sPodHealthSummary;
  loading?: boolean;
}

const SEGMENTS = [
  { key: 'running', label: 'Running & Ready', colorVar: 'var(--k8s-healthy)', icon: CheckCircle2 },
  { key: 'degraded', label: 'Chưa Ready', colorVar: 'var(--k8s-warn)', icon: AlertTriangle },
  { key: 'pending', label: 'Pending', colorVar: 'var(--k8s-pending)', icon: Clock },
  { key: 'crashloop', label: 'CrashLoop / OOM', colorVar: 'var(--k8s-danger)', icon: AlertOctagon },
  { key: 'failed', label: 'Failed', colorVar: 'var(--k8s-danger)', icon: AlertOctagon },
  { key: 'unknown', label: 'Khác / Unknown', colorVar: 'var(--k8s-neutral)', icon: HelpCircle },
] as const;

export const PodHealthChart: React.FC<PodHealthChartProps> = ({ health, loading = false }) => {
  const total = health?.total ?? 0;
  const readyPct = total > 0 && health ? Math.round((health.running / total) * 100) : null;

  let cursor = 0;
  const barSegments = SEGMENTS.map((seg) => {
    const count = health ? health[seg.key] : 0;
    const widthPct = total > 0 ? (count / total) * 100 : 0;
    const start = cursor;
    cursor += widthPct;
    return { ...seg, count, start, widthPct };
  }).filter((seg) => seg.count > 0);

  return (
    <section className="k8s-card k8s-pod-health-card" aria-label="Sức khỏe Pod trong cụm">
      <header className="k8s-card-head">
        <div className="k8s-card-title">
          <h3>Sức khỏe Pod (Pod Health)</h3>
          <p className="k8s-card-sub">
            Phân bố trạng thái Pod theo giai đoạn vòng đời và danh sách Pod khởi động lại nhiều.
          </p>
        </div>
        <div className="k8s-health-hero" aria-label="Tỷ lệ Pod sẵn sàng">
          <strong className="mono">{loading ? '…' : readyPct == null ? '—' : `${readyPct}%`}</strong>
          <span>{total > 0 ? `${health?.running ?? 0}/${total} sẵn sàng` : 'Chưa có mẫu'}</span>
        </div>
      </header>

      {loading ? (
        <div className="k8s-empty-box" role="status">Đang tổng hợp trạng thái Pod…</div>
      ) : total === 0 ? (
        <div className="k8s-empty-box">Chưa ghi nhận Pod nào từ cụm Kubernetes trong phạm vi hiện tại.</div>
      ) : (
        <>
          {/* Hallmark data-viz: stacked horizontal bar for parts of a whole (no pie/donut) */}
          <div className="k8s-stacked-bar-wrap">
            <svg
              viewBox="0 0 400 20"
              className="k8s-stacked-svg"
              preserveAspectRatio="none"
              role="img"
              aria-label={`Phân bố Pod: ${barSegments.map((s) => `${s.label} ${s.count}`).join(', ')}`}
            >
              <rect x={0} y={2} width={400} height={16} rx={3} fill="var(--token-surface-soft)" />
              {barSegments.map((seg) => {
                const x = (seg.start / 100) * 400;
                const w = Math.max(3, (seg.widthPct / 100) * 400 - 1.5);
                return (
                  <rect
                    key={seg.key}
                    x={x}
                    y={2}
                    width={w}
                    height={16}
                    rx={2}
                    fill={seg.colorVar}
                  >
                    <title>{`${seg.label}: ${seg.count} (${Math.round(seg.widthPct)}%)`}</title>
                  </rect>
                );
              })}
            </svg>
          </div>

          <ul className="k8s-health-breakdown" role="list">
            {SEGMENTS.map((seg) => {
              const Icon = seg.icon;
              const count = health ? health[seg.key] : 0;
              const pct = total > 0 ? Math.round((count / total) * 100) : 0;
              return (
                <li key={seg.key} className="k8s-health-row" data-empty={count === 0}>
                  <span className="k8s-health-label">
                    <i className="k8s-swatch" style={{ background: seg.colorVar }} aria-hidden="true" />
                    <Icon size={12} aria-hidden="true" />
                    <span>{seg.label}</span>
                  </span>
                  <strong className="mono">
                    {count}
                    <small>{pct}%</small>
                  </strong>
                </li>
              );
            })}
          </ul>

          <div className="k8s-restarts-block">
            <div className="k8s-subhead">
              <h4>
                <RotateCw size={12} aria-hidden="true" />
                Pod bất ổn / Restart cao
              </h4>
              <Link className="dash-panel-link" to="/workloads">
                Mở Workloads <ArrowUpRight size={13} aria-hidden="true" />
              </Link>
            </div>
            {health && health.top_restarting.length > 0 ? (
              <ul className="k8s-restarting-list" role="list">
                {health.top_restarting.slice(0, 5).map((pod) => (
                  <li key={`${pod.namespace}/${pod.name}`}>
                    <Link
                      className="k8s-restarting-link"
                      to={`/workloads?namespace=${encodeURIComponent(pod.namespace)}&search=${encodeURIComponent(pod.name)}`}
                    >
                      <div className="k8s-restarting-name">
                        <strong className="mono">{pod.name}</strong>
                        <small>{pod.namespace}</small>
                      </div>
                      <div className="k8s-restarting-meta">
                        {pod.reason && <span className="k8s-reason-pill">{pod.reason}</span>}
                        <span className="mono k8s-restart-count" data-high={pod.restarts >= 3}>
                          {pod.restarts} restarts
                        </span>
                      </div>
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="k8s-quiet-note">Không có Pod nào bất ổn hoặc khởi động lại trong phạm vi lọc.</p>
            )}
          </div>
        </>
      )}
    </section>
  );
};
