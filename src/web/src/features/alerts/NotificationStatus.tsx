import React from 'react';
import { Send, CheckCircle2, AlertCircle, RotateCw, Clock } from 'lucide-react';
import { NotificationStatusInfo } from '../../api/types';

interface Props {
  notification?: NotificationStatusInfo;
}

export const NotificationStatus: React.FC<Props> = ({ notification }) => {
  if (!notification) {
    return (
      <div
        style={{
          padding: '18px 20px',
          backgroundColor: '#0f172a',
          borderRadius: '10px',
          border: '1px solid #1e293b',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '8px' }}>
          <Send size={15} color="#64748b" />
          <h4 style={{ margin: 0, color: '#94a3b8', fontSize: '13px', fontWeight: 600 }}>
            Thông báo Telegram
          </h4>
        </div>
        <span style={{ fontSize: '12px', color: '#64748b' }}>Chưa có thông báo nào được gửi</span>
      </div>
    );
  }

  const getStateBadge = (state: string) => {
    switch (state) {
      case 'SENT':
        return {
          bg: 'rgba(16, 185, 129, 0.12)',
          color: '#10b981',
          border: 'rgba(16, 185, 129, 0.35)',
          icon: <CheckCircle2 size={13} />,
        };
      case 'RETRYING':
        return {
          bg: 'rgba(245, 158, 11, 0.12)',
          color: '#f59e0b',
          border: 'rgba(245, 158, 11, 0.35)',
          icon: <RotateCw size={13} className="status-pulse-success" />,
        };
      case 'FAILED':
        return {
          bg: 'rgba(244, 63, 94, 0.12)',
          color: '#f43f5e',
          border: 'rgba(244, 63, 94, 0.35)',
          icon: <AlertCircle size={13} />,
        };
      default:
        return {
          bg: 'rgba(37, 99, 235, 0.12)',
          color: '#38bdf8',
          border: 'rgba(37, 99, 235, 0.35)',
          icon: <Send size={13} />,
        };
    }
  };

  const badge = getStateBadge(notification.state);

  return (
    <div
      style={{
        padding: '20px',
        backgroundColor: '#0f172a',
        borderRadius: '10px',
        border: '1px solid #1e293b',
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '14px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <Send size={16} color="#38bdf8" />
          <h4 style={{ margin: 0, color: '#f8fafc', fontSize: '14px', fontWeight: 600 }}>
            Thông báo Telegram
          </h4>
        </div>

        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: '5px',
            padding: '3px 8px',
            borderRadius: '4px',
            fontSize: '11px',
            fontWeight: 600,
            backgroundColor: badge.bg,
            color: badge.color,
            border: `1px solid ${badge.border}`,
          }}
        >
          {badge.icon}
          <span>{notification.state}</span>
        </span>
      </div>

      <div style={{ fontSize: '12px', color: '#94a3b8', display: 'grid', gap: '8px' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid #151f32', paddingBottom: '6px' }}>
          <span style={{ color: '#64748b' }}>Số lần thử gửi:</span>
          <span style={{ color: '#cbd5e1', fontWeight: 500 }}>{notification.attempt}</span>
        </div>

        {notification.provider_message_id && (
          <div style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid #151f32', paddingBottom: '6px' }}>
            <span style={{ color: '#64748b' }}>Message ID:</span>
            <code style={{ color: '#38bdf8', fontFamily: 'var(--font-mono)' }}>{notification.provider_message_id}</code>
          </div>
        )}

        {notification.last_error && (
          <div
            style={{
              padding: '8px 10px',
              backgroundColor: 'rgba(244, 63, 94, 0.1)',
              borderRadius: '6px',
              border: '1px solid rgba(244, 63, 94, 0.25)',
              color: '#f87171',
              fontSize: '11px',
            }}
          >
            Lỗi gửi tin: {notification.last_error}
          </div>
        )}

        <div style={{ display: 'flex', alignItems: 'center', gap: '5px', color: '#64748b', fontSize: '11px', marginTop: '2px' }}>
          <Clock size={12} />
          <span>Cập nhật lúc: {new Date(notification.updated_at).toLocaleTimeString()}</span>
        </div>
      </div>
    </div>
  );
};
