import React from 'react';
import type { LabPredictionEvidence } from '../../api/types';

export interface ForecastEvidenceProps {
  prediction?: LabPredictionEvidence | null;
}

function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) {
    return 'Chưa xác định';
  }
  if (seconds <= 0) {
    return '0s (Đã chạm ngưỡng)';
  }
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds % 60);
  if (m === 0) return `${s}s`;
  return `${m}m ${s.toString().padStart(2, '0')}s (${Math.round(seconds)}s)`;
}

function formatNumber(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || !Number.isFinite(val)) {
    return 'Chưa có';
  }
  return val.toFixed(digits);
}

/**
 * Renders typed forecast evidence (PredictionEvidence) for P01/P02 narratives.
 *
 * Honors the honest reporting contract:
 * - Displays observed values, limit, and directional trend without fabrication.
 * - Displays confidence interval ONLY when present (P01 robust_linear); never
 *   invents an interval for P02 predict_linear.
 * - Missing confidence is never rendered as 100% or 'normal'.
 */
export const ForecastEvidence: React.FC<ForecastEvidenceProps> = ({ prediction }) => {
  if (!prediction) {
    return (
      <div className="forecast-evidence-empty">
        <p className="run-timeline-explanation">Chưa có dữ liệu dự báo sớm cho phiên này.</p>
      </div>
    );
  }

  const isRobust = prediction.algorithm === 'robust_linear';
  const hasInterval =
    prediction.prediction_lower !== null &&
    prediction.prediction_lower !== undefined &&
    prediction.prediction_upper !== null &&
    prediction.prediction_upper !== undefined;

  return (
    <section className="forecast-evidence" aria-label="Bằng chứng dự báo sớm">
      <div className="forecast-evidence-header">
        <div className="forecast-evidence-title-group">
          <strong className="forecast-evidence-title">Bằng chứng dự báo ({prediction.algorithm})</strong>
          <span className="forecast-evidence-entity mono">{prediction.entity_id}</span>
        </div>
        <div className="forecast-evidence-status-group">
          {prediction.data_status && (
            <span
              className={`forecast-status-badge forecast-status-${prediction.data_status.toLowerCase()}`}
            >
              {prediction.data_status}
            </span>
          )}
          {prediction.monitor_id && (
            <span className="forecast-monitor-id mono">{prediction.monitor_id}</span>
          )}
        </div>
      </div>

      <dl className="forecast-evidence-grid">
        <div className="forecast-evidence-item">
          <dt>Giá trị quan sát / Ngưỡng</dt>
          <dd className="mono">
            <strong>{formatNumber(prediction.observed)}</strong> / {formatNumber(prediction.limit)}
          </dd>
        </div>

        <div className="forecast-evidence-item">
          <dt>Tốc độ biến thiên (Slope)</dt>
          <dd className="mono">
            {prediction.slope_per_second !== null && prediction.slope_per_second !== undefined ? (
              <span>
                {formatNumber(prediction.slope_per_second, 4)} /s
                {' '}({formatNumber(prediction.slope_per_second * 60, 2)} /min)
              </span>
            ) : (
              'Chưa tính toán'
            )}
          </dd>
        </div>

        <div className="forecast-evidence-item">
          <dt>Dự báo thời gian chạm ngưỡng (ETA)</dt>
          <dd className="mono">
            <span>Trung tâm: {formatDuration(prediction.central_eta_seconds)}</span>
            {prediction.bound_eta_seconds !== null && prediction.bound_eta_seconds !== undefined && (
              <span className="forecast-bound-eta">
                {' '}| Cận sớm: {formatDuration(prediction.bound_eta_seconds)}
              </span>
            )}
          </dd>
        </div>

        <div className="forecast-evidence-item">
          <dt>Dự báo tại chân trời</dt>
          <dd className="mono">
            <span>{formatNumber(prediction.prediction_at_horizon)}</span>
            {hasInterval ? (
              <span className="forecast-interval">
                {' '}[{formatNumber(prediction.prediction_lower)}, {formatNumber(prediction.prediction_upper)}]
              </span>
            ) : isRobust ? (
              <span className="forecast-no-interval"> (Chưa đủ mẫu dải tin cậy)</span>
            ) : (
              <span className="forecast-no-interval"> (Không áp dụng dải tin cậy)</span>
            )}
          </dd>
        </div>

        {prediction.hindcast_origin_count !== null && prediction.hindcast_origin_count !== undefined && (
          <div className="forecast-evidence-item">
            <dt>Kiểm định Hindcast</dt>
            <dd className="mono">
              <span>{prediction.hindcast_origin_count} điểm kiểm định</span>
              {prediction.hindcast_error_q90 !== null && prediction.hindcast_error_q90 !== undefined && (
                <span> | Sai số Q90: {formatNumber(prediction.hindcast_error_q90, 3)}</span>
              )}
            </dd>
          </div>
        )}

        {prediction.quality_reason && (
          <div className="forecast-evidence-item forecast-quality-warning">
            <dt>Đánh giá chất lượng</dt>
            <dd>{prediction.quality_reason}</dd>
          </div>
        )}
      </dl>

      <div className="run-evidence-meta">
        <span>Đánh giá lúc: {new Date(prediction.evaluated_at).toLocaleTimeString()}</span>
        {prediction.evidence_ref && <span>Mã tham chiếu: {prediction.evidence_ref}</span>}
      </div>
    </section>
  );
};
