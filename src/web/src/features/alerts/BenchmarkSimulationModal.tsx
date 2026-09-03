import React, { useState, useEffect } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  X,
  Play,
  Cpu,
  Database,
  Network,
  Layers,
  Server,
  AlertTriangle,
  CheckCircle2,
  RefreshCw,
  Sliders,
  ShieldAlert,
} from 'lucide-react';
import { fetchBenchmarkScenarios, triggerBenchmarkSimulation } from '../../api/client';
import { BenchmarkScenario } from '../../api/types';

interface Props {
  isOpen: boolean;
  onClose: () => void;
  onSimulationTriggered: () => void;
}

export const BenchmarkSimulationModal: React.FC<Props> = ({
  isOpen,
  onClose,
  onSimulationTriggered,
}) => {
  const [selectedScenarioId, setSelectedScenarioId] = useState<string>('');
  const [selectedApp, setSelectedApp] = useState<string>('all');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [feedback, setFeedback] = useState<{ type: 'success' | 'error'; message: string } | null>(null);

  const { data, isLoading, error } = useQuery({
    queryKey: ['benchmark-scenarios'],
    queryFn: fetchBenchmarkScenarios,
    enabled: isOpen,
  });

  const scenarios: BenchmarkScenario[] = data?.items || [];

  useEffect(() => {
    if (scenarios.length > 0 && !selectedScenarioId) {
      setSelectedScenarioId(scenarios[0].id);
    }
  }, [scenarios, selectedScenarioId]);

  if (!isOpen) return null;

  const appCategories = ['all', ...Array.from(new Set(scenarios.map((s) => s.app)))];

  const filteredScenarios = scenarios.filter((s) => {
    if (selectedApp === 'all') return true;
    return s.app === selectedApp;
  });

  const currentScenario = scenarios.find((s) => s.id === selectedScenarioId) || filteredScenarios[0];

  const handleSimulate = async () => {
    if (!currentScenario) return;
    setIsSubmitting(true);
    setFeedback(null);
    try {
      const res = await triggerBenchmarkSimulation(currentScenario.id);
      setFeedback({
        type: 'success',
        message: res.message,
      });
      onSimulationTriggered();
    } catch (err) {
      setFeedback({
        type: 'error',
        message: (err as Error).message || 'Kích hoạt mô phỏng benchmark thất bại.',
      });
    } finally {
      setIsSubmitting(false);
    }
  };

  const getFaultIcon = (faultType: string) => {
    if (faultType.includes('cpu')) return <Cpu size={16} color="#38bdf8" />;
    if (faultType.includes('mongo') || faultType.includes('auth')) return <Database size={16} color="#10b981" />;
    if (faultType.includes('port') || faultType.includes('network')) return <Network size={16} color="#a855f7" />;
    if (faultType.includes('pod')) return <Server size={16} color="#f43f5e" />;
    return <Layers size={16} color="#f59e0b" />;
  };

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        backgroundColor: 'rgba(5, 8, 15, 0.82)',
        backdropFilter: 'blur(6px)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        zIndex: 9999,
        padding: '20px',
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        style={{
          width: '100%',
          maxWidth: '880px',
          maxHeight: '90vh',
          backgroundColor: '#0f172a',
          border: '1px solid #334155',
          borderRadius: '12px',
          boxShadow: '0 25px 50px -12px rgba(0, 0, 0, 0.65)',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
        }}
      >
        {/* Header */}
        <div
          style={{
            padding: '20px 24px',
            borderBottom: '1px solid #1e293b',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            backgroundColor: '#111c30',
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
              <Sliders size={20} />
            </div>
            <div>
              <h2
                style={{
                  margin: 0,
                  fontSize: '17px',
                  fontWeight: 600,
                  color: '#f8fafc',
                  letterSpacing: '-0.01em',
                }}
              >
                Trung tâm Mô phỏng Benchmark AIOpsLab
              </h2>
              <p
                style={{
                  margin: '2px 0 0 0',
                  fontSize: '13px',
                  color: '#94a3b8',
                }}
              >
                Khởi tạo các sự cố phân tán dựa trên bộ kiểm chuẩn tiêu chuẩn AIOpsLab
              </p>
            </div>
          </div>

          <button
            onClick={onClose}
            style={{
              background: 'transparent',
              border: 'none',
              color: '#64748b',
              cursor: 'pointer',
              padding: '6px',
              borderRadius: '6px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              transition: 'color 0.15s, background 0.15s',
            }}
            aria-label="Đóng"
          >
            <X size={20} />
          </button>
        </div>

        {/* Filter categories */}
        <div
          style={{
            padding: '12px 24px',
            backgroundColor: '#090d16',
            borderBottom: '1px solid #1e293b',
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
            overflowX: 'auto',
          }}
        >
          <span style={{ fontSize: '12px', color: '#64748b', textTransform: 'uppercase', fontWeight: 600, letterSpacing: '0.05em', marginRight: '4px' }}>
            Hệ thống:
          </span>
          {appCategories.map((app) => (
            <button
              key={app}
              onClick={() => setSelectedApp(app)}
              style={{
                background: selectedApp === app ? '#2563eb' : '#1e293b',
                color: selectedApp === app ? '#ffffff' : '#94a3b8',
                border: selectedApp === app ? '1px solid #3b82f6' : '1px solid #334155',
                borderRadius: '6px',
                padding: '4px 12px',
                fontSize: '12px',
                fontWeight: 500,
                cursor: 'pointer',
                whiteSpace: 'nowrap',
                transition: 'all 0.15s',
              }}
            >
              {app === 'all' ? 'Tất cả ứng dụng' : app}
            </button>
          ))}
        </div>

        {/* Content Body: Split list & detail */}
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: '320px 1fr',
            flex: 1,
            overflow: 'hidden',
            minHeight: '380px',
          }}
        >
          {/* Left: Scenarios List */}
          <div
            style={{
              borderRight: '1px solid #1e293b',
              overflowY: 'auto',
              padding: '12px',
              display: 'flex',
              flexDirection: 'column',
              gap: '8px',
              backgroundColor: '#0c1424',
            }}
          >
            {isLoading && (
              <div style={{ padding: '24px', textAlign: 'center', color: '#64748b', fontSize: '13px' }}>
                Đang tải danh mục benchmark...
              </div>
            )}
            {error && (
              <div style={{ padding: '16px', color: '#f43f5e', fontSize: '13px' }}>
                Lỗi tải danh mục: {(error as Error).message}
              </div>
            )}
            {filteredScenarios.map((sc) => {
              const isSelected = sc.id === (currentScenario?.id || selectedScenarioId);
              return (
                <div
                  key={sc.id}
                  onClick={() => setSelectedScenarioId(sc.id)}
                  style={{
                    padding: '12px',
                    borderRadius: '8px',
                    cursor: 'pointer',
                    backgroundColor: isSelected ? '#17253d' : '#111c30',
                    border: isSelected ? '1px solid #38bdf8' : '1px solid #1e293b',
                    transition: 'all 0.15s',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '6px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                      {getFaultIcon(sc.fault_type)}
                      <span style={{ fontSize: '11px', color: '#94a3b8', fontWeight: 500 }}>
                        {sc.app}
                      </span>
                    </div>
                    <span
                      style={{
                        fontSize: '10px',
                        padding: '1px 6px',
                        borderRadius: '4px',
                        fontWeight: 600,
                        backgroundColor: sc.severity === 'critical' ? 'rgba(244, 63, 94, 0.15)' : 'rgba(245, 158, 11, 0.15)',
                        color: sc.severity === 'critical' ? '#f43f5e' : '#f59e0b',
                        border: `1px solid ${sc.severity === 'critical' ? 'rgba(244, 63, 94, 0.3)' : 'rgba(245, 158, 11, 0.3)'}`,
                      }}
                    >
                      {sc.severity}
                    </span>
                  </div>
                  <div
                    style={{
                      fontSize: '13px',
                      fontWeight: 600,
                      color: isSelected ? '#f8fafc' : '#cbd5e1',
                      lineHeight: '1.3',
                      marginBottom: '4px',
                    }}
                  >
                    {sc.name}
                  </div>
                  <div style={{ fontSize: '11px', color: '#64748b' }}>
                    Dịch vụ: <code style={{ color: '#93c5fd' }}>{sc.service}</code>
                  </div>
                </div>
              );
            })}
          </div>

          {/* Right: Selected Scenario Specification */}
          <div
            style={{
              padding: '24px',
              overflowY: 'auto',
              backgroundColor: '#0f172a',
              display: 'flex',
              flexDirection: 'column',
              gap: '20px',
            }}
          >
            {currentScenario ? (
              <>
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '8px' }}>
                    <span
                      style={{
                        fontSize: '11px',
                        fontWeight: 600,
                        padding: '2px 8px',
                        borderRadius: '4px',
                        backgroundColor: 'rgba(56, 189, 248, 0.1)',
                        color: '#38bdf8',
                        border: '1px solid rgba(56, 189, 248, 0.25)',
                      }}
                    >
                      AIOpsLab Suite
                    </span>
                    <span
                      style={{
                        fontSize: '11px',
                        fontWeight: 500,
                        color: '#94a3b8',
                      }}
                    >
                      Mã bài toán: <code style={{ color: '#e2e8f0' }}>{currentScenario.problem_id}</code>
                    </span>
                  </div>
                  <h3
                    style={{
                      margin: '0 0 10px 0',
                      fontSize: '18px',
                      fontWeight: 600,
                      color: '#f8fafc',
                    }}
                  >
                    {currentScenario.name}
                  </h3>
                  <p
                    style={{
                      margin: 0,
                      fontSize: '14px',
                      color: '#94a3b8',
                      lineHeight: '1.6',
                    }}
                  >
                    {currentScenario.description}
                  </p>
                </div>

                {/* Technical Specs Grid */}
                <div
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'repeat(2, 1fr)',
                    gap: '12px',
                    backgroundColor: '#151f32',
                    padding: '16px',
                    borderRadius: '8px',
                    border: '1px solid #1e293b',
                  }}
                >
                  <div>
                    <div style={{ fontSize: '11px', color: '#64748b', textTransform: 'uppercase', fontWeight: 600 }}>
                      Dịch vụ gặp lỗi
                    </div>
                    <div style={{ fontSize: '13px', color: '#f8fafc', fontWeight: 500, marginTop: '2px' }}>
                      <code style={{ color: '#38bdf8' }}>{currentScenario.service}</code>
                    </div>
                  </div>
                  <div>
                    <div style={{ fontSize: '11px', color: '#64748b', textTransform: 'uppercase', fontWeight: 600 }}>
                      Phân loại sự cố
                    </div>
                    <div style={{ fontSize: '13px', color: '#f8fafc', fontWeight: 500, marginTop: '2px' }}>
                      <code style={{ color: '#e2e8f0' }}>{currentScenario.fault_type}</code>
                    </div>
                  </div>
                  <div>
                    <div style={{ fontSize: '11px', color: '#64748b', textTransform: 'uppercase', fontWeight: 600 }}>
                      Giai đoạn đánh giá
                    </div>
                    <div style={{ fontSize: '13px', color: '#a855f7', fontWeight: 500, marginTop: '2px' }}>
                      {currentScenario.phase}
                    </div>
                  </div>
                  <div>
                    <div style={{ fontSize: '11px', color: '#64748b', textTransform: 'uppercase', fontWeight: 600 }}>
                      Mức độ nghiêm trọng
                    </div>
                    <div
                      style={{
                        fontSize: '13px',
                        fontWeight: 600,
                        marginTop: '2px',
                        color: currentScenario.severity === 'critical' ? '#f43f5e' : '#f59e0b',
                      }}
                    >
                      {currentScenario.severity.toUpperCase()}
                    </div>
                  </div>
                </div>

                {/* Ground Truth Root Cause Card */}
                <div
                  style={{
                    backgroundColor: '#0c1424',
                    border: '1px solid #1e293b',
                    borderRadius: '8px',
                    padding: '14px 16px',
                  }}
                >
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: '8px',
                      color: '#38bdf8',
                      fontSize: '12px',
                      fontWeight: 600,
                      marginBottom: '6px',
                    }}
                  >
                    <ShieldAlert size={15} />
                    <span>Nguyên nhân gốc đối sánh (Benchmark Ground Truth)</span>
                  </div>
                  <div style={{ fontSize: '13px', color: '#cbd5e1', lineHeight: '1.5', fontFamily: 'var(--font-mono)' }}>
                    {currentScenario.expected_root_cause}
                  </div>
                </div>

                {/* Feedback banner */}
                {feedback && (
                  <div
                    style={{
                      padding: '12px 16px',
                      borderRadius: '8px',
                      backgroundColor: feedback.type === 'success' ? 'rgba(16, 185, 129, 0.12)' : 'rgba(244, 63, 94, 0.12)',
                      border: `1px solid ${feedback.type === 'success' ? 'rgba(16, 185, 129, 0.35)' : 'rgba(244, 63, 94, 0.35)'}`,
                      color: feedback.type === 'success' ? '#34d399' : '#f87171',
                      fontSize: '13px',
                      display: 'flex',
                      alignItems: 'center',
                      gap: '10px',
                    }}
                  >
                    {feedback.type === 'success' ? <CheckCircle2 size={18} /> : <AlertTriangle size={18} />}
                    <span>{feedback.message}</span>
                  </div>
                )}
              </>
            ) : (
              <div style={{ padding: '32px', textAlign: 'center', color: '#64748b' }}>
                Chọn một kịch bản benchmark để xem chi tiết
              </div>
            )}
          </div>
        </div>

        {/* Footer controls */}
        <div
          style={{
            padding: '16px 24px',
            borderTop: '1px solid #1e293b',
            backgroundColor: '#111c30',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
          }}
        >
          <span style={{ fontSize: '12px', color: '#64748b' }}>
            Hệ thống sẽ kích hoạt chu trình thu thập bằng chứng và phân tích LLM RCA tự động.
          </span>

          <div style={{ display: 'flex', gap: '12px' }}>
            <button
              onClick={onClose}
              style={{
                padding: '8px 16px',
                borderRadius: '6px',
                backgroundColor: '#1e293b',
                color: '#cbd5e1',
                border: '1px solid #334155',
                fontSize: '13px',
                fontWeight: 500,
                cursor: 'pointer',
              }}
            >
              Đóng
            </button>

            <button
              onClick={handleSimulate}
              disabled={isSubmitting || !currentScenario}
              style={{
                padding: '8px 18px',
                borderRadius: '6px',
                backgroundColor: '#2563eb',
                color: '#ffffff',
                border: 'none',
                fontSize: '13px',
                fontWeight: 600,
                cursor: isSubmitting ? 'not-allowed' : 'pointer',
                opacity: isSubmitting ? 0.7 : 1,
                display: 'flex',
                alignItems: 'center',
                gap: '8px',
                transition: 'background 0.15s',
              }}
            >
              {isSubmitting ? (
                <>
                  <RefreshCw size={15} className="status-pulse-danger" />
                  <span>Đang kích hoạt...</span>
                </>
              ) : (
                <>
                  <Play size={15} />
                  <span>Kích hoạt Benchmark</span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
