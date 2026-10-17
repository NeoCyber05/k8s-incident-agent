import { describe, expect, it } from 'vitest';
import { mergeSessionTimeline } from './mergeSessionTimeline';
import type { AssistantStreamEvent } from './types';
import type { SessionEventItem } from './sessionTypes';

const notice: SessionEventItem = {
  id: 'ev-1', session_id: 's-1', sequence: 1, type: 'agent_message',
  payload: { content: 'Đang điều tra CB-01.' }, actor_source: 'AGENT', actor_id: 'rca', created_at: '',
};
const started: AssistantStreamEvent = {
  session_id: 's-1', run_id: 'r-1', sequence: 3, type: 'answer_started', timestamp: '', payload: {},
};
const delta: AssistantStreamEvent = { ...started, sequence: 4, type: 'answer_delta', payload: { content: 'Kết luận mới.' } };

describe('mergeSessionTimeline', () => {
  it('keeps streamed output with older snapshots and deduplicates replay', () => {
    const streamed = [started, delta];
    const current = mergeSessionTimeline([], [notice], streamed);
    expect(mergeSessionTimeline(current, [notice], streamed)).toEqual(current);
    const persisted = streamed.map((ev) => ({ ...notice, ...ev, id: `ev-${ev.sequence}`, created_at: ev.timestamp }));
    expect(mergeSessionTimeline(current, [notice, ...persisted], streamed)).toEqual(current);
    expect(mergeSessionTimeline(current, [notice, ...persisted], [...streamed, delta])).toEqual(current);
    expect(current.filter((item) => item.kind === 'answer')).toEqual([
      { kind: 'answer', sequence: 3, content: 'Kết luận mới.' },
    ]);
  });

  it('reconciles an optimistic user message with its durable event', () => {
    const current = [{ kind: 'user' as const, sequence: 0, content: 'Kiểm tra' }];
    expect(mergeSessionTimeline(current, [
      { ...notice, sequence: 2, type: 'user_message', actor_source: 'WEB', actor_id: 'web-operator', payload: { content: 'Kiểm tra' } },
    ], [])).toHaveLength(1);
    expect(mergeSessionTimeline(current, [], [])).toEqual(current);
  });

  it('applies remote approval changes without duplicating the proposal', () => {
    const proposal = { ...notice, type: 'action_proposed', payload: { action_id: 'a-1', state: 'awaiting_approval' } };
    const approved = { ...proposal, id: 'ev-2', sequence: 2, type: 'approval_resolved', payload: { action_id: 'a-1', state: 'approved' } };
    const merged = mergeSessionTimeline([], [proposal, approved], []);
    expect(merged).toHaveLength(1);
    expect(merged[0]).toMatchObject({ kind: 'action', id: 'a-1', state: 'approved' });
  });
});
