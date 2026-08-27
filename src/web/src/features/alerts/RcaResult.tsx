import React, { useState } from 'react';
import { Evidence, RcaRun } from '../../api/types';

interface Props {
  rcaRun?: RcaRun;
  onReanalyze?: () => void;
  isReanalyzing?: boolean;
}

export const RcaResult: React.FC<Props> = ({ rcaRun, onReanalyze, isReanalyzing }) => {
  const [selectedEvidence, setSelectedEvidence] = useState<Evidence | null>(null);

  if (!rcaRun) {
    return (
      <div style={{ padding: '24px', background: '#1e293b', borderRadius: '8px', border: '1px solid #334155' }}>
        <h3 style={{ margin: '0 0 12px 0', color: '#94a3b8' }}>Root Cause Analysis (RCA)</h3>
        <p style={{ color: '#64748b', margin: 0 }}>No analysis initiated yet.</p>
      </div>
    );
  }

  const getStateColor = (state: string) => {
    switch (state) {
      case 'COMPLETED':
        return '#10b981';
      case 'INSUFFICIENT_DATA':
        return '#f59e0b';
      case 'FAILED':
        return '#ef4444';
      default:
        return '#3b82f6';
    }
  };

  const report = rcaRun.report;

  return (
    <div style={{ padding: '24px', background: '#1e293b', borderRadius: '8px', border: '1px solid #334155' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '16px' }}>
        <div>
          <h3 style={{ margin: '0 0 4px 0', color: '#f8fafc' }}>
            Root Cause Analysis (v{rcaRun.analysis_version})
          </h3>
          <span style={{ fontSize: '12px', color: '#64748b' }}>
            Model: {rcaRun.model || 'provider-neutral'} | Started: {new Date(rcaRun.started_at).toLocaleTimeString()}
          </span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <span
            style={{
              padding: '4px 12px',
              borderRadius: '9999px',
              fontSize: '12px',
              fontWeight: 600,
              background: `${getStateColor(rcaRun.state)}20`,
              color: getStateColor(rcaRun.state),
              border: `1px solid ${getStateColor(rcaRun.state)}50`,
            }}
          >
            {rcaRun.state}
          </span>

          {onReanalyze && (
            <button
              onClick={onReanalyze}
              disabled={isReanalyzing || ['COLLECTING_CONTEXT', 'ANALYZING'].includes(rcaRun.state)}
              style={{
                padding: '6px 12px',
                borderRadius: '6px',
                background: '#3b82f6',
                color: '#fff',
                border: 'none',
                cursor: 'pointer',
                fontSize: '13px',
                fontWeight: 500,
              }}
            >
              {isReanalyzing ? 'Starting...' : 'Re-analyze'}
            </button>
          )}
        </div>
      </div>

      {rcaRun.state === 'COLLECTING_CONTEXT' && (
        <div style={{ padding: '16px', background: '#0f172a', borderRadius: '6px', color: '#94a3b8' }}>
          ⏳ Querying allow-listed PromQL and LogQL telemetry in the failure time window...
        </div>
      )}

      {rcaRun.state === 'ANALYZING' && (
        <div style={{ padding: '16px', background: '#0f172a', borderRadius: '6px', color: '#94a3b8' }}>
          🧠 Evidence collected. Synthesizing structured root cause analysis via LLM...
        </div>
      )}

      {rcaRun.state === 'INSUFFICIENT_DATA' && (
        <div style={{ padding: '16px', background: '#451a03', border: '1px solid #78350f', borderRadius: '6px', color: '#fde68a' }}>
          ⚠️ <strong>Insufficient Telemetry:</strong> No conclusive error logs or metrics were observed in the window to ground an automated root cause.
        </div>
      )}

      {rcaRun.state === 'FAILED' && (
        <div style={{ padding: '16px', background: '#450a0a', border: '1px solid #7f1d1d', borderRadius: '6px', color: '#fca5a5' }}>
          ❌ <strong>Analysis Failed:</strong> {rcaRun.error_code || 'Unexpected error during LLM analysis'}
        </div>
      )}

      {report && (
        <div style={{ display: 'grid', gap: '20px', marginTop: '16px' }}>
          {/* Executive Summary */}
          <div style={{ padding: '16px', background: '#0f172a', borderRadius: '6px', borderLeft: '4px solid #3b82f6' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '8px' }}>
              <strong style={{ color: '#f8fafc' }}>Executive Summary</strong>
              <span style={{ color: '#10b981', fontWeight: 600 }}>
                Confidence: {Math.round(report.overall_confidence * 100)}%
              </span>
            </div>
            <p style={{ margin: 0, color: '#cbd5e1', lineHeight: '1.5' }}>{report.summary}</p>
          </div>

          {/* Ranked Root Causes */}
          <div>
            <h4 style={{ margin: '0 0 12px 0', color: '#f8fafc' }}>Ranked Candidate Root Causes</h4>
            <div style={{ display: 'grid', gap: '12px' }}>
              {report.root_causes.map((rc) => (
                <div
                  key={rc.rank}
                  style={{
                    padding: '16px',
                    background: '#0f172a',
                    borderRadius: '6px',
                    border: '1px solid #334155',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '8px' }}>
                    <span style={{ fontWeight: 600, color: '#f8fafc' }}>
                      #{rc.rank} {rc.title}
                    </span>
                    <span style={{ fontSize: '13px', color: '#38bdf8' }}>
                      {Math.round(rc.confidence * 100)}% Confidence
                    </span>
                  </div>
                  <p style={{ margin: '0 0 12px 0', color: '#94a3b8', fontSize: '14px', lineHeight: '1.5' }}>
                    {rc.explanation}
                  </p>

                  <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
                    <span style={{ fontSize: '12px', color: '#64748b' }}>Cited Evidence:</span>
                    {rc.evidence_ids.map((evId) => {
                      const matched = rcaRun.evidences?.find((e) => e.id === evId);
                      return (
                        <button
                          key={evId}
                          onClick={() => matched && setSelectedEvidence(matched)}
                          style={{
                            padding: '2px 8px',
                            background: '#1e293b',
                            border: '1px solid #475569',
                            borderRadius: '4px',
                            color: '#93c5fd',
                            fontSize: '12px',
                            cursor: 'pointer',
                          }}
                        >
                          📎 {evId}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Suggested Actions */}
          {report.suggested_actions.length > 0 && (
            <div>
              <h4 style={{ margin: '0 0 12px 0', color: '#f8fafc' }}>Recommended Operator Actions</h4>
              <div style={{ display: 'grid', gap: '8px' }}>
                {report.suggested_actions.map((act) => (
                  <div
                    key={act.priority}
                    style={{
                      padding: '12px 16px',
                      background: '#0f172a',
                      borderRadius: '6px',
                      border: '1px solid #334155',
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                    }}
                  >
                    <div>
                      <div style={{ color: '#f8fafc', fontWeight: 500, fontSize: '14px' }}>
                        {act.priority}. {act.action}
                      </div>
                      <div style={{ color: '#64748b', fontSize: '12px', marginTop: '2px' }}>
                        {act.reason}
                      </div>
                    </div>
                    <span
                      style={{
                        padding: '2px 8px',
                        borderRadius: '4px',
                        fontSize: '11px',
                        fontWeight: 600,
                        background: act.risk === 'HIGH' ? '#450a0a' : act.risk === 'MEDIUM' ? '#451a03' : '#052e16',
                        color: act.risk === 'HIGH' ? '#f87171' : act.risk === 'MEDIUM' ? '#fbbf24' : '#4ade80',
                      }}
                    >
                      Risk: {act.risk}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Evidence Modal / Detail View */}
          {selectedEvidence && (
            <div
              style={{
                position: 'fixed',
                top: 0,
                left: 0,
                right: 0,
                bottom: 0,
                background: 'rgba(0, 0, 0, 0.7)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                zIndex: 1000,
              }}
            >
              <div
                style={{
                  background: '#1e293b',
                  padding: '24px',
                  borderRadius: '8px',
                  maxWidth: '700px',
                  width: '90%',
                  maxHeight: '80vh',
                  overflowY: 'auto',
                  border: '1px solid #475569',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '16px' }}>
                  <h4 style={{ margin: 0, color: '#f8fafc' }}>
                    Evidence: {selectedEvidence.id} ({selectedEvidence.type})
                  </h4>
                  <button
                    onClick={() => setSelectedEvidence(null)}
                    style={{ background: 'transparent', border: 'none', color: '#94a3b8', cursor: 'pointer', fontSize: '16px' }}
                  >
                    ✕
                  </button>
                </div>
                <div style={{ fontSize: '12px', color: '#94a3b8', marginBottom: '12px' }}>
                  Template: <code>{selectedEvidence.query_template_id}</code> | Checksum: <code>{selectedEvidence.checksum.slice(0, 16)}...</code>
                </div>
                <pre
                  style={{
                    background: '#0f172a',
                    padding: '12px',
                    borderRadius: '6px',
                    color: '#38bdf8',
                    fontSize: '13px',
                    whiteSpace: 'pre-wrap',
                    wordBreak: 'break-all',
                  }}
                >
                  {selectedEvidence.redacted_excerpt}
                </pre>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
