import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ActionCard } from './ActionCard';
import { approveAction, getAction, rejectAction } from './actionsApi';
import type { ActionTimelineItem } from './types';

vi.mock('./actionsApi', async () => {
  const actual = await vi.importActual<typeof import('./actionsApi')>('./actionsApi');
  return {
    ...actual,
    approveAction: vi.fn(),
    rejectAction: vi.fn(),
    getAction: vi.fn(),
  };
});

const AWAITING: ActionTimelineItem = {
  kind: 'action',
  sequence: 1,
  id: 'a-1',
  fingerprint: 'fp-awaiting',
  name: 'scale_workload',
  state: 'awaiting_approval',
  targetSummary: 'Deployment/api in payments',
  arguments: { replicas: 3 },
  reason: 'restore checkout capacity',
  risk: 'medium',
  blastRadius: 'payments/api',
  verificationPlan: 'observe ready replicas == 3',
  rollbackGuidance: 'scale back to previous replica count',
  cluster: 'primary',
  namespace: 'payments',
  resourceKind: 'Deployment',
  resourceName: 'api',
};

function record(state: ActionTimelineItem['state']) {
  return {
    id: AWAITING.id,
    action_name: AWAITING.name,
    action_version: '1',
    state,
    fingerprint: AWAITING.fingerprint,
    target_summary: AWAITING.targetSummary,
    cluster: AWAITING.cluster ?? 'primary',
    namespace: AWAITING.namespace ?? 'payments',
    resource_kind: AWAITING.resourceKind ?? 'Deployment',
    resource_name: AWAITING.resourceName ?? 'api',
    arguments: AWAITING.arguments,
    risk: AWAITING.risk,
    reason: AWAITING.reason,
    expected_impact: 'increase replica count',
    blast_radius: AWAITING.blastRadius,
    planned_verification: AWAITING.verificationPlan,
    rollback_guidance: AWAITING.rollbackGuidance,
    failure_code: null,
  };
}

describe('ActionCard', () => {
  beforeEach(() => {
    vi.mocked(getAction).mockResolvedValue(record('awaiting_approval'));
    vi.mocked(approveAction).mockResolvedValue(record('approved'));
    vi.mocked(rejectAction).mockResolvedValue(record('rejected'));
  });

  it('requires a reason and sends the displayed fingerprint when approving', async () => {
    render(<ActionCard item={AWAITING} onUpdated={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /phê duyệt/i }));
    expect(screen.getByRole('textbox', { name: /lý do phê duyệt/i })).toBeRequired();
    fireEvent.change(screen.getByRole('textbox', { name: /lý do phê duyệt/i }), {
      target: { value: 'Khôi phục dịch vụ đã xác nhận lỗi' },
    });
    fireEvent.click(screen.getByRole('button', { name: /xác nhận phê duyệt/i }));
    await waitFor(() => expect(approveAction).toHaveBeenCalledWith(
      'a-1',
      AWAITING.fingerprint,
      'Khôi phục dịch vụ đã xác nhận lỗi',
    ));
  });

  it('sends the displayed fingerprint when rejecting', async () => {
    render(<ActionCard item={AWAITING} onUpdated={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /từ chối/i }));
    fireEvent.change(screen.getByRole('textbox', { name: /lý do từ chối/i }), {
      target: { value: 'Không đủ bằng chứng' },
    });
    fireEvent.click(screen.getByRole('button', { name: /xác nhận từ chối/i }));
    await waitFor(() => expect(rejectAction).toHaveBeenCalledWith(
      'a-1',
      AWAITING.fingerprint,
      'Không đủ bằng chứng',
    ));
  });

  it('moves keyboard focus to the approval reason field', async () => {
    render(<ActionCard item={AWAITING} onUpdated={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /phê duyệt/i }));
    expect(await screen.findByRole('textbox', { name: /lý do phê duyệt/i })).toHaveFocus();
  });

  it.each([
    ['expired', 'Hết hạn'],
    ['failed', 'Thất bại'],
    ['inconclusive', 'Không kết luận được'],
  ] as const)('hides decision controls for %s', (state, label) => {
    render(<ActionCard item={{ ...AWAITING, state }} onUpdated={vi.fn()} />);
    expect(screen.getByText(label)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /phê duyệt/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /từ chối/i })).not.toBeInTheDocument();
  });

  it('hides controls after a terminal state', () => {
    render(<ActionCard item={{ ...AWAITING, state: 'succeeded' }} onUpdated={vi.fn()} />);
    expect(screen.queryByRole('button', { name: /phê duyệt/i })).not.toBeInTheDocument();
    expect(screen.getByText('Thành công')).toBeInTheDocument();
  });

  it('reloads durable action state on mount', async () => {
    const onUpdated = vi.fn();
    vi.mocked(getAction).mockResolvedValue(record('approved'));
    render(<ActionCard item={AWAITING} onUpdated={onUpdated} />);
    await waitFor(() => expect(getAction).toHaveBeenCalledWith('a-1'));
    expect(onUpdated).toHaveBeenCalledWith(expect.objectContaining({ id: 'a-1', state: 'approved' }));
  });

  it('does not render environment classification labels', () => {
    render(<ActionCard item={AWAITING} onUpdated={vi.fn()} />);
    expect(screen.queryByText(/production|lab|local|sandbox|mô phỏng|fixture/i)).not.toBeInTheDocument();
  });
});
