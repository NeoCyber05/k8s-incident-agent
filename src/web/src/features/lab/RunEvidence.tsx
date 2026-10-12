import React from 'react';
import { StatePanel } from '../../components/StatePanel';
import type { LabObservationSnapshot, LabObservedSample, LabPredictionEvidence } from '../../api/types';
import { ForecastEvidence } from './ForecastEvidence';

export interface RunEvidenceProps {
  baseline: LabObservationSnapshot | null;
  current: LabObservationSnapshot | null;
  prediction?: LabPredictionEvidence | null;
}

function findSample(snapshot: LabObservationSnapshot | null, key: string): LabObservedSample | null {
  return snapshot?.samples.find((sample) => sample.key === key) ?? null;
}

function formatValue(sample: LabObservedSample | null): string {
  if (!sample || sample.value === null) return 'Chưa có dữ liệu';
  return String(sample.value);
}

function formatFreshness(sample: LabObservedSample | null): string | null {
  if (!sample || !sample.observed_at) return null;
  return new Date(sample.observed_at).toLocaleTimeString();
}

/**
 * Side-by-side baseline vs. current evidence for the selected run,
 * plus forecast prediction evidence when available.
 *
 * Only ever renders samples that are actually present on the snapshots
 * passed in -- a missing sample reads as "Chưa có dữ liệu", never as zero
 * or as an inferred/interpolated value.
 */
export const RunEvidence: React.FC<RunEvidenceProps> = ({ baseline, current, prediction }) => {
  const keys = Array.from(
    new Set([...(baseline?.samples ?? []), ...(current?.samples ?? [])].map((sample) => sample.key)),
  );

  if (keys.length === 0 && !prediction) {
    return (
      <StatePanel
        state="insufficient"
        title="Chưa có chứng cứ quan sát"
        description="Hệ thống chưa ghi nhận mẫu baseline hoặc hiện tại cho lần chạy này."
      />
    );
  }

  return (
    <section className="run-evidence" aria-label="Chứng cứ quan sát">
      {prediction && <ForecastEvidence prediction={prediction} />}
      {keys.length > 0 && (
        <dl className="run-evidence-grid">
        {keys.map((key) => {
          const before = findSample(baseline, key);
          const now = findSample(current, key);
          const freshness = formatFreshness(now) ?? formatFreshness(before);
          return (
            <div className="run-evidence-row" key={key}>
              <dt className="mono">{key}</dt>
              <dd className="run-evidence-values">
                <span className="run-evidence-before">{formatValue(before)}</span>
                <span className="run-evidence-arrow" aria-hidden="true">→</span>
                <span className="run-evidence-current">{formatValue(now)}</span>
                {now?.source ? <span className="mono run-evidence-source">{now.source}</span> : null}
                {freshness ? <span className="run-evidence-freshness">Cập nhật {freshness}</span> : null}
                {!now && before ? (
                  <span className="run-evidence-stale">Chưa có cập nhật mới, chỉ còn baseline</span>
                ) : null}
              </dd>
            </div>
          );
        })}
      </dl>
      )}
      {(baseline || current) ? (
        <div className="run-evidence-meta">
          <span>
            Baseline: {baseline ? new Date(baseline.captured_at).toLocaleTimeString() : 'Chưa chụp'}
          </span>
          <span>
            Hiện tại: {current ? new Date(current.captured_at).toLocaleTimeString() : 'Chưa chụp'}
          </span>
        </div>
      ) : null}
    </section>
  );
};
