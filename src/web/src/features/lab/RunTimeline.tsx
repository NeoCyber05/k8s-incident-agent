import React from 'react';
import type { LabProgressEvent, LabProgressStatus } from '../../api/types';

/**
 * Vietnamese milestone titles, shown ONLY once a milestone's own status is
 * `observed`. These are presentation-layer labels keyed by the backend's
 * progress-event key (see k8s_incident_agent.lab.progress.build_progress_events);
 * unknown keys fall back to the raw key so new milestones never disappear
 * silently.
 */
const MILESTONE_TITLES: Record<string, string> = {
  baseline_verified: 'Đã xác nhận baseline',
  fault_injected: 'Đã inject lỗi',
  prediction_warming_up: 'Đang khởi động dữ liệu dự báo',
  prediction_observed: 'Đã quan sát xu hướng dự báo sớm',
  predictive_alert_received: 'Đã nhận cảnh báo dự báo sớm',
  early_intervention_requested: 'Đã yêu cầu can thiệp sớm',
  actual_limit_crossed: 'Đã chạm ngưỡng sự cố thực tế',
  alert_detected: 'Đã nhận cảnh báo',
  alert_received: 'Đã nhận cảnh báo',
  rca_completed: 'Đã hoàn tất RCA',
  recovery_requested: 'Đã yêu cầu khôi phục',
  recovery_verified: 'Đã xác nhận khôi phục',
};

const STATUS_LABELS: Record<LabProgressStatus, string> = {
  pending: 'Đang chờ',
  observed: 'Đã quan sát',
  failed: 'Thất bại',
  insufficient_data: 'Không đủ dữ liệu',
};

export interface RunTimelineProps {
  events: LabProgressEvent[];
}

/**
 * Renders the observed-milestone timeline for a lab run.
 *
 * Contract this component must never violate: a milestone's title is only
 * ever shown when `event.status === 'observed'`. There is no clock-based or
 * `accepted`-based fallback here -- every title printed on screen traces
 * back to a durable backend field the worker set after real evidence.
 */
export const RunTimeline: React.FC<RunTimelineProps> = ({ events }) => {
  if (events.length === 0) {
    return (
      <p className="run-timeline-empty">Chưa có mốc nào được ghi nhận cho lần chạy này.</p>
    );
  }

  return (
    <ol className="run-timeline" aria-label="Dòng thời gian mô phỏng">
      {events.map((event) => {
        const title = event.status === 'observed' ? (MILESTONE_TITLES[event.key] ?? event.key) : null;
        return (
          <li
            key={event.key}
            className={`run-timeline-item run-timeline-item-${event.status}`}
            data-status={event.status}
          >
            <span className="run-timeline-marker" aria-hidden="true" />
            <div className="run-timeline-body">
              {title ? <strong className="run-timeline-title">{title}</strong> : null}
              <p className="run-timeline-explanation">{event.explanation}</p>
              {event.at ? (
                <time className="mono run-timeline-at" dateTime={event.at}>
                  {new Date(event.at).toLocaleString()}
                </time>
              ) : (
                <span className="run-timeline-status-text">{STATUS_LABELS[event.status]}</span>
              )}
              {event.evidence_refs.length > 0 ? (
                <ul className="run-timeline-evidence">
                  {event.evidence_refs.map((ref) => (
                    <li key={ref} className="mono">
                      {ref}
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          </li>
        );
      })}
    </ol>
  );
};
