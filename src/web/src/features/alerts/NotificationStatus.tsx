import React from 'react';
import { AlertTriangle, CheckCircle2, Clock3, MessageCircle, RotateCw } from 'lucide-react';
import { NotificationStatusInfo } from '../../api/types';

interface Props { notification?: NotificationStatusInfo; }

const toneForState = (state: NotificationStatusInfo['state']) => {
  if (state === 'SENT') return 'success';
  if (state === 'FAILED') return 'danger';
  if (state === 'RETRYING') return 'warning';
  return 'info';
};

export const NotificationStatus: React.FC<Props> = ({ notification }) => (
  <section className="panel" aria-labelledby="notification-title">
    <div className="panel-header">
      <div className="panel-title"><MessageCircle size={16} /><h3 id="notification-title">Telegram dispatch</h3></div>
      {notification && <span className="badge badge-square" data-tone={toneForState(notification.state)}>{notification.state}</span>}
    </div>
    <div className="panel-body">
      {!notification ? (
        <div className="progress-state"><Clock3 size={16} /><span>Chưa có yêu cầu gửi thông báo cho sự cố này.</span></div>
      ) : (
        <>
          <dl className="meta-list">
            <div className="meta-row"><dt>Kênh</dt><dd>{notification.channel}</dd></div>
            <div className="meta-row"><dt>Lần thử</dt><dd className="mono">{notification.attempt}</dd></div>
            {notification.provider_message_id && <div className="meta-row"><dt>Message ID</dt><dd className="mono">{notification.provider_message_id}</dd></div>}
            <div className="meta-row"><dt>Cập nhật</dt><dd>{new Date(notification.updated_at).toLocaleString()}</dd></div>
          </dl>
          {notification.state === 'SENT' && <div className="progress-state"><CheckCircle2 size={16} /><span>Thông báo đã được Telegram xác nhận gửi.</span></div>}
          {['PENDING', 'SENDING'].includes(notification.state) && <div className="progress-state"><RotateCw size={16} className="is-spinning" /><span>Thông báo đang nằm trong hàng đợi gửi.</span></div>}
          {notification.last_error && <div className="progress-state" data-tone="danger"><AlertTriangle size={16} /><span>{notification.last_error}</span></div>}
        </>
      )}
    </div>
  </section>
);
