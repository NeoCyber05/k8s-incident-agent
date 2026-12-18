import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Background, Panel, ReactFlow } from '@xyflow/react';
import type { ReactFlowInstance } from '@xyflow/react';
import { ArrowUpToLine, Maximize, Minus, Plus } from 'lucide-react';
import '@xyflow/react/dist/style.css';
import type { AlertDetail, MetricSeries, RcaRun, TraceEvent } from '../../api/types';
import { fetchTelemetryQueryRange } from '../dashboard/api';
import { InvestigationDrawer } from './InvestigationDrawer';
import { HypothesisStatusIcon, investigationNodeTypes } from './InvestigationNodes';
import {
  buildInvestigationScene,
  countHypotheses,
  deriveInvestigation,
  nodeIdFor,
  selectionFor,
  STATUS_LABEL,
} from './model';
import type { InvestigationFlowEdge, InvestigationFlowNode, InvestigationSelection } from './model';
import './investigation.css';

// Below this zoom node text stops being legible; prefer scrolling over shrinking further.
const MIN_READABLE_ZOOM = 0.62;
const VIEW_PADDING = 24;
// Keep in sync with `.inv-drawer { width: min(600px, 94%) }`.
const DRAWER_MAX_WIDTH = 600;
const DRAWER_MAX_RATIO = 0.94;

const sparklineFrom = (series?: MetricSeries[]) => {
  const values = series?.[0]?.values.map(([, value]) => Number(value)).filter(Number.isFinite) ?? [];
  return values.some((value) => value > 0) ? values : undefined;
};

function useAlertSparkline(service: string, startsAt: string, endsAt?: string | null) {
  // Pin the window once so the query key (and the request) stays stable across renders.
  const [range] = useState(() => {
    const start = Math.floor(new Date(startsAt).getTime() / 1000) - 10 * 60;
    const end = endsAt ? Math.floor(new Date(endsAt).getTime() / 1000) + 5 * 60 : Math.floor(Date.now() / 1000);
    return { start, end };
  });
  const query = (expr: string) => ({
    queryKey: ['investigation-sparkline', expr, range.start, range.end],
    queryFn: () => fetchTelemetryQueryRange({ query: expr, start: range.start, end: range.end, step: '30s' }),
    enabled: Boolean(service) && Number.isFinite(range.start),
    staleTime: 60_000,
    retry: false,
  });
  const errors = useQuery(query(`sum(rate(http_requests_total{service="${service}",status=~"5.."}[1m]))`));
  const traffic = useQuery(query(`sum(rate(http_requests_total{service="${service}"}[1m]))`));
  return sparklineFrom(errors.data?.result) ?? sparklineFrom(traffic.data?.result);
}

export interface InvestigationCanvasProps {
  alert: AlertDetail;
  run?: RcaRun;
  liveTrace?: TraceEvent[];
  onAsk?: (prompt: string) => void;
  /** Opens a node from outside (e.g. the chat's investigation trail); a new nonce re-opens the same node. */
  focus?: { selection: InvestigationSelection; nonce: number } | null;
  /** Node lit up while its counterpart outside the canvas is hovered. */
  linkedNodeId?: string | null;
}

export const InvestigationCanvas: React.FC<InvestigationCanvasProps> = ({ alert, run, liveTrace, onAsk, focus, linkedNodeId }) => {
  const [selection, setSelection] = useState<InvestigationSelection | null>(null);
  const flow = useRef<ReactFlowInstance<InvestigationFlowNode, InvestigationFlowEdge> | null>(null);
  const canvasRef = useRef<HTMLElement>(null);
  const sparkline = useAlertSparkline(alert.service, alert.starts_at, alert.ends_at);

  const model = useMemo(() => deriveInvestigation(run, liveTrace), [run, liveTrace]);
  const scene = useMemo(
    () =>
      buildInvestigationScene({
        alert: {
          name: alert.alert_name,
          service: alert.service,
          severity: alert.severity,
          status: alert.status,
          startsAt: alert.starts_at,
          summary: alert.annotations.summary,
        },
        model,
        run,
        sparkline,
      }),
    [alert, model, run, sparkline],
  );
  const selectedId = selection ? nodeIdFor(selection) : null;
  const nodes = useMemo(
    () => scene.nodes.map((node) => ({ ...node, selected: node.id === selectedId, className: node.id === linkedNodeId ? 'is-linked' : undefined })),
    [scene, selectedId, linkedNodeId],
  );
  const counts = countHypotheses(model.hypotheses);
  const layoutKey = scene.nodes.map((node) => node.id).join('|');

  /**
   * Fit the whole graph when it stays readable; otherwise keep a readable zoom
   * and pin the view to the top (alert first), letting the operator scroll down.
   */
  const fitReadable = (duration = 300) => {
    const instance = flow.current;
    const element = canvasRef.current;
    if (!instance || !element || element.clientWidth === 0 || scene.nodes.length === 0) return;
    const left = Math.min(...scene.nodes.map((node) => node.position.x));
    const right = Math.max(...scene.nodes.map((node) => node.position.x + (node.width ?? 0)));
    const top = Math.min(...scene.nodes.map((node) => node.position.y));
    const bottom = Math.max(...scene.nodes.map((node) => node.position.y + (node.height ?? 0)));
    const width = element.clientWidth - VIEW_PADDING * 2;
    const height = element.clientHeight - VIEW_PADDING * 2;
    const fit = Math.min(width / (right - left), height / (bottom - top), 1);
    const zoom = Math.max(fit, MIN_READABLE_ZOOM);
    const x = (element.clientWidth - (right - left) * zoom) / 2 - left * zoom;
    const y = fit >= MIN_READABLE_ZOOM
      ? (element.clientHeight - (bottom - top) * zoom) / 2 - top * zoom
      : VIEW_PADDING - top * zoom;
    void instance.setViewport({ x, y, zoom }, { duration });
  };

  useEffect(() => {
    const frame = requestAnimationFrame(() => fitReadable());
    return () => cancelAnimationFrame(frame);
    // Re-fit only when the set of nodes changes, not on every data refresh.
  }, [layoutKey]);

  const select = (node: InvestigationFlowNode) => {
    const next = selectionFor(node);
    if (!next) return;
    setSelection(next);
    const instance = flow.current;
    const width = canvasRef.current?.clientWidth ?? 0;
    if (!instance || !width) return;
    // The drawer covers the right side of the canvas; centre the node in the strip left of it.
    const zoom = instance.getZoom();
    const drawerWidth = Math.min(DRAWER_MAX_WIDTH, width * DRAWER_MAX_RATIO);
    const centerX = node.position.x + (node.width ?? 0) / 2 + drawerWidth / 2 / zoom;
    const centerY = node.position.y + (node.height ?? 0) / 2;
    void instance.setCenter(centerX, centerY, { zoom, duration: 250 });
  };

  useEffect(() => {
    if (!focus) return;
    const node = scene.nodes.find((candidate) => candidate.id === nodeIdFor(focus.selection));
    if (node) select(node);
    // Only a new focus request should move the canvas.
  }, [focus]);

  return (
    <section
      ref={canvasRef}
      className="inv-canvas"
      aria-label="Sơ đồ điều tra"
      onKeyDown={(event) => {
        if (event.key === 'Escape' && selection) {
          event.stopPropagation();
          setSelection(null);
          return;
        }
        if (event.key !== 'Enter' && event.key !== ' ') return;
        const target = event.target as HTMLElement;
        if (!target.classList.contains('react-flow__node')) return;
        const node = scene.nodes.find((item) => item.id === target.getAttribute('data-id'));
        if (node) {
          event.preventDefault();
          select(node);
        }
      }}
    >
      <ReactFlow<InvestigationFlowNode, InvestigationFlowEdge>
        nodes={nodes}
        edges={scene.edges}
        nodeTypes={investigationNodeTypes}
        onInit={(instance) => {
          flow.current = instance;
          requestAnimationFrame(() => fitReadable(0));
        }}
        onNodeClick={(_, node) => select(node)}
        onPaneClick={() => setSelection(null)}
        nodesDraggable={false}
        nodesConnectable={false}
        edgesFocusable={false}
        deleteKeyCode={null}
        minZoom={0.2}
        maxZoom={1.6}
        colorMode="dark"
        proOptions={{ hideAttribution: true }}
      >
        <Background color="#232d38" gap={22} size={1} />
        <Panel position="top-left">
          <div className="inv-zoom" role="group" aria-label="Điều khiển thu phóng">
            <button type="button" onClick={() => void flow.current?.zoomIn({ duration: 200 })} aria-label="Phóng to">
              <Plus size={15} />
            </button>
            <button type="button" onClick={() => void flow.current?.zoomOut({ duration: 200 })} aria-label="Thu nhỏ">
              <Minus size={15} />
            </button>
            <button
              type="button"
              onClick={() => void flow.current?.fitView({ padding: 0.08, duration: 250, maxZoom: 1 })}
              aria-label="Xem toàn cảnh"
              title="Xem toàn cảnh"
            >
              <Maximize size={14} />
            </button>
            <button type="button" onClick={() => fitReadable(250)} aria-label="Về đầu sơ đồ" title="Về đầu sơ đồ">
              <ArrowUpToLine size={14} />
            </button>
          </div>
        </Panel>
        <Panel position="top-right">
          <div className="inv-legend" aria-label="Chú giải giả thuyết">
            <span className="inv-legend-title">Giả thuyết</span>
            {(['VALIDATED', 'INCONCLUSIVE', 'INVALIDATED'] as const).map((status) => (
              <span key={status} className="inv-legend-item" data-status={status}>
                <HypothesisStatusIcon status={status} size={14} />
                {STATUS_LABEL[status]}
                <b>{counts[status]}</b>
              </span>
            ))}
          </div>
        </Panel>
      </ReactFlow>
      {selection ? (
        <InvestigationDrawer
          selection={selection}
          model={model}
          run={run}
          alert={alert}
          onClose={() => setSelection(null)}
          onSelect={setSelection}
          onAsk={onAsk}
        />
      ) : null}
    </section>
  );
};
