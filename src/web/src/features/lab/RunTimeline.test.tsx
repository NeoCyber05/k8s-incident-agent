import { render, screen } from '@testing-library/react';
import { describe, it, expect } from 'vitest';
import { RunTimeline } from './RunTimeline';
import type { LabProgressEvent } from '../../api/types';

describe('RunTimeline', () => {
  it('does not mark waiting milestones as observed', () => {
    render(<RunTimeline events={[{
      key: 'alert_received', status: 'pending', at: null,
      explanation: 'Đang chờ cảnh báo từ hệ thống', evidence_refs: [],
    }]} />);
    expect(screen.getByText('Đang chờ cảnh báo từ hệ thống')).toBeInTheDocument();
    expect(screen.queryByText('Đã nhận cảnh báo')).not.toBeInTheDocument();
  });

  it('shows the milestone title only once the backend marks it observed', () => {
    const events: LabProgressEvent[] = [{
      key: 'alert_received',
      status: 'observed',
      at: '2026-09-04T00:01:00Z',
      explanation: 'Cảnh báo đã được tương quan với lỗi đã inject.',
      evidence_refs: ['alert-1'],
    }];
    render(<RunTimeline events={events} />);
    expect(screen.getByText('Đã nhận cảnh báo')).toBeInTheDocument();
    expect(screen.getByText('alert-1')).toBeInTheDocument();
  });

  it('never synthesizes an observed timestamp for a pending milestone', () => {
    const events: LabProgressEvent[] = [{
      key: 'rca_completed',
      status: 'pending',
      at: null,
      explanation: 'RCA chưa chạy cho cảnh báo này.',
      evidence_refs: [],
    }];
    render(<RunTimeline events={events} />);
    expect(screen.queryByRole('time')).not.toBeInTheDocument();
    expect(screen.getByText('Đang chờ')).toBeInTheDocument();
  });

  it('renders a failed milestone with its status text and no observed title', () => {
    const events: LabProgressEvent[] = [{
      key: 'rca_completed',
      status: 'failed',
      at: null,
      explanation: 'RCA thất bại do hết thời gian chờ bằng chứng.',
      evidence_refs: [],
    }];
    render(<RunTimeline events={events} />);
    expect(screen.queryByText('Đã hoàn tất RCA')).not.toBeInTheDocument();
    expect(screen.getByText('Thất bại')).toBeInTheDocument();
  });

  it('renders an empty-state message when there are no events', () => {
    render(<RunTimeline events={[]} />);
    expect(screen.getByText(/chưa có mốc nào/i)).toBeInTheDocument();
  });
});
