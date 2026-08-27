import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { fetchAlerts } from '../../api/client';
import { useEventStream } from '../../api/sse';

export const AlertListPage: React.FC = () => {
  const [severity, setSeverity] = useState<string>('');
  const [status, setStatus] = useState<string>('');

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['alerts', { severity, status }],
    queryFn: () => fetchAlerts({ severity: severity || undefined, status: status || undefined }),
  });

  // Listen for real-time alert updates
  useEventStream(['alert'], () => {
    refetch();
  });

  return (
    <div style={{ maxWidth: '1200px', margin: '0 auto', padding: '32px 16px' }}>
      <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '24px' }}>
        <div>
          <h1 style={{ margin: '0 0 8px 0', fontSize: '24px', color: '#f8fafc' }}>
            AIOps — Alert & RCA Workspace
          </h1>
          <p style={{ margin: 0, color: '#94a3b8', fontSize: '14px' }}>
            Automated observability ingestion, evidence-grounded LLM RCA and incident dispatch.
          </p>
        </div>

        <div style={{ display: 'flex', gap: '12px' }}>
          <select
            value={severity}
            onChange={(e) => setSeverity(e.target.value)}
            style={{
              background: '#1e293b',
              color: '#f8fafc',
              border: '1px solid #334155',
              borderRadius: '6px',
              padding: '6px 12px',
            }}
          >
            <option value="">All Severities</option>
            <option value="critical">Critical</option>
            <option value="warning">Warning</option>
            <option value="info">Info</option>
          </select>

          <select
            value={status}
            onChange={(e) => setStatus(e.target.value)}
            style={{
              background: '#1e293b',
              color: '#f8fafc',
              border: '1px solid #334155',
              borderRadius: '6px',
              padding: '6px 12px',
            }}
          >
            <option value="">All Statuses</option>
            <option value="FIRING">Firing</option>
            <option value="RESOLVED">Resolved</option>
          </select>
        </div>
      </header>

      {isLoading && <div style={{ color: '#94a3b8' }}>Loading alerts...</div>}
      {error && <div style={{ color: '#ef4444' }}>Error loading alerts: {(error as Error).message}</div>}

      {data && (
        <div style={{ background: '#1e293b', borderRadius: '8px', border: '1px solid #334155', overflow: 'hidden' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'left', fontSize: '14px' }}>
            <thead>
              <tr style={{ background: '#0f172a', borderBottom: '1px solid #334155', color: '#94a3b8' }}>
                <th style={{ padding: '12px 16px' }}>Status</th>
                <th style={{ padding: '12px 16px' }}>Severity</th>
                <th style={{ padding: '12px 16px' }}>Alert Name</th>
                <th style={{ padding: '12px 16px' }}>Service</th>
                <th style={{ padding: '12px 16px' }}>Summary</th>
                <th style={{ padding: '12px 16px' }}>Started At</th>
                <th style={{ padding: '12px 16px' }}>Action</th>
              </tr>
            </thead>
            <tbody>
              {data.items.length === 0 ? (
                <tr>
                  <td colSpan={7} style={{ padding: '24px', textAlign: 'center', color: '#64748b' }}>
                    No alerts found. Trigger high error rate on sample-service to view firing alerts.
                  </td>
                </tr>
              ) : (
                data.items.map((alert) => (
                  <tr
                    key={alert.id}
                    style={{ borderBottom: '1px solid #334155', transition: 'background 0.15s' }}
                  >
                    <td style={{ padding: '12px 16px' }}>
                      <span
                        style={{
                          padding: '2px 8px',
                          borderRadius: '4px',
                          fontSize: '12px',
                          fontWeight: 600,
                          background: alert.status === 'FIRING' ? '#ef444420' : '#10b98120',
                          color: alert.status === 'FIRING' ? '#ef4444' : '#10b981',
                        }}
                      >
                        {alert.status}
                      </span>
                    </td>
                    <td style={{ padding: '12px 16px' }}>
                      <span
                        style={{
                          fontWeight: 600,
                          color: alert.severity === 'critical' ? '#ef4444' : '#f59e0b',
                        }}
                      >
                        {alert.severity}
                      </span>
                    </td>
                    <td style={{ padding: '12px 16px', fontWeight: 500, color: '#f8fafc' }}>
                      {alert.alert_name}
                    </td>
                    <td style={{ padding: '12px 16px', color: '#94a3b8' }}>
                      <code>{alert.service}</code> ({alert.environment})
                    </td>
                    <td style={{ padding: '12px 16px', color: '#cbd5e1', maxWidth: '300px' }}>
                      {alert.annotations.summary || '—'}
                    </td>
                    <td style={{ padding: '12px 16px', color: '#64748b', fontSize: '13px' }}>
                      {new Date(alert.starts_at).toLocaleTimeString()}
                    </td>
                    <td style={{ padding: '12px 16px' }}>
                      <Link
                        to={`/alerts/${alert.id}`}
                        style={{
                          color: '#38bdf8',
                          textDecoration: 'none',
                          fontWeight: 500,
                        }}
                      >
                        View RCA →
                      </Link>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
