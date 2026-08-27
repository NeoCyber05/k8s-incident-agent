import React from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { fetchAlertDetail, reanalyzeAlert } from '../../api/client';
import { useEventStream } from '../../api/sse';
import { NotificationStatus } from './NotificationStatus';
import { RcaResult } from './RcaResult';

export const AlertDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const queryClient = useQueryClient();

  const { data: alert, isLoading, error, refetch } = useQuery({
    queryKey: ['alert', id],
    queryFn: () => (id ? fetchAlertDetail(id) : Promise.reject('No ID')),
    enabled: !!id,
    refetchInterval: (query) => {
      // Poll faster if RCA is in progress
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
    return <div style={{ maxWidth: '1200px', margin: '32px auto', color: '#94a3b8' }}>Loading alert detail...</div>;
  }

  if (error || !alert) {
    return (
      <div style={{ maxWidth: '1200px', margin: '32px auto', color: '#ef4444' }}>
        Error loading alert: {(error as Error)?.message || 'Alert not found'}
      </div>
    );
  }

  return (
    <div style={{ maxWidth: '1200px', margin: '0 auto', padding: '32px 16px' }}>
      <div style={{ marginBottom: '16px' }}>
        <Link to="/" style={{ color: '#38bdf8', textDecoration: 'none', fontSize: '14px' }}>
          ← Back to Alert List
        </Link>
      </div>

      <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '24px' }}>
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
            <h1 style={{ margin: 0, fontSize: '24px', color: '#f8fafc' }}>{alert.alert_name}</h1>
            <span
              style={{
                padding: '2px 8px',
                borderRadius: '4px',
                fontSize: '12px',
                fontWeight: 600,
                background: alert.status === 'FIRING' ? '#ef444420' : '#10b98120',
                color: alert.status === 'FIRING' ? '#ef4444' : '#10b981',
                border: `1px solid ${alert.status === 'FIRING' ? '#ef444450' : '#10b98150'}`,
              }}
            >
              {alert.status}
            </span>
          </div>
          <p style={{ margin: '4px 0 0 0', color: '#94a3b8', fontSize: '14px' }}>
            Fingerprint: <code>{alert.fingerprint}</code> | Service: <code>{alert.service}</code> ({alert.environment})
          </p>
        </div>
      </header>

      <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', gap: '24px' }}>
        {/* Left Column: RCA Result */}
        <div>
          <RcaResult
            rcaRun={alert.latest_rca}
            onReanalyze={() => reanalyzeMutation.mutate()}
            isReanalyzing={reanalyzeMutation.isPending}
          />
        </div>

        {/* Right Column: Alert Metadata & Telegram Notification */}
        <div style={{ display: 'grid', gap: '24px', alignContent: 'start' }}>
          {/* Notification status */}
          <NotificationStatus notification={alert.notification} />

          {/* Metadata Card */}
          <div style={{ padding: '16px', background: '#1e293b', borderRadius: '8px', border: '1px solid #334155' }}>
            <h4 style={{ margin: '0 0 12px 0', color: '#f8fafc' }}>Alert Metadata</h4>
            <div style={{ display: 'grid', gap: '8px', fontSize: '13px' }}>
              <div>
                <span style={{ color: '#64748b' }}>Severity: </span>
                <strong style={{ color: alert.severity === 'critical' ? '#ef4444' : '#f59e0b' }}>
                  {alert.severity}
                </strong>
              </div>
              <div>
                <span style={{ color: '#64748b' }}>Started At: </span>
                <span style={{ color: '#cbd5e1' }}>{new Date(alert.starts_at).toLocaleString()}</span>
              </div>
              {alert.ends_at && (
                <div>
                  <span style={{ color: '#64748b' }}>Resolved At: </span>
                  <span style={{ color: '#10b981' }}>{new Date(alert.ends_at).toLocaleString()}</span>
                </div>
              )}
              <div>
                <span style={{ color: '#64748b' }}>Received At: </span>
                <span style={{ color: '#cbd5e1' }}>{new Date(alert.received_at).toLocaleString()}</span>
              </div>
            </div>

            {/* Labels */}
            <div style={{ marginTop: '16px' }}>
              <h5 style={{ margin: '0 0 8px 0', color: '#94a3b8' }}>Prometheus Labels</h5>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
                {Object.entries(alert.labels).map(([k, v]) => (
                  <span
                    key={k}
                    style={{
                      background: '#0f172a',
                      padding: '2px 6px',
                      borderRadius: '4px',
                      fontSize: '11px',
                      color: '#94a3b8',
                      border: '1px solid #334155',
                    }}
                  >
                    {k}={v}
                  </span>
                ))}
              </div>
            </div>

            {/* Annotations */}
            {Object.keys(alert.annotations).length > 0 && (
              <div style={{ marginTop: '16px' }}>
                <h5 style={{ margin: '0 0 8px 0', color: '#94a3b8' }}>Annotations</h5>
                <div style={{ display: 'grid', gap: '4px', fontSize: '12px', color: '#cbd5e1' }}>
                  {Object.entries(alert.annotations).map(([k, v]) => (
                    <div key={k}>
                      <span style={{ color: '#64748b' }}>{k}:</span> {v}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
