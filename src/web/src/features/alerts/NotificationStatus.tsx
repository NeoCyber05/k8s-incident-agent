import React from 'react';
import { NotificationStatusInfo } from '../../api/types';

interface Props {
  notification?: NotificationStatusInfo;
}

export const NotificationStatus: React.FC<Props> = ({ notification }) => {
  if (!notification) {
    return (
      <div style={{ padding: '12px', background: '#1e293b', borderRadius: '8px', border: '1px solid #334155' }}>
        <h4 style={{ margin: '0 0 8px 0', color: '#94a3b8' }}>Telegram Notification</h4>
        <span style={{ fontSize: '13px', color: '#64748b' }}>No notification dispatched yet</span>
      </div>
    );
  }

  const getStateColor = (state: string) => {
    switch (state) {
      case 'SENT':
        return '#10b981';
      case 'RETRYING':
        return '#f59e0b';
      case 'FAILED':
        return '#ef4444';
      default:
        return '#3b82f6';
    }
  };

  return (
    <div style={{ padding: '16px', background: '#1e293b', borderRadius: '8px', border: '1px solid #334155' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '8px' }}>
        <h4 style={{ margin: 0, color: '#f8fafc' }}>Telegram Notification</h4>
        <span
          style={{
            padding: '2px 8px',
            borderRadius: '4px',
            fontSize: '12px',
            fontWeight: 600,
            background: `${getStateColor(notification.state)}20`,
            color: getStateColor(notification.state),
            border: `1px solid ${getStateColor(notification.state)}50`,
          }}
        >
          {notification.state}
        </span>
      </div>

      <div style={{ fontSize: '13px', color: '#94a3b8', display: 'grid', gap: '4px' }}>
        <div>Attempts: {notification.attempt}</div>
        {notification.provider_message_id && (
          <div>Message ID: <code>{notification.provider_message_id}</code></div>
        )}
        {notification.last_error && (
          <div style={{ color: '#f87171', marginTop: '4px' }}>Error: {notification.last_error}</div>
        )}
        <div style={{ fontSize: '11px', color: '#64748b', marginTop: '4px' }}>
          Updated at: {new Date(notification.updated_at).toLocaleTimeString()}
        </div>
      </div>
    </div>
  );
};
