import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { NotificationStatus } from './NotificationStatus';

const base = {
  id: 'notification-1',
  state: 'SENT' as const,
  attempt: 1,
  created_at: '2026-09-06T08:00:00Z',
  updated_at: '2026-09-06T08:01:00Z',
};

describe('NotificationStatus', () => {
  it('renders all receipts and supports Telegram and On-call channels', () => {
    render(
      <NotificationStatus
        notifications={[
          { ...base, channel: 'TELEGRAM', provider_message_id: 'tg-1' },
          { ...base, id: 'notification-2', channel: 'ONCALL', state: 'FAILED', last_error: 'HTTP 503' },
        ]}
      />,
    );

    expect(screen.getAllByText('Telegram').length).toBeGreaterThan(0);
    expect(screen.getAllByText('On-call').length).toBeGreaterThan(0);
    expect(screen.getByText('HTTP 503')).toBeInTheDocument();
    expect(screen.getByText('tg-1')).toBeInTheDocument();
  });

  it('renders the empty notification state', () => {
    render(<NotificationStatus notifications={[]} />);
    expect(screen.getByText(/chưa có yêu cầu gửi thông báo/i)).toBeInTheDocument();
  });
});
