import { describe, expect, it } from 'vitest';
import type { IncidentListItem } from '../incidents/types';
import type { ItsIncident } from '../livemap/types';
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

const itsIncident = (id: string, predictive = false): ItsIncident => ({
  incident_id: id,
  title: `ITS ${id}`,
  status: 'OPEN',
  opened_at: null,
  sites: [],
  root_nodes: [],
  roots: [],
  symptom_count: 0,
  root_alerts: [],
  blast_radius: null,
  updated_at: null,
  predictive,
});

describe('buildAttention', () => {
  it('classifies ITS vs service by membership in the ITS list and reads the predictive flag', () => {
    const summary = buildAttention(
      [incident('cam'), incident('cab'), incident('svc')],
      [itsIncident('cam'), itsIncident('cab', true)],
    );
    const byId = Object.fromEntries(summary.items.map((item) => [item.id, item]));
    expect(byId.cam).toMatchObject({ domain: 'its', predictive: false });
    expect(byId.cab).toMatchObject({ domain: 'its', predictive: true });
    expect(byId.svc).toMatchObject({ domain: 'service', predictive: false });
  });

  it('only counts OPEN incidents', () => {
    const summary = buildAttention(
      [incident('a'), incident('b', { status: 'RECOVERY_PENDING' }), incident('c', { status: 'CLOSED' })],
      [],
    );
    expect(summary.items.map((item) => item.id)).toEqual(['a']);
  });

  it('orders real incidents before predictive ones, newest first within each group', () => {
    const summary = buildAttention(
      [
        incident('old-real', { opened_at: '2026-10-11T07:00:00Z' }),
        incident('new-pred', { opened_at: '2026-10-11T09:00:00Z' }),
        incident('new-real', { opened_at: '2026-10-11T08:00:00Z' }),
      ],
      [itsIncident('new-pred', true)],
    );
    expect(summary.items.map((item) => item.id)).toEqual(['new-real', 'old-real', 'new-pred']);
  });

  it('tallies real/predictive counts overall and per domain', () => {
    const summary = buildAttention(
      [incident('cam'), incident('cab'), incident('svc1'), incident('svc2')],
      [itsIncident('cam'), itsIncident('cab', true)],
    );
    expect(summary.total).toEqual({ real: 3, predictive: 1 });
    expect(summary.byDomain.its).toEqual({ real: 1, predictive: 1 });
    expect(summary.byDomain.service).toEqual({ real: 2, predictive: 0 });
  });

  it('treats everything as non-predictive service incidents when the ITS list is unavailable', () => {
    const summary = buildAttention([incident('cab')], null);
    expect(summary.items[0]).toMatchObject({ domain: 'service', predictive: false });
  });

  it('copies title, severity and opened time from the incident list', () => {
    const summary = buildAttention([incident('a', { title: 'Camera mất kết nối', current_severity: 'critical' })], []);
    expect(summary.items[0]).toEqual({
      id: 'a',
      title: 'Camera mất kết nối',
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

  it('selects total or a single domain', () => {
    const summary = buildAttention([incident('cam'), incident('svc')], [itsIncident('cam', true)]);
    expect(countsFor(summary, 'total')).toEqual({ real: 1, predictive: 1 });
    expect(countsFor(summary, 'its')).toEqual({ real: 0, predictive: 1 });
    expect(countsFor(summary, 'service')).toEqual({ real: 1, predictive: 0 });
  });
});

describe('diffAttention', () => {
  const items = buildAttention([incident('a'), incident('b')], [itsIncident('b', true)]).items;

  it('reports nothing on the first observation (baseline)', () => {
    expect(diffAttention(null, items)).toEqual([]);
  });

  it('reports ids missing from the previous snapshot as opened', () => {
    const changes = diffAttention({ a: false }, items);
    expect(changes).toEqual([{ kind: 'opened', item: expect.objectContaining({ id: 'b' }) }]);
  });

  it('reports predictive → real as escalated', () => {
    const escalated = buildAttention([incident('b')], [itsIncident('b', false)]).items;
    expect(diffAttention({ b: true }, escalated)).toEqual([
      { kind: 'escalated', item: expect.objectContaining({ id: 'b', predictive: false }) },
    ]);
  });

  it('ignores real → predictive and unchanged items', () => {
    expect(diffAttention({ a: false, b: false }, items)).toEqual([]);
    expect(diffAttention(snapshotOf(items), items)).toEqual([]);
  });

  it('does not treat inherited object keys as known ids', () => {
    const tricky = buildAttention([incident('toString')], []).items;
    expect(diffAttention({}, tricky)).toEqual([{ kind: 'opened', item: expect.objectContaining({ id: 'toString' }) }]);
  });
});

describe('snapshotOf', () => {
  it('maps id to predictive flag', () => {
    const items = buildAttention([incident('a'), incident('b')], [itsIncident('b', true)]).items;
    expect(snapshotOf(items)).toEqual({ a: false, b: true });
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
