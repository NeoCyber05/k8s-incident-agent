import React from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import {
  ArrowLeft,
  Server,
  Tag,
  FileText,
  AlertTriangle,
  RotateCw,
} from 'lucide-react';
import { fetchAlertDetail, reanalyzeAlert } from '../../api/client';
import { useEventStream } from '../../api/sse';
import { NotificationStatus } from './NotificationStatus';
import { RcaResult } from './RcaResult';

export const AlertDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const queryClient = useQueryClient();

  const { data: alert, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ['alert', id],
    queryFn: () => (id ? fetchAlertDetail(id) : Promise.reject('No ID')),
    enabled: !!id,
    refetchInterval: (query) => {
      const state = query.state.data?.latest_rca?.state;
      return state === 'QUEUED' || state === 'COLLECTING_CONTEXT' || state === 'ANALYZING' ? 3000 : false;
    },
  });

  // Re-fetch on SSE events
  useEventStream(['alert', 'rca', 'notification'], () => {
    refetch();
  });

  const reanalyzeMutation = useMutation({
    mutationFn: () => (id ? reanalyzeAlert(id) : Promise.reject('No ID')),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['alert', id] });
      refetch();
    },
  });

  if (isLoading) {
    return (
      <div style={{ minHeight: '100vh', backgroundColor: '#090d16', padding: '40px 24px', color: '#94a3b8' }}>
        <div style={{ maxWidth: '1280px', margin: '0 auto', textAlign: 'center' }}>
          Đang tải chi tiết sự cố và tiến trình phân tích...
        </div>
      </div>
    );
  }

  if (error || !alert) {
    return (
      <div style={{ minHeight: '100vh', backgroundColor: '#090d16', padding: '40px 24px' }}>
        <div
          style={{
            maxWidth: '1280px',
            margin: '0 auto',
            backgroundColor: 'rgba(244, 63, 94, 0.1)',
            border: '1px solid rgba(244, 63, 94, 0.3)',
            borderRadius: '10px',
            padding: '24px',
            color: '#f43f5e',
            display: 'flex',
            alignItems: 'center',
            gap: '12px',
          }}
        >
          <AlertTriangle size={20} />
          <span>Lỗi tải chi tiết sự cố: {(error as Error)?.message || 'Không tìm thấy sự cố'}</span>
        </div>
      </div>
    );
  }

  const isFiring = alert.status === 'FIRING';
  const isCritical = alert.severity === 'critical';
  const isBenchmark = Boolean(alert.labels?.benchmark_suite || alert.alert_name.startsWith('AIOpsLab'));

  return (
    <div style={{ minHeight: '100vh', backgroundColor: '#090d16', padding: '32px 24px', color: '#f8fafc' }}>
      <div style={{ maxWidth: '1280px', margin: '0 auto' }}>
        {/* Navigation Breadcrumb */}
        <div style={{ marginBottom: '20px' }}>
          <Link
            to="/"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: '6px',
              color: '#38bdf8',
              textDecoration: 'none',
              fontSize: '13px',
              fontWeight: 500,
              padding: '6px 12px',
              borderRadius: '6px',
              backgroundColor: '#0f172a',
              border: '1px solid #1e293b',
              transition: 'all 0.15s ease',
            }}
          >
            <ArrowLeft size={14} />
            <span>Quay lại danh sách sự cố</span>
          </Link>
        </div>

        {/* Header Incident Banner */}
        <header
          style={{
            backgroundColor: '#0f172a',
            borderRadius: '12px',
            border: '1px solid #1e293b',
            padding: '24px 28px',
            marginBottom: '24px',
            boxShadow: '0 4px 20px rgba(0, 0, 0, 0.25)',
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: '16px' }}>
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '12px', flexWrap: 'wrap', marginBottom: '8px' }}>
                <h1 style={{ margin: 0, fontSize: '24px', fontWeight: 700, color: '#f8fafc', letterSpacing: '-0.02em' }}>
                  {alert.alert_name}
                </h1>

                {/* Status Badge */}
                <span
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '6px',
                    padding: '3px 10px',
                    borderRadius: '4px',
                    fontSize: '12px',
                    fontWeight: 600,
                    backgroundColor: isFiring ? 'rgba(244, 63, 94, 0.12)' : 'rgba(16, 185, 129, 0.12)',
                    color: isFiring ? '#f43f5e' : '#10b981',
                    border: `1px solid ${isFiring ? 'rgba(244, 63, 94, 0.35)' : 'rgba(16, 185, 129, 0.35)'}`,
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

                {/* Severity Badge */}
                <span
                  style={{
                    fontSize: '12px',
                    fontWeight: 600,
                    padding: '3px 10px',
                    borderRadius: '4px',
                    backgroundColor: isCritical ? 'rgba(244, 63, 94, 0.12)' : 'rgba(245, 158, 11, 0.12)',
                    color: isCritical ? '#f43f5e' : '#f59e0b',
                    border: `1px solid ${isCritical ? 'rgba(244, 63, 94, 0.35)' : 'rgba(245, 158, 11, 0.35)'}`,
                  }}
                >
                  {alert.severity.toUpperCase()}
                </span>

                {isBenchmark && (
                  <span
                    style={{
                      fontSize: '11px',
                      fontWeight: 600,
                      padding: '3px 8px',
                      borderRadius: '4px',
                      backgroundColor: 'rgba(56, 189, 248, 0.12)',
                      color: '#38bdf8',
                      border: '1px solid rgba(56, 189, 248, 0.3)',
                    }}
                  >
                    AIOpsLab Benchmark
                  </span>
                )}
              </div>

              <div style={{ display: 'flex', alignItems: 'center', gap: '14px', flexWrap: 'wrap', color: '#94a3b8', fontSize: '13px' }}>
                <div>
                  Fingerprint: <code style={{ color: '#38bdf8', fontFamily: 'var(--font-mono)' }}>{alert.fingerprint}</code>
                </div>
                <div>
                  Dịch vụ: <code style={{ color: '#cbd5e1' }}>{alert.service}</code>
                </div>
              </div>
            </div>

            <button
              onClick={() => refetch()}
              disabled={isFetching}
              style={{
                background: '#151f32',
                color: '#cbd5e1',
                border: '1px solid #334155',
                borderRadius: '8px',
                padding: '8px 14px',
                fontSize: '12px',
                fontWeight: 500,
                cursor: 'pointer',
                display: 'flex',
                alignItems: 'center',
                gap: '6px',
              }}
            >
              <RotateCw size={14} className={isFetching ? 'status-pulse-success' : ''} />
              <span>Làm mới</span>
            </button>
          </div>
        </header>

        {/* Main Grid Content */}
        <div style={{ display: 'grid', gridTemplateColumns: '1.85fr 1fr', gap: '24px', alignItems: 'start' }}>
          {/* Left Column: Root Cause Analysis (RCA) Result */}
          <div>
            <RcaResult
              rcaRun={alert.latest_rca}
              onReanalyze={() => reanalyzeMutation.mutate()}
              isReanalyzing={reanalyzeMutation.isPending}
            />
          </div>

          {/* Right Column: Metadata & Telegram Dispatch Card */}
          <div style={{ display: 'grid', gap: '20px' }}>
            {/* Telegram Notification Card */}
            <NotificationStatus notification={alert.notification} />

            {/* Alert Metadata Card */}
            <div
              style={{
                padding: '20px',
                backgroundColor: '#0f172a',
                borderRadius: '10px',
                border: '1px solid #1e293b',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '14px' }}>
                <Server size={16} color="#38bdf8" />
                <h4 style={{ margin: 0, color: '#f8fafc', fontSize: '14px', fontWeight: 600 }}>
                  Thông tin sự cố
                </h4>
              </div>

              <div style={{ display: 'grid', gap: '10px', fontSize: '13px' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid #151f32', paddingBottom: '8px' }}>
                  <span style={{ color: '#64748b' }}>Mức độ:</span>
                  <strong style={{ color: isCritical ? '#f43f5e' : '#f59e0b' }}>
                    {alert.severity.toUpperCase()}
                  </strong>
                </div>

                <div style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid #151f32', paddingBottom: '8px' }}>
                  <span style={{ color: '#64748b' }}>Bắt đầu lúc:</span>
                  <span style={{ color: '#cbd5e1' }}>{new Date(alert.starts_at).toLocaleString()}</span>
                </div>

                {alert.ends_at && (
                  <div style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid #151f32', paddingBottom: '8px' }}>
                    <span style={{ color: '#64748b' }}>Khắc phục lúc:</span>
                    <span style={{ color: '#10b981' }}>{new Date(alert.ends_at).toLocaleString()}</span>
                  </div>
                )}

                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <span style={{ color: '#64748b' }}>Nhận cảnh báo lúc:</span>
                  <span style={{ color: '#cbd5e1' }}>{new Date(alert.received_at).toLocaleString()}</span>
                </div>
              </div>

              {/* Prometheus Labels Section */}
              <div style={{ marginTop: '20px', paddingTop: '16px', borderTop: '1px solid #1e293b' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '10px' }}>
                  <Tag size={14} color="#94a3b8" />
                  <h5 style={{ margin: 0, color: '#94a3b8', fontSize: '12px', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.04em' }}>
                    Prometheus Labels
                  </h5>
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
                  {Object.entries(alert.labels).map(([k, v]) => (
                    <span
                      key={k}
                      style={{
                        backgroundColor: '#090d16',
                        padding: '3px 8px',
                        borderRadius: '4px',
                        fontSize: '11px',
                        color: '#94a3b8',
                        border: '1px solid #1e293b',
                        fontFamily: 'var(--font-mono)',
                      }}
                    >
                      <span style={{ color: '#64748b' }}>{k}=</span>
                      <span style={{ color: '#38bdf8' }}>{v}</span>
                    </span>
                  ))}
                </div>
              </div>

              {/* Annotations Section */}
              {Object.keys(alert.annotations).length > 0 && (
                <div style={{ marginTop: '20px', paddingTop: '16px', borderTop: '1px solid #1e293b' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '10px' }}>
                    <FileText size={14} color="#94a3b8" />
                    <h5 style={{ margin: 0, color: '#94a3b8', fontSize: '12px', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.04em' }}>
                      Annotations & Ghi chú
                    </h5>
                  </div>
                  <div style={{ display: 'grid', gap: '8px', fontSize: '12px' }}>
                    {Object.entries(alert.annotations).map(([k, v]) => (
                      <div
                        key={k}
                        style={{
                          backgroundColor: '#090d16',
                          padding: '8px 10px',
                          borderRadius: '6px',
                          border: '1px solid #1e293b',
                        }}
                      >
                        <div style={{ color: '#64748b', fontWeight: 600, marginBottom: '2px', fontSize: '11px' }}>
                          {k}
                        </div>
                        <div style={{ color: '#cbd5e1', lineHeight: '1.4' }}>{v}</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
