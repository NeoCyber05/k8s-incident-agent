import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  Activity,
  Flame,
  Zap,
  Sliders,
  ShieldAlert,
  CheckCircle2,
  AlertTriangle,
  Search,
  ArrowRight,
  Radio,
  RotateCw,
  X,
  Server,
  Clock,
  Filter,
} from 'lucide-react';
import { fetchAlerts, triggerSimulation } from '../../api/client';
import { useEventStream } from '../../api/sse';
import { BenchmarkSimulationModal } from './BenchmarkSimulationModal';

export const AlertListPage: React.FC = () => {
  const [severity, setSeverity] = useState<string>('');
  const [status, setStatus] = useState<string>('');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [simulating, setSimulating] = useState(false);
  const [simMessage, setSimMessage] = useState<string | null>(null);
  const [isBenchmarkModalOpen, setIsBenchmarkModalOpen] = useState(false);

  const { data, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ['alerts', { severity, status }],
    queryFn: () => fetchAlerts({ severity: severity || undefined, status: status || undefined }),
  });

  // Listen for real-time alert updates via Server-Sent Events
  useEventStream(['alert'], () => {
    refetch();
  });

  const handleSimulate = async (mode: 'instant' | 'high_error') => {
    setSimulating(true);
    setSimMessage(null);
    try {
      const res = await triggerSimulation(mode);
      setSimMessage(res.message);
      refetch();
    } catch (err) {
      setSimMessage(`Lỗi mô phỏng: ${(err as Error).message}`);
    } finally {
      setTimeout(() => setSimulating(false), 3000);
    }
  };

  const rawItems = data?.items || [];
  const filteredItems = rawItems.filter((alert) => {
    if (!searchQuery.trim()) return true;
    const query = searchQuery.toLowerCase();
    return (
      alert.alert_name.toLowerCase().includes(query) ||
      alert.service.toLowerCase().includes(query) ||
      alert.fingerprint.toLowerCase().includes(query) ||
      (alert.annotations.summary && alert.annotations.summary.toLowerCase().includes(query))
    );
  });

  const totalFiring = rawItems.filter((a) => a.status === 'FIRING').length;
  const totalCritical = rawItems.filter((a) => a.severity === 'critical').length;
  const totalResolved = rawItems.filter((a) => a.status === 'RESOLVED').length;

  return (
    <div style={{ minHeight: '100vh', backgroundColor: '#090d16', padding: '32px 24px', color: '#f8fafc' }}>
      <div style={{ maxWidth: '1280px', margin: '0 auto' }}>
        {/* Top Navigation / App Header */}
        <header
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'flex-start',
            marginBottom: '28px',
            flexWrap: 'wrap',
            gap: '20px',
            borderBottom: '1px solid #1e293b',
            paddingBottom: '24px',
          }}
        >
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '6px' }}>
              <div
                style={{
                  width: '32px',
                  height: '32px',
                  borderRadius: '8px',
                  backgroundColor: 'rgba(37, 99, 235, 0.15)',
                  border: '1px solid rgba(59, 130, 246, 0.35)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  color: '#38bdf8',
                }}
              >
                <Activity size={18} />
              </div>
              <h1 style={{ margin: 0, fontSize: '22px', fontWeight: 700, color: '#f8fafc', letterSpacing: '-0.02em' }}>
                AIOps — Alert & RCA Workspace
              </h1>
              <span
                style={{
                  fontSize: '11px',
                  fontWeight: 600,
                  padding: '2px 8px',
                  borderRadius: '4px',
                  backgroundColor: 'rgba(16, 185, 129, 0.12)',
                  color: '#10b981',
                  border: '1px solid rgba(16, 185, 129, 0.25)',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '5px',
                }}
              >
                <span
                  style={{
                    width: '6px',
                    height: '6px',
                    borderRadius: '50%',
                    backgroundColor: '#10b981',
                  }}
                  className="status-pulse-success"
                />
                Live Telemetry
              </span>
            </div>
            <p style={{ margin: 0, color: '#94a3b8', fontSize: '14px', maxWidth: '640px' }}>
              Hệ thống giám sát sự cố phân tán, suy luận nguyên nhân gốc bằng LLM có cơ sở chứng cứ và điều phối vận hành.
            </p>
          </div>

          {/* Action Hub */}
          <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' }}>
            {/* AIOpsLab Benchmark Hub Button */}
            <button
              onClick={() => setIsBenchmarkModalOpen(true)}
              style={{
                background: 'linear-gradient(135deg, #1e3a8a 0%, #1e293b 100%)',
                color: '#f8fafc',
                border: '1px solid #3b82f6',
                borderRadius: '8px',
                padding: '9px 16px',
                fontSize: '13px',
                fontWeight: 600,
                cursor: 'pointer',
                display: 'flex',
                alignItems: 'center',
                gap: '8px',
                boxShadow: '0 4px 12px rgba(37, 99, 235, 0.15)',
                transition: 'all 0.15s ease',
              }}
              title="Khởi chạy các bài toán mô phỏng sự cố từ bộ kiểm chuẩn AIOpsLab"
            >
              <Sliders size={16} color="#38bdf8" />
              <span>Mô phỏng Benchmark AIOpsLab</span>
            </button>

            {/* High Error Simulator */}
            <button
              onClick={() => handleSimulate('high_error')}
              disabled={simulating}
              style={{
                background: '#dc2626',
                color: '#ffffff',
                border: '1px solid #ef4444',
                borderRadius: '8px',
                padding: '9px 14px',
                fontSize: '13px',
                fontWeight: 600,
                cursor: simulating ? 'not-allowed' : 'pointer',
                opacity: simulating ? 0.7 : 1,
                display: 'flex',
                alignItems: 'center',
                gap: '7px',
                transition: 'all 0.15s ease',
              }}
              title="Kích hoạt lỗi tỷ lệ cao trên Sample Service để Prometheus kích hoạt cảnh báo"
            >
              <Flame size={15} />
              <span>{simulating ? 'Đang kích hoạt...' : 'Mô phỏng lỗi Sample'}</span>
            </button>

            {/* Instant Webhook Simulation */}
            <button
              onClick={() => handleSimulate('instant')}
              disabled={simulating}
              style={{
                background: '#4f46e5',
                color: '#ffffff',
                border: '1px solid #6366f1',
                borderRadius: '8px',
                padding: '9px 14px',
                fontSize: '13px',
                fontWeight: 600,
                cursor: simulating ? 'not-allowed' : 'pointer',
                opacity: simulating ? 0.7 : 1,
                display: 'flex',
                alignItems: 'center',
                gap: '7px',
                transition: 'all 0.15s ease',
              }}
              title="Gửi ngay một sự cố giả lập qua Webhook Alertmanager để kích hoạt chu trình RCA"
            >
              <Zap size={15} />
              <span>Bắn cảnh báo tức thì</span>
            </button>

            {/* Refresh button */}
            <button
              onClick={() => refetch()}
              disabled={isFetching}
              style={{
                background: '#151f32',
                color: '#94a3b8',
                border: '1px solid #1e293b',
                borderRadius: '8px',
                padding: '9px 11px',
                cursor: 'pointer',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
              title="Làm mới danh sách"
            >
              <RotateCw size={16} className={isFetching ? 'status-pulse-success' : ''} />
            </button>
          </div>
        </header>

        {/* Telemetry KPI Summary Cards */}
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
            gap: '16px',
            marginBottom: '24px',
          }}
        >
          <div
            style={{
              backgroundColor: '#0f172a',
              border: '1px solid #1e293b',
              borderRadius: '10px',
              padding: '16px 20px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <div>
              <div style={{ fontSize: '12px', color: '#64748b', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.04em' }}>
                Tổng số cảnh báo
              </div>
              <div style={{ fontSize: '24px', fontWeight: 700, color: '#f8fafc', marginTop: '4px' }}>
                {rawItems.length}
              </div>
            </div>
            <div
              style={{
                width: '40px',
                height: '40px',
                borderRadius: '8px',
                backgroundColor: '#151f32',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: '#94a3b8',
              }}
            >
              <Server size={20} />
            </div>
          </div>

          <div
            style={{
              backgroundColor: '#0f172a',
              border: totalFiring > 0 ? '1px solid rgba(244, 63, 94, 0.4)' : '1px solid #1e293b',
              borderRadius: '10px',
              padding: '16px 20px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <div>
              <div style={{ fontSize: '12px', color: '#f43f5e', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.04em' }}>
                Đang Firing
              </div>
              <div style={{ fontSize: '24px', fontWeight: 700, color: '#f43f5e', marginTop: '4px' }}>
                {totalFiring}
              </div>
            </div>
            <div
              style={{
                width: '40px',
                height: '40px',
                borderRadius: '8px',
                backgroundColor: 'rgba(244, 63, 94, 0.12)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: '#f43f5e',
              }}
            >
              <ShieldAlert size={20} />
            </div>
          </div>

          <div
            style={{
              backgroundColor: '#0f172a',
              border: '1px solid #1e293b',
              borderRadius: '10px',
              padding: '16px 20px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <div>
              <div style={{ fontSize: '12px', color: '#f59e0b', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.04em' }}>
                Mức độ Critical
              </div>
              <div style={{ fontSize: '24px', fontWeight: 700, color: '#f59e0b', marginTop: '4px' }}>
                {totalCritical}
              </div>
            </div>
            <div
              style={{
                width: '40px',
                height: '40px',
                borderRadius: '8px',
                backgroundColor: 'rgba(245, 158, 11, 0.12)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: '#f59e0b',
              }}
            >
              <AlertTriangle size={20} />
            </div>
          </div>

          <div
            style={{
              backgroundColor: '#0f172a',
              border: '1px solid #1e293b',
              borderRadius: '10px',
              padding: '16px 20px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <div>
              <div style={{ fontSize: '12px', color: '#10b981', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.04em' }}>
                Đã phục hồi (Resolved)
              </div>
              <div style={{ fontSize: '24px', fontWeight: 700, color: '#10b981', marginTop: '4px' }}>
                {totalResolved}
              </div>
            </div>
            <div
              style={{
                width: '40px',
                height: '40px',
                borderRadius: '8px',
                backgroundColor: 'rgba(16, 185, 129, 0.12)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: '#10b981',
              }}
            >
              <CheckCircle2 size={20} />
            </div>
          </div>
        </div>

        {/* Operational feedback banner */}
        {simMessage && (
          <div
            style={{
              background: '#0c1a32',
              color: '#93c5fd',
              padding: '14px 18px',
              borderRadius: '8px',
              marginBottom: '20px',
              fontSize: '13px',
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              border: '1px solid #1d4ed8',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
              <Radio size={16} color="#38bdf8" />
              <span>{simMessage}</span>
            </div>
            <button
              onClick={() => setSimMessage(null)}
              style={{
                background: 'transparent',
                border: 'none',
                color: '#64748b',
                cursor: 'pointer',
                padding: '4px',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
              aria-label="Đóng thông báo"
            >
              <X size={16} />
            </button>
          </div>
        )}

        {/* Filter and Search Bar */}
        <div
          style={{
            backgroundColor: '#0f172a',
            border: '1px solid #1e293b',
            borderRadius: '10px',
            padding: '14px 18px',
            marginBottom: '20px',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: '14px',
          }}
        >
          {/* Search box */}
          <div
            style={{
              position: 'relative',
              flex: '1 1 280px',
              maxWidth: '420px',
            }}
          >
            <div
              style={{
                position: 'absolute',
                left: '12px',
                top: '50%',
                transform: 'translateY(-50%)',
                color: '#64748b',
                pointerEvents: 'none',
                display: 'flex',
              }}
            >
              <Search size={16} />
            </div>
            <input
              type="text"
              placeholder="Tìm theo tên sự cố, dịch vụ, fingerprint..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              style={{
                width: '100%',
                backgroundColor: '#090d16',
                border: '1px solid #1e293b',
                borderRadius: '6px',
                padding: '8px 12px 8px 36px',
                color: '#f8fafc',
                fontSize: '13px',
                outline: 'none',
              }}
            />
            {searchQuery && (
              <button
                onClick={() => setSearchQuery('')}
                style={{
                  position: 'absolute',
                  right: '8px',
                  top: '50%',
                  transform: 'translateY(-50%)',
                  background: 'transparent',
                  border: 'none',
                  color: '#64748b',
                  cursor: 'pointer',
                  padding: '2px',
                }}
              >
                <X size={14} />
              </button>
            )}
          </div>

          {/* Select filters */}
          <div style={{ display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '6px', color: '#64748b', fontSize: '13px' }}>
              <Filter size={14} />
              <span>Bộ lọc:</span>
            </div>

            <select
              value={severity}
              onChange={(e) => setSeverity(e.target.value)}
              style={{
                background: '#090d16',
                color: '#f8fafc',
                border: '1px solid #1e293b',
                borderRadius: '6px',
                padding: '8px 12px',
                fontSize: '13px',
                cursor: 'pointer',
                outline: 'none',
              }}
            >
              <option value="">Tất cả mức độ</option>
              <option value="critical">Critical</option>
              <option value="warning">Warning</option>
              <option value="info">Info</option>
            </select>

            <select
              value={status}
              onChange={(e) => setStatus(e.target.value)}
              style={{
                background: '#090d16',
                color: '#f8fafc',
                border: '1px solid #1e293b',
                borderRadius: '6px',
                padding: '8px 12px',
                fontSize: '13px',
                cursor: 'pointer',
                outline: 'none',
              }}
            >
              <option value="">Tất cả trạng thái</option>
              <option value="FIRING">Đang Firing</option>
              <option value="RESOLVED">Đã Resolved</option>
            </select>
          </div>
        </div>

        {/* Loading / Error States */}
        {isLoading && (
          <div
            style={{
              padding: '40px',
              textAlign: 'center',
              backgroundColor: '#0f172a',
              borderRadius: '10px',
              border: '1px solid #1e293b',
              color: '#94a3b8',
              fontSize: '14px',
            }}
          >
            Đang tải dữ liệu cảnh báo từ hệ thống...
          </div>
        )}

        {error && (
          <div
            style={{
              padding: '24px',
              backgroundColor: 'rgba(244, 63, 94, 0.1)',
              border: '1px solid rgba(244, 63, 94, 0.3)',
              borderRadius: '10px',
              color: '#f43f5e',
              fontSize: '14px',
              display: 'flex',
              alignItems: 'center',
              gap: '12px',
            }}
          >
            <AlertTriangle size={20} />
            <span>Lỗi tải danh sách sự cố: {(error as Error).message}</span>
          </div>
        )}

        {/* Alert Table */}
        {!isLoading && !error && (
          <div
            style={{
              backgroundColor: '#0f172a',
              borderRadius: '10px',
              border: '1px solid #1e293b',
              overflow: 'hidden',
              boxShadow: '0 4px 20px rgba(0, 0, 0, 0.25)',
            }}
          >
            <table style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'left', fontSize: '13px' }}>
              <thead>
                <tr style={{ backgroundColor: '#0b1324', borderBottom: '1px solid #1e293b', color: '#64748b' }}>
                  <th style={{ padding: '14px 18px', fontWeight: 600, fontSize: '11px', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                    Trạng thái
                  </th>
                  <th style={{ padding: '14px 18px', fontWeight: 600, fontSize: '11px', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                    Mức độ
                  </th>
                  <th style={{ padding: '14px 18px', fontWeight: 600, fontSize: '11px', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                    Tên sự cố
                  </th>
                  <th style={{ padding: '14px 18px', fontWeight: 600, fontSize: '11px', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                    Dịch vụ
                  </th>
                  <th style={{ padding: '14px 18px', fontWeight: 600, fontSize: '11px', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                    Tóm tắt sự cố
                  </th>
                  <th style={{ padding: '14px 18px', fontWeight: 600, fontSize: '11px', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                    Bắt đầu
                  </th>
                  <th style={{ padding: '14px 18px', fontWeight: 600, fontSize: '11px', textTransform: 'uppercase', letterSpacing: '0.05em', textAlign: 'right' }}>
                    Hành động
                  </th>
                </tr>
              </thead>
              <tbody>
                {filteredItems.length === 0 ? (
                  <tr>
                    <td colSpan={7} style={{ padding: '48px 24px', textAlign: 'center', color: '#64748b' }}>
                      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '10px' }}>
                        <ShieldAlert size={28} color="#475569" />
                        <div>Không có sự cố nào phù hợp.</div>
                        <div style={{ fontSize: '12px', color: '#475569' }}>
                          Bấm nút "Mô phỏng Benchmark AIOpsLab" hoặc "Bắn cảnh báo tức thì" để tạo kịch bản thử nghiệm.
                        </div>
                      </div>
                    </td>
                  </tr>
                ) : (
                  filteredItems.map((alert) => {
                    const isFiring = alert.status === 'FIRING';
                    const isCritical = alert.severity === 'critical';
                    const isBenchmark = Boolean(alert.labels?.benchmark_suite || alert.alert_name.startsWith('AIOpsLab'));

                    return (
                      <tr
                        key={alert.id}
                        style={{
                          borderBottom: '1px solid #151f32',
                          transition: 'background-color 0.15s ease',
                          backgroundColor: 'transparent',
                        }}
                        onMouseEnter={(e) => (e.currentTarget.style.backgroundColor = '#131e33')}
                        onMouseLeave={(e) => (e.currentTarget.style.backgroundColor = 'transparent')}
                      >
                        {/* Status */}
                        <td style={{ padding: '14px 18px', whiteSpace: 'nowrap' }}>
                          <span
                            style={{
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: '6px',
                              padding: '3px 9px',
                              borderRadius: '4px',
                              fontSize: '11px',
                              fontWeight: 600,
                              backgroundColor: isFiring ? 'rgba(244, 63, 94, 0.12)' : 'rgba(16, 185, 129, 0.12)',
                              color: isFiring ? '#f43f5e' : '#10b981',
                              border: `1px solid ${isFiring ? 'rgba(244, 63, 94, 0.3)' : 'rgba(16, 185, 129, 0.3)'}`,
                            }}
                          >
                            <span
                              style={{
                                width: '6px',
                                height: '6px',
                                borderRadius: '50%',
                                backgroundColor: isFiring ? '#f43f5e' : '#10b981',
                              }}
                              className={isFiring ? 'status-pulse-danger' : ''}
                            />
                            {alert.status}
                          </span>
                        </td>

                        {/* Severity */}
                        <td style={{ padding: '14px 18px', whiteSpace: 'nowrap' }}>
                          <span
                            style={{
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: '4px',
                              fontWeight: 600,
                              fontSize: '12px',
                              color: isCritical ? '#f43f5e' : alert.severity === 'warning' ? '#f59e0b' : '#38bdf8',
                            }}
                          >
                            {alert.severity.toUpperCase()}
                          </span>
                        </td>

                        {/* Alert Name */}
                        <td style={{ padding: '14px 18px' }}>
                          <div style={{ fontWeight: 600, color: '#f8fafc', display: 'flex', alignItems: 'center', gap: '8px' }}>
                            <span>{alert.alert_name}</span>
                            {isBenchmark && (
                              <span
                                style={{
                                  fontSize: '10px',
                                  padding: '1px 5px',
                                  borderRadius: '3px',
                                  backgroundColor: 'rgba(56, 189, 248, 0.12)',
                                  color: '#38bdf8',
                                  border: '1px solid rgba(56, 189, 248, 0.25)',
                                  fontFamily: 'var(--font-mono)',
                                }}
                              >
                                AIOpsLab
                              </span>
                            )}
                          </div>
                          <div style={{ fontSize: '11px', color: '#64748b', marginTop: '2px', fontFamily: 'var(--font-mono)' }}>
                            {alert.fingerprint}
                          </div>
                        </td>

                        {/* Service */}
                        <td style={{ padding: '14px 18px' }}>
                          <code
                            style={{
                              color: '#93c5fd',
                              backgroundColor: '#090d16',
                              padding: '2px 8px',
                              borderRadius: '4px',
                              border: '1px solid #1e293b',
                              fontSize: '12px',
                              fontFamily: 'var(--font-mono)',
                            }}
                          >
                            {alert.service}
                          </code>
                        </td>

                        {/* Summary */}
                        <td style={{ padding: '14px 18px', color: '#cbd5e1', maxWidth: '340px' }}>
                          <div
                            style={{
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                              whiteSpace: 'nowrap',
                            }}
                            title={alert.annotations.summary || ''}
                          >
                            {alert.annotations.summary || 'Chưa có mô tả chi tiết'}
                          </div>
                        </td>

                        {/* Started At */}
                        <td style={{ padding: '14px 18px', color: '#64748b', fontSize: '12px', whiteSpace: 'nowrap' }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: '5px' }}>
                            <Clock size={13} />
                            <span>{new Date(alert.starts_at).toLocaleTimeString()}</span>
                          </div>
                        </td>

                        {/* Action */}
                        <td style={{ padding: '14px 18px', textAlign: 'right', whiteSpace: 'nowrap' }}>
                          <Link
                            to={`/alerts/${alert.id}`}
                            style={{
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: '5px',
                              color: '#38bdf8',
                              textDecoration: 'none',
                              fontWeight: 600,
                              fontSize: '12px',
                              padding: '6px 12px',
                              borderRadius: '6px',
                              backgroundColor: 'rgba(56, 189, 248, 0.08)',
                              border: '1px solid rgba(56, 189, 248, 0.25)',
                              transition: 'all 0.15s ease',
                            }}
                          >
                            <span>Xem RCA</span>
                            <ArrowRight size={13} />
                          </Link>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Benchmark Simulation Modal */}
      {isBenchmarkModalOpen && (
        <BenchmarkSimulationModal
          isOpen={isBenchmarkModalOpen}
          onClose={() => setIsBenchmarkModalOpen(false)}
          onSimulationTriggered={() => {
            refetch();
          }}
        />
      )}
    </div>
  );
};
