import { describe, expect, it } from 'vitest';
import type { Hypothesis, RcaRun, TraceEvent } from '../../api/types';
import {
  buildInvestigationScene,
  deriveInvestigation,
  fallbackHypotheses,
  groupSteps,
  layoutHypothesisTree,
  researchStepsFor,
} from './model';

const event = (sequence: number, phase: string, extra: Partial<TraceEvent> = {}): TraceEvent => ({
  id: `evt-${sequence}`,
  sequence,
  phase,
  kind: 'tool_action',
  status: 'completed',
  evidence_ids: [],
  ...extra,
});

const hypothesis = (id: string, extra: Partial<Hypothesis> = {}): Hypothesis => ({
  id,
  parent_id: null,
  title: `Hypothesis ${id}`,
  service: null,
  status: 'INCONCLUSIVE',
  confidence: 0.5,
  rationale: '',
  supporting_evidence_ids: [],
  counter_evidence_ids: [],
  missing_information: [],
  root_cause_rank: null,
  ...extra,
});

const completedRun = (hypotheses: Hypothesis[] | undefined): RcaRun => ({
  id: 'run-1',
  analysis_version: 1,
  state: 'COMPLETED',
  started_at: '2026-09-04T04:00:00Z',
  completed_at: '2026-09-04T04:02:00Z',
  report: {
    id: 'report-1',
    summary: 'CPU exhaustion on flight-db',
    root_causes: [
      { rank: 1, title: 'DB CPU exhaustion', explanation: 'CPU 98%', confidence: 0.9, evidence_ids: ['ev-1'] },
      { rank: 2, title: 'Query engine slow', explanation: 'Slow span', confidence: 0.4, evidence_ids: ['ev-2'] },
    ],
    suggested_actions: [],
    missing_data: [],
    overall_confidence: 0.88,
    trace_events: [event(1, 'collection', { tool: 'query_metrics' }), event(2, 'synthesis', { kind: 'phase' })],
    hypotheses,
    created_at: '2026-09-04T04:02:00Z',
  },
  evidences: [],
});

describe('groupSteps', () => {
  it('groups by phase in first-seen order and leaves synthesis phases to the findings node', () => {
    const steps = groupSteps(
      [
        event(3, 'gala_agent', { rationale_summary: '[geo] check latency' }),
        event(1, 'collection', { tool: 'query_metrics' }),
        event(2, 'collection', { tool: 'query_logs', observation_summary: '12 error logs' }),
        event(4, 'synthesis', { kind: 'phase' }),
      ],
      false,
    );

    expect(steps.map((step) => [step.phase, step.label, step.tone])).toEqual([
      ['collection', 'Thu thập telemetry', 'completed'],
      ['gala_agent', 'Agent điều tra', 'completed'],
    ]);
    expect(steps[0].tools).toEqual(['query_metrics', 'query_logs']);
    expect(steps[0].headline).toBe('12 error logs');
  });

  it('marks the newest phase as running while the analysis is live and surfaces failures', () => {
    const steps = groupSteps(
      [event(1, 'collection', { status: 'failed' }), event(2, 'fcadl')],
      true,
    );

    expect(steps.map((step) => step.tone)).toEqual(['failed', 'running']);
  });

  it('never shows a step as running once the run has finished', () => {
    const steps = groupSteps([event(1, 'investigation', { status: 'running' }), event(2, 'fcadl', { status: 'pending' })], false);

    expect(steps.map((step) => step.tone)).toEqual(['completed', 'completed']);
  });
});

describe('deriveInvestigation', () => {
  it('prefers the persisted hypothesis tree and falls back to ranked causes for older reports', () => {
    const tree = [hypothesis('a', { status: 'VALIDATED' })];
    expect(deriveInvestigation(completedRun(tree)).hypotheses).toBe(tree);

    const fallback = deriveInvestigation(completedRun(undefined)).hypotheses;
    expect(fallback.map((item) => [item.id, item.status, item.root_cause_rank])).toEqual([
      ['hyp-rc-1', 'VALIDATED', 1],
      ['hyp-rc-2', 'INCONCLUSIVE', 2],
    ]);
    expect(fallbackHypotheses([])).toEqual([]);
  });

  it('uses the live trace while a run has no report yet', () => {
    const model = deriveInvestigation(
      { id: 'run-2', analysis_version: 1, state: 'ANALYZING', started_at: '2026-09-04T04:00:00Z' },
      [event(1, 'collection')],
    );

    expect(model.phase).toBe('running');
    expect(model.steps).toHaveLength(1);
    expect(model.hypotheses).toEqual([]);
  });
});

describe('buildInvestigationScene', () => {
  const alert = {
    name: 'High latency',
    service: 'flight-query-api',
    severity: 'warning',
    status: 'FIRING',
    startsAt: '2026-09-04T04:00:00Z',
  };

  it('lays out alert, context frame, hypothesis tree and conclusion with status-coloured edges', () => {
    const run = completedRun([
      hypothesis('db', { status: 'VALIDATED', root_cause_rank: 1, service: 'flight-db' }),
      hypothesis('engine', { status: 'INCONCLUSIVE' }),
      hypothesis('locks', { parent_id: 'db', status: 'INVALIDATED' }),
    ]);
    const scene = buildInvestigationScene({ alert, model: deriveInvestigation(run), run });
    const ids = scene.nodes.map((node) => node.id);

    expect(ids.slice(0, 2)).toEqual(['frame:context', 'frame:hypotheses']);
    expect(ids).toEqual(
      expect.arrayContaining(['alert', 'step:collection', 'findings', 'hub', 'hyp:db', 'hyp:engine', 'hyp:locks', 'conclusion']),
    );
    const edge = (source: string, target: string) => scene.edges.find((item) => item.source === source && item.target === target);
    expect(edge('alert', 'step:collection')).toBeDefined();
    expect(edge('hub', 'hyp:db')).toBeDefined();
    expect(edge('hyp:db', 'hyp:locks')?.style).toMatchObject({ strokeDasharray: '5 5' });
    expect(edge('hyp:db', 'conclusion')).toBeDefined();
    expect(edge('hyp:engine', 'conclusion')).toBeUndefined();

    const node = (id: string) => scene.nodes.find((item) => item.id === id)!;
    expect(node('hyp:locks').position.y).toBeGreaterThan(node('hyp:db').position.y);
    expect(node('conclusion').position.y).toBeGreaterThan(node('hyp:locks').position.y);
  });

  it('shows a pending placeholder while the run is still investigating', () => {
    const run: RcaRun = { id: 'run-3', analysis_version: 1, state: 'COLLECTING_CONTEXT', started_at: '2026-09-04T04:00:00Z' };
    const scene = buildInvestigationScene({ alert, model: deriveInvestigation(run, [event(1, 'collection')]), run });

    expect(scene.nodes.find((node) => node.id === 'hyp:pending')?.data).toMatchObject({
      kind: 'placeholder',
      label: 'Đang hình thành giả thuyết…',
    });
    expect(scene.nodes.some((node) => node.id === 'conclusion')).toBe(false);
    expect(scene.edges.every((item) => item.animated)).toBe(true);
  });

  it('wraps many phases into rows and chains each row into the next', () => {
    const events = ['snapshot', 'topology', 'fcadl', 'strix', 'fusion', 'gala_agent'].map((phase, index) => event(index + 1, phase));
    const run = completedRun([]);
    run.report!.trace_events = events;
    const scene = buildInvestigationScene({ alert, model: deriveInvestigation(run), run });
    const targets = (source: string) => scene.edges.filter((item) => item.source === source).map((item) => item.target);

    expect(targets('alert')).toEqual(['step:snapshot', 'step:topology', 'step:fcadl', 'step:strix']);
    expect(targets('step:snapshot')).toEqual(['step:fusion']);
    expect(targets('step:strix')).toEqual(['step:gala_agent']);
    expect(targets('step:fusion')).toEqual(['findings']);
  });

  it('stops after the findings node when the analysis failed', () => {
    const run: RcaRun = { id: 'run-4', analysis_version: 1, state: 'FAILED', started_at: '2026-09-04T04:00:00Z' };
    const scene = buildInvestigationScene({ alert, model: deriveInvestigation(run), run });

    expect(scene.nodes.map((node) => node.id)).toEqual(['frame:context', 'alert', 'findings']);
  });
});

describe('researchStepsFor', () => {
  it('matches events by cited evidence or by the service prefix the agent writes', () => {
    const events = [
      event(1, 'collection', { evidence_ids: ['ev-1'] }),
      event(2, 'gala_agent', { kind: 'rationale', rationale_summary: '[flight-db] inspect CPU' }),
      event(3, 'gala_agent', { tool: 'query_metrics', redacted_args: { service: 'flight-db' } }),
      event(4, 'gala_agent', { rationale_summary: '[geo] unrelated' }),
      event(5, 'synthesis', { kind: 'phase', evidence_ids: ['ev-1'] }),
    ];

    const steps = researchStepsFor(
      hypothesis('db', { service: 'flight-db', supporting_evidence_ids: ['ev-1'] }),
      events,
    );

    expect(steps.map((item) => item.sequence)).toEqual([1, 2, 3]);
  });
});

describe('layoutHypothesisTree', () => {
  it('puts ranked root causes leftmost, then verdict and confidence order', () => {
    const { boxes } = layoutHypothesisTree([
      hypothesis('ruled-out', { status: 'INVALIDATED', confidence: 0.1 }),
      hypothesis('second', { status: 'VALIDATED', root_cause_rank: 2, confidence: 0.7 }),
      hypothesis('open', { status: 'INCONCLUSIVE', confidence: 0.4 }),
      hypothesis('first', { status: 'VALIDATED', root_cause_rank: 1, confidence: 0.6 }),
    ]);
    const order = ['first', 'second', 'open', 'ruled-out'].map((id) => boxes.get(`hyp:${id}`)!.centerX);

    expect([...order].sort((a, b) => a - b)).toEqual(order);
    expect(boxes.get('hub')!.centerX).toBeCloseTo((order[0] + order[3]) / 2);
  });

  it('centres parents over their children and never overlaps siblings', () => {
    const { boxes, parentOf } = layoutHypothesisTree([
      hypothesis('db', { status: 'VALIDATED', root_cause_rank: 1 }),
      hypothesis('locks', { parent_id: 'db', status: 'INVALIDATED' }),
      hypothesis('cache', { parent_id: 'db' }),
      hypothesis('engine'),
    ]);

    expect(parentOf.get('hyp:locks')).toBe('hyp:db');
    const cache = boxes.get('hyp:cache')!;
    const locks = boxes.get('hyp:locks')!;
    expect(boxes.get('hyp:db')!.centerX).toBeCloseTo((cache.centerX + locks.centerX) / 2);
    expect(Math.abs(cache.centerX - locks.centerX)).toBeGreaterThanOrEqual(cache.width);
    expect(locks.top).toBeGreaterThan(boxes.get('hyp:db')!.top);
    expect(boxes.get('hyp:engine')!.centerX - boxes.get('hyp:engine')!.width / 2).toBeGreaterThan(
      Math.max(cache.centerX, locks.centerX),
    );
  });

  it('breaks parent cycles at the hub so every hypothesis stays on screen', () => {
    const { boxes, parentOf } = layoutHypothesisTree([
      hypothesis('a', { parent_id: 'b' }),
      hypothesis('b', { parent_id: 'a' }),
      hypothesis('c', { parent_id: 'a' }),
    ]);

    expect(parentOf.get('hyp:a')).toBe('hub');
    expect(parentOf.get('hyp:b')).toBe('hub');
    expect(parentOf.get('hyp:c')).toBe('hyp:a');
    expect(boxes.size).toBe(4);
  });
});
