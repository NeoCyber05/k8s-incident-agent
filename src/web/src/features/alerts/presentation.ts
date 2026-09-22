import { AlertStatus, Severity } from '../../api/types';

export const alertStatusLabel = (status: AlertStatus) => status === 'FIRING' ? 'Đang xảy ra' : 'Đã khôi phục';

export const severityLabel = (severity: Severity) => ({
  critical: 'Nghiêm trọng',
  warning: 'Cảnh báo',
  info: 'Thông tin',
}[severity]);
