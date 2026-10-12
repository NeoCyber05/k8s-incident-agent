import { MarkerType } from '@xyflow/react';
import type { Edge, Node } from '@xyflow/react';
import type {
  Evidence,
  Hypothesis,
  HypothesisStatus,
  RcaRun,
  RootCause,
  TraceEvent,
  TraceEventStatus,
} from '../../api/types';

export type StepTone = 'pending' | 'running' | 'completed' | 'failed' | 'unavailable';

export interface InvestigationStep {
  phase: string;
  label: string;
  events: TraceEvent[];
  tone: StepTone;
  tools: string[];
  headline: string;
}

export type InvestigationSelection =
  | { kind: 'alert' }
  | { kind: 'step'; phase: string }
  | { kind: 'findings' }
  | { kind: 'hypothesis'; id: string }
  | { kind: 'conclusion' };

export interface InvestigationAlert {
  name: string;
  service: string;
  severity: string;
  status: string;
  startsAt: string;
  summary?: string;
}

export type RunPhase = 'none' | 'running' | 'completed' | 'failed' | 'insufficient';

export interface InvestigationModel {
  phase: RunPhase;
  steps: InvestigationStep[];
  hypotheses: Hypothesis[];
  events: TraceEvent[];
  evidenceById: Map<string, Evidence>;
}

export interface HypothesisCounts {
  VALIDATED: number;
  INCONCLUSIVE: number;
  INVALIDATED: number;
}

export type InvestigationNodeData =
  | { kind: 'frame'; label: string; width: number; height: number }
  | { kind: 'alert'; alert: InvestigationAlert; sparkline?: number[] }
  | { kind: 'step'; step: InvestigationStep }
  | {
      kind: 'findings';
      phase: RunPhase;
      summary?: string;
      confidence?: number;
      missing: string[];
    }
  | { kind: 'hub'; counts: HypothesisCounts; pending: boolean }
  | { kind: 'hypothesis'; hypothesis: Hypothesis; selectable: boolean }
  | { kind: 'placeholder'; label: string }
  | { kind: 'conclusion'; title: string; confidence: number; actions: number };

export type InvestigationFlowNode = Node<InvestigationNodeData>;
export type InvestigationFlowEdge = Edge;

export const PHASE_LABEL: Record<string, string> = {
  collection: 'Thu thập telemetry',
  snapshot: 'Ảnh chụp sự cố',
  topology: 'Topology phụ thuộc',
  fcadl: 'Định vị FC-ADL',
  strix: 'Xếp hạng STRIX',
  fusion: 'Hợp nhất tín hiệu',
  gala_fusion: 'Hợp nhất tín hiệu',
  gala_agent: 'Agent điều tra',
  investigation: 'Agent điều tra',
  synthesis: 'Tổng hợp RCA',
  citation_validation: 'Kiểm chứng trích dẫn',
  result: 'Kết quả',
  gala_pipeline: 'Pipeline GALA+',
  insufficient_data: 'Thiếu dữ liệu',
};

/** Phases summarized by the findings node instead of getting their own step card. */
const SYNTHESIS_PHASES = new Set([
  'synthesis',
  'citation_validation',
  'result',
  'gala_pipeline',
  'insufficient_data',
]);

export const STATUS_LABEL: Record<HypothesisStatus, string> = {
  VALIDATED: 'Đã xác nhận',
  INCONCLUSIVE: 'Chưa kết luận',
  INVALIDATED: 'Đã loại bỏ',
};

export const STATUS_COLOR: Record<HypothesisStatus, string> = {
  VALIDATED: '#5fbf9a',
  INCONCLUSIVE: '#8f9cf0',
  INVALIDATED: '#6b7684',
};

const VALIDATED_CONFIDENCE = 0.6;
const RUNNING_STATES = new Set(['QUEUED', 'COLLECTING_CONTEXT', 'ANALYZING']);

export const phaseLabel = (phase: string) =>
  PHASE_LABEL[phase] ?? phase.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());

export function runPhase(run?: RcaRun): RunPhase {
  if (!run) return 'none';
  if (RUNNING_STATES.has(run.state)) return 'running';
  if (run.state === 'COMPLETED') return 'completed';
  if (run.state === 'INSUFFICIENT_DATA') return 'insufficient';
  return 'failed';
}

const toneFor = (statuses: TraceEventStatus[], running: boolean): StepTone => {
  if (statuses.some((status) => status === 'failed' || status === 'rejected')) return 'failed';
  if (statuses.some((status) => status === 'running' || status === 'awaiting_approval')) return 'running';
  if (statuses.length > 0 && statuses.every((status) => status === 'unavailable')) return 'unavailable';
  if (statuses.some((status) => status === 'pending')) return running ? 'running' : 'pending';
  return 'completed';
};

const headlineFor = (events: TraceEvent[]) => {
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const text = events[index].observation_summary || events[index].rationale_summary;
    if (text) return text;
  }
  const tool = events.find((event) => event.tool)?.tool;
  return tool ? `Gọi ${tool}` : 'Đang chuẩn bị…';
};

export function groupSteps(events: TraceEvent[], running: boolean): InvestigationStep[] {
  const groups = new Map<string, TraceEvent[]>();
  for (const event of [...events].sort((left, right) => left.sequence - right.sequence)) {
    if (SYNTHESIS_PHASES.has(event.phase)) continue;
    const list = groups.get(event.phase) ?? [];
    list.push(event);
    groups.set(event.phase, list);
  }
  const phases = Array.from(groups.keys());
  return phases.map((phase, index) => {
    const phaseEvents = groups.get(phase) ?? [];
    const isLast = index === phases.length - 1;
    let tone = toneFor(
      phaseEvents.map((event) => event.status),
      running,
    );
    // Live traces only record finished events; the newest phase is the one still working.
    if (running && isLast && tone === 'completed') tone = 'running';
    // A finished run can leave phase-start markers without a closing event; nothing is still running.
    if (!running && (tone === 'running' || tone === 'pending')) tone = 'completed';
    return {
      phase,
      label: phaseLabel(phase),
      events: phaseEvents,
      tone,
      tools: Array.from(new Set(phaseEvents.map((event) => event.tool).filter((tool): tool is string => Boolean(tool)))),
      headline: headlineFor(phaseEvents),
    };
  });
}

/** Older reports predate the hypothesis tree; rebuild a flat one from ranked causes. */
export function fallbackHypotheses(rootCauses: RootCause[]): Hypothesis[] {
  return [...rootCauses]
    .sort((left, right) => left.rank - right.rank)
    .map((cause) => ({
      id: `hyp-rc-${cause.rank}`,
      parent_id: null,
      title: cause.title,
      service: cause.service ?? null,
      status: cause.confidence >= VALIDATED_CONFIDENCE ? 'VALIDATED' : 'INCONCLUSIVE',
      confidence: cause.confidence,
      rationale: cause.explanation,
      supporting_evidence_ids: cause.evidence_ids,
      counter_evidence_ids: [],
      missing_information: [],
      root_cause_rank: cause.rank,
    }));
}

export function deriveInvestigation(run?: RcaRun, liveTrace?: TraceEvent[]): InvestigationModel {
  const phase = runPhase(run);
  const report = run?.report;
  const events =
    report?.trace_events && report.trace_events.length > 0
      ? report.trace_events
      : liveTrace ?? [];
  const hypotheses =
    report && phase === 'completed'
      ? report.hypotheses && report.hypotheses.length > 0
        ? report.hypotheses
        : fallbackHypotheses(report.root_causes)
      : [];
  return {
    phase,
    steps: groupSteps(events, phase === 'running'),
    hypotheses,
    events: [...events].sort((left, right) => left.sequence - right.sequence),
    evidenceById: new Map((run?.evidences ?? []).map((item) => [item.id, item])),
  };
}

export function countHypotheses(hypotheses: Hypothesis[]): HypothesisCounts {
  const counts: HypothesisCounts = { VALIDATED: 0, INCONCLUSIVE: 0, INVALIDATED: 0 };
  for (const item of hypotheses) counts[item.status] += 1;
  return counts;
}

const mentionsService = (event: TraceEvent, service: string) => {
  const prefix = `[${service}]`;
  if (event.rationale_summary?.startsWith(prefix) || event.observation_summary?.startsWith(prefix)) return true;
  return Object.values(event.redacted_args ?? {}).some((value) => value === service);
};

/** Trace events that produced or examined this hypothesis' evidence, in recorded order. */
export function researchStepsFor(hypothesis: Hypothesis, events: TraceEvent[]): TraceEvent[] {
  const cited = new Set([...hypothesis.supporting_evidence_ids, ...hypothesis.counter_evidence_ids]);
  return events.filter((event) => {
    if (event.kind === 'phase') return false;
    if ((event.evidence_ids ?? []).some((id) => cited.has(id))) return true;
    return Boolean(hypothesis.service) && mentionsService(event, hypothesis.service as string);
  });
}

export function nodeIdFor(selection: InvestigationSelection): string {
  switch (selection.kind) {
    case 'alert':
      return 'alert';
    case 'step':
      return `step:${selection.phase}`;
    case 'findings':
      return 'findings';
    case 'hypothesis':
      return `hyp:${selection.id}`;
    case 'conclusion':
      return 'conclusion';
  }
}

export function selectionFor(node: InvestigationFlowNode): InvestigationSelection | null {
  const data = node.data;
  switch (data.kind) {
    case 'alert':
      return { kind: 'alert' };
    case 'step':
      return { kind: 'step', phase: data.step.phase };
    case 'findings':
      return { kind: 'findings' };
    case 'hypothesis':
      return { kind: 'hypothesis', id: data.hypothesis.id };
    case 'conclusion':
      return { kind: 'conclusion' };
    default:
      return null;
  }
}

export const SIZE = {
  alert: { width: 320, height: 120 },
  step: { width: 220, height: 96 },
  findings: { width: 520, height: 112 },
  hub: { width: 230, height: 46 },
  hypothesis: { width: 232, height: 90 },
  placeholder: { width: 232, height: 72 },
  conclusion: { width: 320, height: 96 },
} as const;

const SECTION_GAP = 48;
const FRAME_PAD = 24;
const FRAME_HEADER = 30;
const STEP_GAP = 20;
const STEPS_PER_ROW = 4;

const edgeStyle = (color: string, dashed = false) => ({
  stroke: color,
  strokeWidth: 1.6,
  ...(dashed ? { strokeDasharray: '5 5' } : {}),
});

const NEUTRAL_EDGE = '#3c4a59';
const ACTIVE_EDGE = '#79a9c2';

const TREE_H_GAP = 24;
const TREE_V_GAP = 48;
const STATUS_ORDER: Record<HypothesisStatus, number> = { VALIDATED: 0, INCONCLUSIVE: 1, INVALIDATED: 2 };

/** Siblings read left to right: ranked root causes first, then by verdict and confidence. */
export function compareHypotheses(left: Hypothesis, right: Hypothesis): number {
  const rank = (item: Hypothesis) => item.root_cause_rank ?? Number.POSITIVE_INFINITY;
  return (
    rank(left) - rank(right) ||
    STATUS_ORDER[left.status] - STATUS_ORDER[right.status] ||
    right.confidence - left.confidence ||
    left.title.localeCompare(right.title)
  );
}

interface TreeBox {
  centerX: number;
  top: number;
  width: number;
  height: number;
}

/**
 * Deterministic top-down tree layout rooted at the hub (centred on x = 0).
 * Each parent sits centred over its subtree; parent links that are unknown or
 * would form a cycle fall back to the hub so every hypothesis stays visible.
 */
export function layoutHypothesisTree(hypotheses: Hypothesis[]) {
  const known = new Map(hypotheses.map((item) => [item.id, item]));
  const parentOf = new Map<string, string>();
  const children = new Map<string, string[]>([['hub', []]]);
  const reachesSelf = (item: Hypothesis) => {
    const seen = new Set<string>([item.id]);
    let cursor = item.parent_id ? known.get(item.parent_id) : undefined;
    while (cursor) {
      if (cursor.id === item.id) return true;
      // A loop further up the chain is broken at its own members, not here.
      if (seen.has(cursor.id)) return false;
      seen.add(cursor.id);
      cursor = cursor.parent_id ? known.get(cursor.parent_id) : undefined;
    }
    return false;
  };
  for (const item of [...hypotheses].sort(compareHypotheses)) {
    const parent = item.parent_id && known.has(item.parent_id) && !reachesSelf(item) ? `hyp:${item.parent_id}` : 'hub';
    parentOf.set(`hyp:${item.id}`, parent);
    children.set(parent, [...(children.get(parent) ?? []), `hyp:${item.id}`]);
  }
  if (hypotheses.length === 0) children.set('hub', ['hyp:pending']);

  const sizeOf = (id: string) => (id === 'hub' ? SIZE.hub : id === 'hyp:pending' ? SIZE.placeholder : SIZE.hypothesis);
  const widths = new Map<string, number>();
  const subtreeWidth = (id: string): number => {
    const kids = children.get(id) ?? [];
    const kidsWidth = kids.reduce((sum, kid) => sum + subtreeWidth(kid), 0) + Math.max(0, kids.length - 1) * TREE_H_GAP;
    const width = Math.max(sizeOf(id).width, kidsWidth);
    widths.set(id, width);
    return width;
  };
  const total = subtreeWidth('hub');

  const boxes = new Map<string, TreeBox>();
  const placeSubtree = (id: string, left: number, top: number) => {
    const size = sizeOf(id);
    const width = widths.get(id) ?? size.width;
    boxes.set(id, { centerX: left + width / 2, top, width: size.width, height: size.height });
    const kids = children.get(id) ?? [];
    const kidsWidth = kids.reduce((sum, kid) => sum + (widths.get(kid) ?? 0), 0) + Math.max(0, kids.length - 1) * TREE_H_GAP;
    let cursor = left + (width - kidsWidth) / 2;
    for (const kid of kids) {
      placeSubtree(kid, cursor, top + size.height + TREE_V_GAP);
      cursor += (widths.get(kid) ?? 0) + TREE_H_GAP;
    }
  };
  placeSubtree('hub', -total / 2, 0);
  return { boxes, parentOf };
}

interface SceneOptions {
  alert: InvestigationAlert;
  model: InvestigationModel;
  run?: RcaRun;
  sparkline?: number[];
}

export interface InvestigationScene {
  nodes: InvestigationFlowNode[];
  edges: InvestigationFlowEdge[];
}

export function buildInvestigationScene({ alert, model, run, sparkline }: SceneOptions): InvestigationScene {
  const nodes: InvestigationFlowNode[] = [];
  const frames: InvestigationFlowNode[] = [];
  const edges: InvestigationFlowEdge[] = [];
  const running = model.phase === 'running';

  const connect = (source: string, target: string, color = NEUTRAL_EDGE, dashed = false) =>
    edges.push({
      id: `${source}->${target}`,
      source,
      target,
      type: 'default',
      animated: running,
      style: edgeStyle(color, dashed),
      markerEnd: { type: MarkerType.ArrowClosed, color, width: 14, height: 14 },
    });

  const place = (id: string, data: InvestigationNodeData, centerX: number, top: number, size: { width: number; height: number }) => {
    nodes.push({
      id,
      type: data.kind,
      data,
      position: { x: centerX - size.width / 2, y: top },
      width: size.width,
      height: size.height,
      draggable: false,
      selectable: data.kind !== 'placeholder',
    });
  };

  const frame = (id: string, label: string, left: number, top: number, width: number, height: number) => {
    frames.push({
      id,
      type: 'frame',
      data: { kind: 'frame', label, width, height },
      position: { x: left, y: top },
      width,
      height,
      draggable: false,
      selectable: false,
      focusable: false,
      zIndex: -1,
      style: { pointerEvents: 'none' },
    });
  };

  // 1. Alert
  place('alert', { kind: 'alert', alert, sparkline }, 0, 0, SIZE.alert);
  let cursor = SIZE.alert.height + SECTION_GAP;

  // 2. Context collection + initial findings
  const steps = model.steps;
  const rows: InvestigationStep[][] = [];
  for (let index = 0; index < steps.length; index += STEPS_PER_ROW) rows.push(steps.slice(index, index + STEPS_PER_ROW));
  const rowWidth = (count: number) => count * SIZE.step.width + Math.max(0, count - 1) * STEP_GAP;
  const contentWidth = Math.max(SIZE.findings.width, ...rows.map((row) => rowWidth(row.length)));
  const frameTop = cursor;
  let inner = frameTop + FRAME_PAD + FRAME_HEADER;
  rows.forEach((row, rowIndex) => {
    const width = rowWidth(row.length);
    row.forEach((step, column) => {
      const centerX = -width / 2 + column * (SIZE.step.width + STEP_GAP) + SIZE.step.width / 2;
      const id = `step:${step.phase}`;
      place(id, { kind: 'step', step }, centerX, inner, SIZE.step);
      if (rowIndex === 0) connect('alert', id, step.tone === 'running' ? ACTIVE_EDGE : NEUTRAL_EDGE);
      if (rowIndex === rows.length - 1) connect(id, 'findings');
    });
    // Rows wrap left to right; every card in the full row above feeds the card below it.
    (rows[rowIndex - 1] ?? []).forEach((above, column) => {
      const below = row[Math.min(column, row.length - 1)];
      connect(`step:${above.phase}`, `step:${below.phase}`, below.tone === 'running' ? ACTIVE_EDGE : NEUTRAL_EDGE);
    });
    inner += SIZE.step.height + STEP_GAP;
  });
  if (rows.length > 0) inner += 16;
  else connect('alert', 'findings', running ? ACTIVE_EDGE : NEUTRAL_EDGE);

  const report = run?.report;
  place(
    'findings',
    {
      kind: 'findings',
      phase: model.phase,
      summary: report?.summary,
      confidence: report && model.phase === 'completed' ? report.overall_confidence : undefined,
      missing: report?.missing_data ?? [],
    },
    0,
    inner,
    SIZE.findings,
  );
  inner += SIZE.findings.height + FRAME_PAD;
  frame(
    'frame:context',
    'Thu thập ngữ cảnh',
    -contentWidth / 2 - FRAME_PAD,
    frameTop,
    contentWidth + FRAME_PAD * 2,
    inner - frameTop,
  );
  cursor = inner + SECTION_GAP;

  // 3. Hypothesis investigation tree
  if (model.phase === 'none' || model.phase === 'failed' || model.phase === 'insufficient') {
    return { nodes: [...frames, ...nodes], edges };
  }

  const hypotheses = model.hypotheses;
  const tree = layoutHypothesisTree(hypotheses);
  const placed = Array.from(tree.boxes.values());
  const minX = Math.min(...placed.map((box) => box.centerX - box.width / 2));
  const maxX = Math.max(...placed.map((box) => box.centerX + box.width / 2));
  const maxY = Math.max(...placed.map((box) => box.top + box.height));
  const treeTop = cursor + FRAME_PAD + FRAME_HEADER;
  const top = (id: string) => treeTop + tree.boxes.get(id)!.top;
  const centerX = (id: string) => tree.boxes.get(id)!.centerX;

  place('hub', { kind: 'hub', counts: countHypotheses(hypotheses), pending: running }, centerX('hub'), top('hub'), SIZE.hub);
  connect('findings', 'hub', running ? ACTIVE_EDGE : NEUTRAL_EDGE);
  if (hypotheses.length === 0) {
    place(
      'hyp:pending',
      { kind: 'placeholder', label: running ? 'Đang hình thành giả thuyết…' : 'Không có giả thuyết' },
      centerX('hyp:pending'),
      top('hyp:pending'),
      SIZE.placeholder,
    );
    connect('hub', 'hyp:pending', ACTIVE_EDGE, true);
  }
  for (const item of hypotheses) {
    const id = `hyp:${item.id}`;
    place(id, { kind: 'hypothesis', hypothesis: item, selectable: true }, centerX(id), top(id), SIZE.hypothesis);
    connect(tree.parentOf.get(id) ?? 'hub', id, STATUS_COLOR[item.status], item.status === 'INVALIDATED');
  }

  const treeBottom = treeTop + maxY + FRAME_PAD;
  frame('frame:hypotheses', 'Điều tra giả thuyết', minX - FRAME_PAD, cursor, maxX - minX + FRAME_PAD * 2, treeBottom - cursor);
  cursor = treeBottom + SECTION_GAP;

  // 4. Conclusion
  if (model.phase === 'completed' && report) {
    const lead = [...report.root_causes].sort((left, right) => left.rank - right.rank)[0];
    place(
      'conclusion',
      {
        kind: 'conclusion',
        title: lead?.title ?? report.summary,
        confidence: report.overall_confidence,
        actions: report.suggested_actions.length,
      },
      0,
      cursor,
      SIZE.conclusion,
    );
    const causes = hypotheses.filter((item) => item.root_cause_rank != null);
    if (causes.length === 0) connect('hub', 'conclusion');
    for (const item of causes) connect(`hyp:${item.id}`, 'conclusion', STATUS_COLOR[item.status]);
  }

  return { nodes: [...frames, ...nodes], edges };
}
