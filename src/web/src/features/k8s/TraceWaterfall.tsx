import React, { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  AlertOctagon,
  ArrowUpRight,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Flame,
  RotateCw,
  Search,
} from 'lucide-react';
import { StatePanel } from '../../components/StatePanel';
import { fetchK8sTraces, k8sKeys } from './api';
import type { K8sTraceSpan, K8sTraceWaterfall } from './types';

interface TraceWaterfallProps {
  namespace?: string;
  initialService?: string;
  durationMinutes?: number;
  refreshInterval?: number;
}

const SERVICE_TONES = [
  'var(--k8s-accent-1)',
  'var(--k8s-healthy)',
  'var(--k8s-accent-2)',
  'var(--k8s-pending)',
  'var(--k8s-accent-3)',
];

function formatDurationMs(ms: number): string {
  if (!Number.isFinite(ms)) return '—';
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  if (ms >= 10) return `${ms.toFixed(1)} ms`;
  return `${ms.toFixed(2)} ms`;
}

export const TraceWaterfall: React.FC<TraceWaterfallProps> = ({
  namespace,
  initialService = '',
  durationMinutes = 15,
  refreshInterval = 30000,
}) => {
  const [serviceInput, setServiceInput] = useState(initialService);
  const [submittedService, setSubmittedService] = useState(initialService);
  const [onlyErrors, setOnlyErrors] = useState(false);
  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(null);
  const [selectedSpanId, setSelectedSpanId] = useState<string | null>(null);
  const [collapsedSpans, setCollapsedSpans] = useState<Set<string>>(new Set());

  const query = useQuery({
    queryKey: k8sKeys.traces({
      service: submittedService || undefined,
      namespace: namespace || undefined,
      durationMinutes,
      onlyErrors,
    }),
    queryFn: ({ signal }) =>
      fetchK8sTraces({
        service: submittedService || undefined,
        namespace: namespace || undefined,
        durationMinutes,
        onlyErrors,
        limit: 20,
        signal,
      }),
    refetchInterval: refreshInterval || false,
  });

  const traces = query.data?.items ?? [];
  const activeTrace: K8sTraceWaterfall | null = useMemo(() => {
    if (traces.length === 0) return null;
    return traces.find((t) => t.trace_id === selectedTraceId) ?? traces[0];
  }, [traces, selectedTraceId]);

  const serviceColorMap = useMemo(() => {
    const map = new Map<string, string>();
    (activeTrace?.services ?? []).forEach((svc, idx) => {
      map.set(svc, SERVICE_TONES[idx % SERVICE_TONES.length]);
    });
    return map;
  }, [activeTrace]);

  const visibleSpans = useMemo(() => {
    if (!activeTrace) return [];
    const hiddenParents = new Set<string>();
    const result: K8sTraceSpan[] = [];
    for (const span of activeTrace.spans) {
      if (span.parent_span_id && (collapsedSpans.has(span.parent_span_id) || hiddenParents.has(span.parent_span_id))) {
        hiddenParents.add(span.span_id);
        continue;
      }
      result.push(span);
    }
    return result;
  }, [activeTrace, collapsedSpans]);

  const activeSpan = useMemo(
    () => activeTrace?.spans.find((s) => s.span_id === selectedSpanId) ?? null,
    [activeTrace, selectedSpanId],
  );

  const toggleCollapse = (spanId: string) => {
    setCollapsedSpans((prev) => {
      const next = new Set(prev);
      if (next.has(spanId)) next.delete(spanId);
      else next.add(spanId);
      return next;
    });
  };

  const totalMs = Math.max(activeTrace?.duration_ms ?? 1, 0.01);
  const rulerTicks = [0, 0.25, 0.5, 0.75, 1];

  return (
    <section className="k8s-card k8s-trace-card" aria-label="Biểu đồ Trace Waterfall phân tán">
      <header className="k8s-card-head">
        <div className="k8s-card-title">
          <h3>Trace Waterfall (Grafana Tempo)</h3>
          <p className="k8s-card-sub">
            Phân rã chuỗi gọi phân tán theo độ sâu span, đánh dấu nhánh găng (critical path) và điểm phát sinh lỗi.
          </p>
        </div>
        <div className="k8s-card-controls">
          <form
            className="k8s-trace-filter-form"
            onSubmit={(e) => {
              e.preventDefault();
              setSubmittedService(serviceInput.trim());
            }}
          >
            <div className="ui-search k8s-trace-search">
              <Search size={13} aria-hidden="true" />
              <input
                type="search"
                aria-label="Lọc trace theo tên dịch vụ"
                placeholder="Lọc dịch vụ (vd: frontend, geo)…"
                value={serviceInput}
                onChange={(e) => setServiceInput(e.target.value)}
              />
            </div>
            <label className="k8s-checkbox-pill">
              <input
                type="checkbox"
                checked={onlyErrors}
                onChange={(e) => setOnlyErrors(e.target.checked)}
              />
              <span>Chỉ trace lỗi</span>
            </label>
            <button type="submit" className="button">Lọc</button>
          </form>
          <button
            type="button"
            className="button button-icon"
            aria-label="Làm mới danh sách trace"
            onClick={() => void query.refetch()}
            disabled={query.isFetching}
          >
            <RotateCw size={14} className={query.isFetching ? 'is-spinning' : ''} />
          </button>
        </div>
      </header>

      {query.isPending ? (
        <StatePanel state="loading" title="Đang truy vấn traces từ Tempo…" />
      ) : query.isError ? (
        <StatePanel
          state="error"
          title="Không truy vấn được traces"
          description={query.error.message}
          action={
            <button type="button" className="button" onClick={() => void query.refetch()}>
              Tải lại traces
            </button>
          }
        />
      ) : traces.length === 0 ? (
        <StatePanel
          state={query.data?.source === 'unavailable' ? 'unavailable' : 'empty'}
          title={
            query.data?.source === 'unavailable'
              ? 'Chưa kết nối được Grafana Tempo'
              : 'Chưa có trace nào trong cửa sổ thời gian này'
          }
          description={
            query.data?.source === 'unavailable'
              ? 'Kiểm tra dịch vụ Tempo (cổng 3200) hoặc cấu hình trace_endpoint trong danh mục telemetry.'
              : 'Thử mở rộng khoảng thời gian hoặc bỏ bộ lọc dịch vụ / lỗi.'
          }
        />
      ) : (
        <div className="k8s-trace-layout">
          {/* Trace List Rail */}
          <div className="k8s-trace-list" role="listbox" aria-label="Danh sách trace gần đây">
            {traces.map((trace) => {
              const selected = activeTrace?.trace_id === trace.trace_id;
              return (
                <button
                  key={trace.trace_id}
                  type="button"
                  role="option"
                  aria-selected={selected}
                  className={`k8s-trace-item${selected ? ' is-selected' : ''}`}
                  onClick={() => {
                    setSelectedTraceId(trace.trace_id);
                    setSelectedSpanId(null);
                    setCollapsedSpans(new Set());
                  }}
                >
                  <div className="k8s-trace-item-top">
                    <strong className="mono">{trace.root_service}</strong>
                    <span className="mono k8s-trace-dur">{formatDurationMs(trace.duration_ms)}</span>
                  </div>
                  <span className="k8s-trace-op">{trace.root_operation}</span>
                  <div className="k8s-trace-item-foot">
                    <span className="mono">{trace.span_count} spans</span>
                    {trace.error_count > 0 ? (
                      <span className="k8s-trace-err-pill">
                        <AlertOctagon size={11} aria-hidden="true" />
                        {trace.error_count} lỗi
                      </span>
                    ) : (
                      <span className="k8s-trace-ok-pill">
                        <CheckCircle2 size={11} aria-hidden="true" />
                        OK
                      </span>
                    )}
                  </div>
                </button>
              );
            })}
          </div>

          {/* Waterfall Timeline */}
          {activeTrace && (
            <div className="k8s-waterfall-main">
              <div className="k8s-waterfall-summary">
                <div>
                  <strong className="mono">{activeTrace.root_service}</strong>
                  <span className="k8s-wf-op">{activeTrace.root_operation}</span>
                </div>
                <div className="k8s-wf-meta mono">
                  <span>Trace {activeTrace.trace_id.slice(0, 12)}</span>
                  <span>Tổng {formatDurationMs(activeTrace.duration_ms)}</span>
                  <span>{activeTrace.services.length} dịch vụ</span>
                </div>
              </div>

              {/* Legend */}
              <div className="k8s-legend-row">
                {activeTrace.services.slice(0, 6).map((svc) => (
                  <span key={svc} className="k8s-legend-item">
                    <i className="k8s-swatch" style={{ background: serviceColorMap.get(svc) }} aria-hidden="true" />
                    {svc}
                  </span>
                ))}
                <span className="k8s-legend-item">
                  <Flame size={12} aria-hidden="true" className="k8s-crit-icon" />
                  Critical path
                </span>
              </div>

              {/* Ruler Header */}
              <div className="k8s-wf-ruler" aria-hidden="true">
                <div className="k8s-wf-label-col">Dịch vụ / Operation</div>
                <div className="k8s-wf-bar-col">
                  {rulerTicks.map((ratio) => (
                    <span
                      key={ratio}
                      className="k8s-wf-tick mono"
                      style={{ left: `${ratio * 100}%` }}
                    >
                      {formatDurationMs(totalMs * ratio)}
                    </span>
                  ))}
                </div>
              </div>

              {/* Span Rows */}
              <div className="k8s-wf-rows" role="tree" aria-label="Cây span của trace">
                {visibleSpans.map((span) => {
                  const leftPct = Math.min(99, (span.start_offset_ms / totalMs) * 100);
                  const widthPct = Math.max(0.8, Math.min(100 - leftPct, (span.duration_ms / totalMs) * 100));
                  const barColor = span.error
                    ? 'var(--k8s-danger)'
                    : serviceColorMap.get(span.service) ?? 'var(--k8s-accent-1)';
                  const isCollapsed = collapsedSpans.has(span.span_id);
                  const isSelected = selectedSpanId === span.span_id;

                  return (
                    <div
                      key={span.span_id}
                      role="treeitem"
                      aria-level={span.depth + 1}
                      aria-expanded={span.has_children ? !isCollapsed : undefined}
                      aria-selected={isSelected}
                      className={`k8s-wf-row${isSelected ? ' is-selected' : ''}${span.error ? ' is-error' : ''}`}
                      onClick={() => setSelectedSpanId((cur) => (cur === span.span_id ? null : span.span_id))}
                    >
                      <div
                        className="k8s-wf-label-col"
                        style={{ paddingInlineStart: `${8 + Math.min(span.depth, 6) * 16}px` }}
                      >
                        {span.has_children ? (
                          <button
                            type="button"
                            className="k8s-wf-toggle"
                            aria-label={isCollapsed ? `Mở rộng ${span.operation}` : `Thu gọn ${span.operation}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              toggleCollapse(span.span_id);
                            }}
                          >
                            {isCollapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
                          </button>
                        ) : (
                          <span className="k8s-wf-leaf-spacer" aria-hidden="true" />
                        )}
                        <i className="k8s-swatch" style={{ background: barColor }} aria-hidden="true" />
                        <span className="k8s-wf-svc mono">{span.service}</span>
                        <span className="k8s-wf-name">{span.operation}</span>
                        {span.error && <AlertOctagon size={12} className="k8s-err-icon" aria-label="Span lỗi" />}
                        {span.critical_path && !span.error && (
                          <Flame size={11} className="k8s-crit-icon" aria-label="Nhánh găng" />
                        )}
                      </div>

                      <div className="k8s-wf-bar-col">
                        {rulerTicks.slice(1, -1).map((ratio) => (
                          <span
                            key={ratio}
                            className="k8s-wf-gridline"
                            style={{ left: `${ratio * 100}%` }}
                            aria-hidden="true"
                          />
                        ))}
                        <div
                          className={`k8s-wf-bar${span.critical_path ? ' is-critical' : ''}`}
                          style={{
                            left: `${leftPct}%`,
                            width: `${widthPct}%`,
                            background: barColor,
                          }}
                          title={`${span.service} · ${span.operation} (${formatDurationMs(span.duration_ms)}, self ${formatDurationMs(span.self_time_ms)})`}
                        />
                        <span
                          className="k8s-wf-bar-dur mono"
                          style={{ left: `${Math.min(86, leftPct + widthPct + 1)}%` }}
                        >
                          {formatDurationMs(span.duration_ms)}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Span Inspector */}
              {activeSpan && (
                <div className="k8s-span-detail" role="region" aria-label="Chi tiết span đang chọn">
                  <div className="k8s-span-detail-head">
                    <div>
                      <strong className="mono">{activeSpan.service}</strong>
                      <span> · {activeSpan.operation}</span>
                    </div>
                    <Link
                      className="dash-panel-link"
                      to={`/cloud-topology?service=${encodeURIComponent(activeSpan.service)}`}
                    >
                      Xem trên Topology <ArrowUpRight size={13} aria-hidden="true" />
                    </Link>
                  </div>
                  <dl className="k8s-span-meta">
                    <div><dt>Span ID</dt><dd className="mono">{activeSpan.span_id}</dd></div>
                    <div><dt>Loại</dt><dd className="mono">{activeSpan.kind}</dd></div>
                    <div><dt>Bắt đầu tại</dt><dd className="mono">+{formatDurationMs(activeSpan.start_offset_ms)}</dd></div>
                    <div><dt>Tổng thời lượng</dt><dd className="mono">{formatDurationMs(activeSpan.duration_ms)}</dd></div>
                    <div><dt>Self time</dt><dd className="mono">{formatDurationMs(activeSpan.self_time_ms)}</dd></div>
                    <div><dt>Trạng thái</dt><dd>{activeSpan.error ? `Lỗi: ${activeSpan.status_message || 'ERROR'}` : 'Bình thường'}</dd></div>
                  </dl>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
};
