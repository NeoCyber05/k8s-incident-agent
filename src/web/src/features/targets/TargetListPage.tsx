import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ExternalLink, MessageSquareText, RefreshCw, Server } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { fetchTargets } from './api';
import type { OperationalTargetSummary } from '../../api/types';
import './targets.css';

function stateTone(state: string): StatusBadgeTone {
  const normalized = state.toLowerCase();
  if (normalized === 'ready') return 'success';
  if (normalized === 'degraded') return 'warning';
  if (normalized === 'failed') return 'danger';
  return 'info';
}

function resolveEndpoint(applicationId: string): { label: string; url: string } | null {
  if (applicationId === 'hotel-reservation') {
    return { label: 'Port 32010', url: 'http://localhost:32010' };
  }
  if (applicationId === 'social-network') {
    return { label: 'Port 32011', url: 'http://localhost:32011' };
  }
  return null;
}

export const TargetListPage: React.FC = () => {
  const { data: targets, isLoading, isError, error, refetch, isFetching } = useQuery<OperationalTargetSummary[], Error>({
    queryKey: ['targets'],
    queryFn: fetchTargets,
    refetchInterval: 10000,
  });

  return (
    <div className="targets-page">
      <PageHeader
        className="targets-page-header"
        eyebrow="AIOps-ITS · Fleet View"
        title="Mục tiêu vận hành"
        description="Theo dõi và quản lý các mục tiêu vận hành và workloads đang hoạt động."
        actions={
          <button
            type="button"
            className="target-endpoint-badge"
            onClick={() => void refetch()}
            disabled={isFetching}
            aria-label="Làm mới"
          >
            <RefreshCw size={14} className={isFetching ? 'spin' : ''} />
            Làm mới
          </button>
        }
      />

      {isLoading ? (
        <StatePanel state="loading" title="Đang tải danh sách mục tiêu..." />
      ) : isError ? (
        <StatePanel
          state="error"
          title="Không thể tải danh sách mục tiêu"
          description={error?.message ?? 'Đã xảy ra lỗi khi kết nối tới dịch vụ.'}
        />
      ) : !targets || targets.length === 0 ? (
        <StatePanel
          state="empty"
          title="Không có mục tiêu vận hành nào"
          description="Chưa ghi nhận mục tiêu vận hành nào đang hoạt động trong hệ thống."
        />
      ) : (
        <div className="targets-grid" data-testid="targets-grid">
          {targets.map((target) => {
            const endpoint = resolveEndpoint(target.application_id);
            return (
              <article key={target.target_id} className="target-card" data-testid={`target-card-${target.target_id}`}>
                <div className="target-card-header">
                  <div>
                    <h3 className="target-card-title">{target.target_id}</h3>
                    <p className="target-card-sub">{target.application_id}</p>
                  </div>
                  <StatusBadge tone={stateTone(target.observed_state)}>
                    {target.observed_state}
                  </StatusBadge>
                </div>

                <div className="target-card-meta">
                  <div className="target-meta-item">
                    <span className="target-meta-label">Namespace</span>
                    <span className="target-meta-value">{target.namespace}</span>
                  </div>
                  <div className="target-meta-item">
                    <span className="target-meta-label">Quan sát lúc</span>
                    <span className="target-meta-value">
                      {target.observed_at ? new Date(target.observed_at).toLocaleTimeString('vi-VN') : '—'}
                    </span>
                  </div>
                </div>

                {endpoint && (
                  <div className="target-meta-item">
                    <span className="target-meta-label">Endpoint dịch vụ</span>
                    <div className="target-endpoints-list">
                      <a
                        href={endpoint.url}
                        target="_blank"
                        rel="noreferrer"
                        className="target-endpoint-badge"
                        title={`Mở giao diện ${endpoint.label}`}
                      >
                        <Server size={12} />
                        {endpoint.label}
                        <ExternalLink size={11} />
                      </a>
                    </div>
                  </div>
                )}

                <div className="target-card-actions">
                  <Link
                    to={`/assistant?target=${encodeURIComponent(target.target_id)}`}
                    className="target-action-link"
                  >
                    <MessageSquareText size={14} />
                    Điều tra với Trợ lý AI
                  </Link>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
};
