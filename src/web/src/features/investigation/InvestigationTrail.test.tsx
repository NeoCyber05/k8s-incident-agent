import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import type { Hypothesis, RcaRun } from '../../api/types';
import { InvestigationTrail } from './InvestigationTrail';
import type { InvestigationModel } from './model';

const hypothesis = (id: string, title: string, status: Hypothesis['status'], confidence: number, rank: number | null): Hypothesis => ({
  id, parent_id: null, title, service: 'db', status, confidence, rationale: '', supporting_evidence_ids: [], counter_evidence_ids: [], missing_information: [], root_cause_rank: rank,
});

const model: InvestigationModel = {
  phase: 'completed',
  steps: [{ phase: 'collection', label: 'Thu thập telemetry', events: [], tone: 'completed', tools: ['query_metrics'], headline: '3 bất thường' }],
  hypotheses: [hypothesis('h-lock', 'DB locks', 'INVALIDATED', 0.05, null), hypothesis('h-cpu', 'DB CPU', 'VALIDATED', 0.86, 1)],
  events: [],
  evidenceById: new Map(),
};
const run = { started_at: '2026-09-04T04:00:00Z', completed_at: '2026-09-04T04:02:05Z', report: { overall_confidence: 0.86, root_causes: [{ rank: 1, title: 'DB CPU' }] } } as unknown as RcaRun;

describe('InvestigationTrail', () => {
  it('links steps, hypotheses and the conclusion to the canvas and the full assistant', () => {
    const onFocus = vi.fn();
    const onHover = vi.fn();
    render(<MemoryRouter><InvestigationTrail model={model} run={run} sessionId="sess 1" onFocus={onFocus} onHover={onHover} /></MemoryRouter>);

    expect(screen.getByText('2m 5s')).toBeInTheDocument();
    const chips = screen.getAllByRole('button', { name: /DB (CPU|locks), / });
    expect(chips.map((chip) => chip.getAttribute('aria-label'))).toEqual(['DB CPU, Đã xác nhận, 86%', 'DB locks, Đã loại bỏ, 5%']);

    fireEvent.mouseEnter(chips[1]);
    expect(onHover).toHaveBeenLastCalledWith('hyp:h-lock');
    fireEvent.mouseLeave(chips[1]);
    expect(onHover).toHaveBeenLastCalledWith(null);

    fireEvent.click(screen.getByRole('button', { name: /Thu thập telemetry/ }));
    expect(onFocus).toHaveBeenLastCalledWith({ kind: 'step', phase: 'collection' });
    fireEvent.click(screen.getByRole('button', { name: /Kết luận/ }));
    expect(onFocus).toHaveBeenLastCalledWith({ kind: 'conclusion' });

    expect(screen.getByRole('link', { name: /Mở trong Trợ lý AI/ })).toHaveAttribute('href', '/assistant/sess%201');
  });

  it('renders nothing before any analysis run exists', () => {
    const { container } = render(<MemoryRouter><InvestigationTrail model={{ ...model, phase: 'none' }} onFocus={vi.fn()} onHover={vi.fn()} /></MemoryRouter>);
    expect(container).toBeEmptyDOMElement();
  });
});
