import React from 'react';
import { AlertTriangle, CheckCircle2, Clock3, MessageCircle, RotateCw } from 'lucide-react';
import { NotificationStatusInfo } from '../../api/types';

interface Props { notifications?: NotificationStatusInfo[]; }

const toneForState = (state: NotificationStatusInfo['state']) => {
  if (state === 'SENT') return 'success';
  if (state === 'FAILED') return 'danger';
  if (state === 'RETRYING') return 'warning';
  return 'info';
};

const channelLabel = (channel: NotificationStatusInfo['channel']) =>
  channel === 'ONCALL' ? 'On-call' : 'Telegram';

export const NotificationStatus: React.FC<Props> = ({ notifications = [] }) => (
  <section className="panel" aria-labelledby="notification-title">
    <div className="panel-header">
      <div className="panel-title"><MessageCircle size={16} /><h3 id="notification-title">Notification delivery</h3></div>
      {notifications.length > 0 && <span className="badge badge-square" data-tone="info">{notifications.length} channels</span>}
    </div>
    <div className="panel-body">
      {notifications.length === 0 ? (
        <div className="progress-state"><Clock3 size={16} /><span>Chưa có yêu cầu gửi thông báo cho sự cố này.</span></div>
      ) : (
        <div className="notification-list">
          {notifications.map((notification) => (
            <article className="notification-item" key={notification.id}>
              <div className="notification-item-header">
                <strong>{channelLabel(notification.channel)}</strong>
                <span className="badge badge-square" data-tone={toneForState(notification.state)}>{notification.state}</span>
              </div>
              <dl className="meta-list">
                <div className="meta-row"><dt>Kênh</dt><dd>{channelLabel(notification.channel)}</dd></div>
                <div className="meta-row"><dt>Lần thử</dt><dd className="mono">{notification.attempt}</dd></div>
                {notification.provider_message_id && <div className="meta-row"><dt>Message ID</dt><dd className="mono">{notification.provider_message_id}</dd></div>}
                <div className="meta-row"><dt>Cập nhật</dt><dd>{new Date(notification.updated_at).toLocaleString()}</dd></div>
              </dl>
              {notification.state === 'SENT' && <div className="progress-state"><CheckCircle2 size={16} /><span>Đã được provider xác nhận gửi.</span></div>}
              {['PENDING', 'SENDING', 'RETRYING'].includes(notification.state) && <div className="progress-state"><RotateCw size={16} className="is-spinning" /><span>Thông báo đang nằm trong hàng đợi gửi.</span></div>}
              {notification.last_error && notification.state !== 'SENT' && <div className="progress-state" data-tone="danger"><AlertTriangle size={16} /><span>{notification.last_error}</span></div>}
            </article>
          ))}
        </div>
      )}
    </div>
  </section>
);
