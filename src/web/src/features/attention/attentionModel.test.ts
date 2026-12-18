import { describe, expect, it } from 'vitest';
import type { IncidentListItem } from '../incidents/types';
import {
  attentionLabel,
  buildAttention,
  countsFor,
  diffAttention,
  snapshotOf,
} from './attentionModel';

const incident = (id: string, overrides: Partial<IncidentListItem> = {}): IncidentListItem => ({
  id,
  title: `Incident ${id}`,
  status: 'OPEN',
  current_severity: 'warning',
  primary_subject: { kind: 'application', id: null, display_name: id },
  alert_count: 1,
  opened_at: '2026-10-11T08:00:00Z',
  last_operational_activity_at: '2026-10-11T08:00:00Z',
  activity_time_estimated: false,
  session_id: null,
  correlation_rule_label: 'fingerprint',
  ...overrides,
});

describe('buildAttention', () => {
  it('classifies open incidents under the service domain', () => {
    const summary = buildAttention([incident('svc1'), incident('svc2')]);
    const byId = Object.fromEntries(summary.items.map((item) => [item.id, item]));
    expect(byId.svc1).toMatchObject({ domain: 'service', predictive: false });
    expect(byId.svc2).toMatchObject({ domain: 'service', predictive: false });
  });

  it('only counts OPEN incidents', () => {
    const summary = buildAttention([
      incident('a'),
      incident('b', { status: 'RECOVERY_PENDING' }),
      incident('c', { status: 'CLOSED' }),
    ]);
    expect(summary.items.map((item) => item.id)).toEqual(['a']);
  });

  it('orders incidents newest first', () => {
    const summary = buildAttention([
      incident('old-real', { opened_at: '2026-10-11T07:00:00Z' }),
      incident('new-real', { opened_at: '2026-10-11T08:00:00Z' }),
    ]);
    expect(summary.items.map((item) => item.id)).toEqual(['new-real', 'old-real']);
  });

  it('tallies real counts overall and for service domain', () => {
    const summary = buildAttention([incident('svc1'), incident('svc2')]);
    expect(summary.total).toEqual({ real: 2, predictive: 0 });
    expect(summary.byDomain.service).toEqual({ real: 2, predictive: 0 });
  });

  it('copies title, severity and opened time from the incident list', () => {
    const summary = buildAttention([incident('a', { title: 'Pod CrashLoopBackOff', current_severity: 'critical' })]);
    expect(summary.items[0]).toEqual({
      id: 'a',
      title: 'Pod CrashLoopBackOff',
      severity: 'critical',
      domain: 'service',
      predictive: false,
      openedAt: '2026-10-11T08:00:00Z',
    });
  });
});

describe('countsFor', () => {
  it('returns zero counts without a summary', () => {
    expect(countsFor(null, 'total')).toEqual({ real: 0, predictive: 0 });
  });

  it('selects total or service domain', () => {
    const summary = buildAttention([incident('svc')]);
    expect(countsFor(summary, 'total')).toEqual({ real: 1, predictive: 0 });
    expect(countsFor(summary, 'service')).toEqual({ real: 1, predictive: 0 });
  });
});

describe('diffAttention', () => {
  const items = buildAttention([incident('a'), incident('b')]).items;

  it('reports nothing on the first observation (baseline)', () => {
    expect(diffAttention(null, items)).toEqual([]);
  });

  it('reports ids missing from the previous snapshot as opened', () => {
    const changes = diffAttention({ a: false }, items);
    expect(changes).toEqual([{ kind: 'opened', item: expect.objectContaining({ id: 'b' }) }]);
  });

  it('ignores unchanged items', () => {
    expect(diffAttention({ a: false, b: false }, items)).toEqual([]);
    expect(diffAttention(snapshotOf(items), items)).toEqual([]);
  });

  it('does not treat inherited object keys as known ids', () => {
    const tricky = buildAttention([incident('toString')]).items;
    expect(diffAttention({}, tricky)).toEqual([{ kind: 'opened', item: expect.objectContaining({ id: 'toString' }) }]);
  });
});

describe('snapshotOf', () => {
  it('maps id to predictive flag', () => {
    const items = buildAttention([incident('a'), incident('b')]).items;
    expect(snapshotOf(items)).toEqual({ a: false, b: false });
  });
});

describe('attentionLabel', () => {
  it('describes real and predictive counts in Vietnamese', () => {
    expect(attentionLabel({ real: 3, predictive: 1 })).toBe('3 sự cố, 1 cảnh báo sớm');
    expect(attentionLabel({ real: 2, predictive: 0 })).toBe('2 sự cố');
    expect(attentionLabel({ real: 0, predictive: 4 })).toBe('4 cảnh báo sớm');
    expect(attentionLabel({ real: 0, predictive: 0 })).toBe('Không có sự cố đang mở');
  });
});
