import React, { useState } from 'react';
import {
  BrainCircuit,
  CheckCircle2,
  AlertTriangle,
  AlertOctagon,
  RotateCw,
  FileCode,
  ShieldAlert,
  X,
  Layers,
  Copy,
  Check,
} from 'lucide-react';
import { Evidence, RcaRun } from '../../api/types';

interface Props {
  rcaRun?: RcaRun;
  onReanalyze?: () => void;
  isReanalyzing?: boolean;
}

export const RcaResult: React.FC<Props> = ({ rcaRun, onReanalyze, isReanalyzing }) => {
  const [selectedEvidence, setSelectedEvidence] = useState<Evidence | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  if (!rcaRun) {
    return (
      <div
        style={{
          padding: '28px',
          backgroundColor: '#0f172a',
          borderRadius: '12px',
          border: '1px solid #1e293b',
          textAlign: 'center',
        }}
      >
        <div
          style={{
            width: '44px',
            height: '44px',
            borderRadius: '10px',
            backgroundColor: '#151f32',
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: '#64748b',
            marginBottom: '12px',
          }}
        >
          <BrainCircuit size={22} />
        </div>
        <h3 style={{ margin: '0 0 6px 0', color: '#f8fafc', fontSize: '16px', fontWeight: 600 }}>
          Phân tích nguyên nhân gốc (RCA)
        </h3>
        <p style={{ color: '#64748b', margin: 0, fontSize: '13px' }}>
          Chưa có tiến trình phân tích tự động nào được khởi tạo cho sự cố này.
        </p>
      </div>
    );
  }

  const getStateStyle = (state: string) => {
    switch (state) {
      case 'COMPLETED':
        return {
          bg: 'rgba(16, 185, 129, 0.12)',
          color: '#10b981',
          border: 'rgba(16, 185, 129, 0.35)',
        };
      case 'INSUFFICIENT_DATA':
        return {
          bg: 'rgba(245, 158, 11, 0.12)',
          color: '#f59e0b',
          border: 'rgba(245, 158, 11, 0.35)',
        };
      case 'FAILED':
        return {
          bg: 'rgba(244, 63, 94, 0.12)',
          color: '#f43f5e',
          border: 'rgba(244, 63, 94, 0.35)',
        };
      default:
        return {
          bg: 'rgba(37, 99, 235, 0.12)',
          color: '#38bdf8',
          border: 'rgba(37, 99, 235, 0.35)',
        };
    }
  };

  const report = rcaRun.report;
  const stateStyle = getStateStyle(rcaRun.state);
  const isAnalyzing = ['QUEUED', 'COLLECTING_CONTEXT', 'ANALYZING'].includes(rcaRun.state);

  const handleCopyExcerpt = (text: string, id: string) => {
    navigator.clipboard.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 2000);
  };

  return (
    <div
      style={{
        backgroundColor: '#0f172a',
        borderRadius: '12px',
        border: '1px solid #1e293b',
        padding: '24px',
        boxShadow: '0 4px 20px rgba(0, 0, 0, 0.25)',
      }}
    >
      {/* Header section */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          marginBottom: '20px',
          paddingBottom: '16px',
          borderBottom: '1px solid #1e293b',
          flexWrap: 'wrap',
          gap: '12px',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <div
            style={{
              width: '36px',
              height: '36px',
              borderRadius: '8px',
              backgroundColor: 'rgba(56, 189, 248, 0.12)',
              border: '1px solid rgba(56, 189, 248, 0.3)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: '#38bdf8',
            }}
          >
            <BrainCircuit size={18} />
          </div>
          <div>
            <h3 style={{ margin: 0, color: '#f8fafc', fontSize: '16px', fontWeight: 600 }}>
              Báo cáo Phân tích Nguyên nhân gốc (v{rcaRun.analysis_version})
            </h3>
            <span style={{ fontSize: '12px', color: '#64748b' }}>
              Mô hình: <code style={{ color: '#cbd5e1' }}>{rcaRun.model || 'LLM Agent'}</code> | Bắt đầu:{' '}
              {new Date(rcaRun.started_at).toLocaleTimeString()}
            </span>
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
          <span
            style={{
              padding: '4px 12px',
              borderRadius: '6px',
              fontSize: '11px',
              fontWeight: 600,
              backgroundColor: stateStyle.bg,
              color: stateStyle.color,
              border: `1px solid ${stateStyle.border}`,
              letterSpacing: '0.04em',
            }}
          >
            {rcaRun.state}
          </span>

          {onReanalyze && (
            <button
              onClick={onReanalyze}
              disabled={isReanalyzing || isAnalyzing}
              style={{
                padding: '7px 14px',
                borderRadius: '6px',
                backgroundColor: '#2563eb',
                color: '#ffffff',
                border: 'none',
                cursor: isReanalyzing || isAnalyzing ? 'not-allowed' : 'pointer',
                opacity: isReanalyzing || isAnalyzing ? 0.6 : 1,
                fontSize: '12px',
                fontWeight: 600,
                display: 'flex',
                alignItems: 'center',
                gap: '6px',
                transition: 'background-color 0.15s',
              }}
            >
              <RotateCw size={13} className={isReanalyzing || isAnalyzing ? 'status-pulse-success' : ''} />
              <span>{isReanalyzing ? 'Đang khởi chạy...' : 'Phân tích lại'}</span>
            </button>
          )}
        </div>
      </div>

      {/* Progress / Interim States */}
      {rcaRun.state === 'COLLECTING_CONTEXT' && (
        <div
          style={{
            padding: '16px 20px',
            backgroundColor: '#090d16',
            borderRadius: '8px',
            border: '1px solid #1e293b',
            color: '#94a3b8',
            fontSize: '13px',
            display: 'flex',
            alignItems: 'center',
            gap: '12px',
            marginBottom: '16px',
          }}
        >
          <RotateCw size={18} color="#38bdf8" className="status-pulse-success" />
          <span>Đang truy vấn telemetry (PromQL & LogQL trong danh sách cho phép) trong cửa sổ lỗi...</span>
        </div>
      )}

      {rcaRun.state === 'ANALYZING' && (
        <div
          style={{
            padding: '16px 20px',
            backgroundColor: '#090d16',
            borderRadius: '8px',
            border: '1px solid #1e293b',
            color: '#94a3b8',
            fontSize: '13px',
            display: 'flex',
            alignItems: 'center',
            gap: '12px',
            marginBottom: '16px',
          }}
        >
          <BrainCircuit size={18} color="#a855f7" className="status-pulse-success" />
          <span>Đã thu thập chứng cứ. Đang tổng hợp suy luận nguyên nhân gốc có cấu trúc qua LLM...</span>
        </div>
      )}

      {rcaRun.state === 'INSUFFICIENT_DATA' && (
        <div
          style={{
            padding: '16px 20px',
            backgroundColor: 'rgba(245, 158, 11, 0.1)',
            border: '1px solid rgba(245, 158, 11, 0.3)',
            borderRadius: '8px',
            color: '#f59e0b',
            fontSize: '13px',
            display: 'flex',
            alignItems: 'center',
            gap: '12px',
            marginBottom: '16px',
          }}
        >
          <AlertTriangle size={18} />
          <div>
            <strong>Dữ liệu đo kiểm chưa đủ:</strong> Không ghi nhận đủ log lỗi hoặc metrics dị biệt trong cửa sổ sự cố để xác định nguyên nhân gốc một cách đáng tin cậy.
          </div>
        </div>
      )}

      {rcaRun.state === 'FAILED' && (
        <div
          style={{
            padding: '16px 20px',
            backgroundColor: 'rgba(244, 63, 94, 0.1)',
            border: '1px solid rgba(244, 63, 94, 0.3)',
            borderRadius: '8px',
            color: '#f43f5e',
            fontSize: '13px',
            display: 'flex',
            alignItems: 'center',
            gap: '12px',
            marginBottom: '16px',
          }}
        >
          <AlertOctagon size={18} />
          <div>
            <strong>Phân tích thất bại:</strong> {rcaRun.error_code || 'Lỗi bất ngờ trong quá trình suy luận của LLM'}
          </div>
        </div>
      )}

      {/* Full Report View */}
      {report && (
        <div style={{ display: 'grid', gap: '20px' }}>
          {/* Executive Summary Card with Confidence Meter */}
          <div
            style={{
              padding: '18px 20px',
              backgroundColor: '#090d16',
              borderRadius: '8px',
              borderLeft: '4px solid #2563eb',
              borderTop: '1px solid #1e293b',
              borderRight: '1px solid #1e293b',
              borderBottom: '1px solid #1e293b',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '10px' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <CheckCircle2 size={16} color="#38bdf8" />
                <strong style={{ color: '#f8fafc', fontSize: '14px' }}>Tóm tắt tổng quan (Executive Summary)</strong>
              </div>

              {/* Confidence Gauge Bar */}
              <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                <div style={{ fontSize: '12px', color: '#64748b' }}>Độ tin cậy:</div>
                <div
                  style={{
                    width: '80px',
                    height: '6px',
                    backgroundColor: '#1e293b',
                    borderRadius: '3px',
                    overflow: 'hidden',
                  }}
                >
                  <div
                    style={{
                      width: `${Math.round(report.overall_confidence * 100)}%`,
                      height: '100%',
                      backgroundColor: report.overall_confidence >= 0.8 ? '#10b981' : '#f59e0b',
                    }}
                  />
                </div>
                <span
                  style={{
                    color: report.overall_confidence >= 0.8 ? '#10b981' : '#f59e0b',
                    fontWeight: 700,
                    fontSize: '13px',
                  }}
                >
                  {Math.round(report.overall_confidence * 100)}%
                </span>
              </div>
            </div>
            <p style={{ margin: 0, color: '#cbd5e1', lineHeight: '1.6', fontSize: '13px' }}>
              {report.summary}
            </p>
          </div>

          {/* Ranked Candidate Root Causes */}
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '12px' }}>
              <ShieldAlert size={16} color="#38bdf8" />
              <h4 style={{ margin: 0, color: '#f8fafc', fontSize: '14px', fontWeight: 600 }}>
                Các nguyên nhân gốc khả dĩ (Xếp hạng theo độ tin cậy)
              </h4>
            </div>

            <div style={{ display: 'grid', gap: '12px' }}>
              {report.root_causes.map((rc) => (
                <div
                  key={rc.rank}
                  style={{
                    padding: '16px',
                    backgroundColor: '#090d16',
                    borderRadius: '8px',
                    border: '1px solid #1e293b',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '8px' }}>
                    <span style={{ fontWeight: 600, color: '#f8fafc', fontSize: '14px' }}>
                      #{rc.rank} {rc.title}
                    </span>
                    <span
                      style={{
                        fontSize: '11px',
                        padding: '2px 8px',
                        borderRadius: '4px',
                        fontWeight: 600,
                        backgroundColor: 'rgba(56, 189, 248, 0.12)',
                        color: '#38bdf8',
                        border: '1px solid rgba(56, 189, 248, 0.25)',
                      }}
                    >
                      {Math.round(rc.confidence * 100)}% Độ tin cậy
                    </span>
                  </div>

                  <p style={{ margin: '0 0 12px 0', color: '#94a3b8', fontSize: '13px', lineHeight: '1.5' }}>
                    {rc.explanation}
                  </p>

                  <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
                    <span style={{ fontSize: '11px', color: '#64748b', fontWeight: 600, textTransform: 'uppercase' }}>
                      Chứng cứ trích dẫn:
                    </span>
                    {rc.evidence_ids.map((evId) => {
                      const matched = rcaRun.evidences?.find((e) => e.id === evId);
                      return (
                        <button
                          key={evId}
                          onClick={() => matched && setSelectedEvidence(matched)}
                          style={{
                            padding: '3px 9px',
                            backgroundColor: '#151f32',
                            border: '1px solid #334155',
                            borderRadius: '4px',
                            color: '#93c5fd',
                            fontSize: '11px',
                            fontFamily: 'var(--font-mono)',
                            cursor: 'pointer',
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '4px',
                            transition: 'all 0.15s',
                          }}
                          title="Bấm để xem nội dung chứng cứ"
                        >
                          <FileCode size={12} />
                          <span>{evId}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Recommended Operator Actions */}
          {report.suggested_actions.length > 0 && (
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '12px' }}>
                <Layers size={16} color="#38bdf8" />
                <h4 style={{ margin: 0, color: '#f8fafc', fontSize: '14px', fontWeight: 600 }}>
                  Khuyến nghị hành động khắc phục cho kỹ sư
                </h4>
              </div>

              <div style={{ display: 'grid', gap: '8px' }}>
                {report.suggested_actions.map((act) => {
                  const isHighRisk = act.risk === 'HIGH';
                  const isMedRisk = act.risk === 'MEDIUM';

                  return (
                    <div
                      key={act.priority}
                      style={{
                        padding: '12px 16px',
                        backgroundColor: '#090d16',
                        borderRadius: '8px',
                        border: '1px solid #1e293b',
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        gap: '16px',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'flex-start', gap: '10px' }}>
                        <span
                          style={{
                            width: '20px',
                            height: '20px',
                            borderRadius: '50%',
                            backgroundColor: '#151f32',
                            color: '#94a3b8',
                            fontSize: '11px',
                            fontWeight: 600,
                            display: 'inline-flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            marginTop: '1px',
                          }}
                        >
                          {act.priority}
                        </span>
                        <div>
                          <div style={{ color: '#f8fafc', fontWeight: 500, fontSize: '13px' }}>
                            {act.action}
                          </div>
                          <div style={{ color: '#64748b', fontSize: '12px', marginTop: '2px' }}>
                            {act.reason}
                          </div>
                        </div>
                      </div>

                      <span
                        style={{
                          padding: '2px 8px',
                          borderRadius: '4px',
                          fontSize: '11px',
                          fontWeight: 600,
                          backgroundColor: isHighRisk
                            ? 'rgba(244, 63, 94, 0.12)'
                            : isMedRisk
                            ? 'rgba(245, 158, 11, 0.12)'
                            : 'rgba(16, 185, 129, 0.12)',
                          color: isHighRisk ? '#f43f5e' : isMedRisk ? '#f59e0b' : '#10b981',
                          border: `1px solid ${
                            isHighRisk
                              ? 'rgba(244, 63, 94, 0.3)'
                              : isMedRisk
                              ? 'rgba(245, 158, 11, 0.3)'
                              : 'rgba(16, 185, 129, 0.3)'
                          }`,
                          whiteSpace: 'nowrap',
                        }}
                      >
                        Rủi ro: {act.risk}
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Evidence Inspector Modal */}
          {selectedEvidence && (
            <div
              style={{
                position: 'fixed',
                inset: 0,
                backgroundColor: 'rgba(5, 8, 15, 0.85)',
                backdropFilter: 'blur(5px)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                zIndex: 10000,
                padding: '20px',
              }}
              onClick={(e) => {
                if (e.target === e.currentTarget) setSelectedEvidence(null);
              }}
            >
              <div
                style={{
                  backgroundColor: '#0f172a',
                  padding: '24px',
                  borderRadius: '12px',
                  maxWidth: '720px',
                  width: '100%',
                  maxHeight: '80vh',
                  overflowY: 'auto',
                  border: '1px solid #334155',
                  boxShadow: '0 25px 50px -12px rgba(0, 0, 0, 0.75)',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '16px' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                    <FileCode size={18} color="#38bdf8" />
                    <h4 style={{ margin: 0, color: '#f8fafc', fontSize: '15px' }}>
                      Chứng cứ đo kiểm: {selectedEvidence.id}
                    </h4>
                  </div>
                  <button
                    onClick={() => setSelectedEvidence(null)}
                    style={{
                      background: 'transparent',
                      border: 'none',
                      color: '#94a3b8',
                      cursor: 'pointer',
                      padding: '4px',
                      borderRadius: '4px',
                    }}
                    aria-label="Đóng"
                  >
                    <X size={18} />
                  </button>
                </div>

                <div style={{ fontSize: '12px', color: '#94a3b8', marginBottom: '12px', display: 'flex', gap: '16px', flexWrap: 'wrap' }}>
                  <div>
                    Template:{' '}
                    <code style={{ color: '#38bdf8', fontFamily: 'var(--font-mono)' }}>
                      {selectedEvidence.query_template_id}
                    </code>
                  </div>
                  <div>
                    Checksum:{' '}
                    <code style={{ color: '#94a3b8', fontFamily: 'var(--font-mono)' }}>
                      {selectedEvidence.checksum.slice(0, 16)}...
                    </code>
                  </div>
                </div>

                <div style={{ position: 'relative' }}>
                  <button
                    onClick={() => handleCopyExcerpt(selectedEvidence.redacted_excerpt, selectedEvidence.id)}
                    style={{
                      position: 'absolute',
                      right: '10px',
                      top: '10px',
                      background: '#151f32',
                      border: '1px solid #334155',
                      borderRadius: '4px',
                      padding: '4px 8px',
                      color: '#cbd5e1',
                      fontSize: '11px',
                      cursor: 'pointer',
                      display: 'flex',
                      alignItems: 'center',
                      gap: '4px',
                    }}
                  >
                    {copiedId === selectedEvidence.id ? <Check size={12} color="#10b981" /> : <Copy size={12} />}
                    <span>{copiedId === selectedEvidence.id ? 'Đã chép' : 'Sao chép'}</span>
                  </button>

                  <pre
                    style={{
                      backgroundColor: '#090d16',
                      padding: '16px',
                      borderRadius: '8px',
                      color: '#38bdf8',
                      fontSize: '12px',
                      fontFamily: 'var(--font-mono)',
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-all',
                      border: '1px solid #1e293b',
                      margin: 0,
                    }}
                  >
                    {selectedEvidence.redacted_excerpt}
                  </pre>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
