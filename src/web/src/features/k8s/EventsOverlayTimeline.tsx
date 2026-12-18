import React, { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, BellRing, Info, RotateCw } from 'lucide-react';
import { SegmentedControl } from '../../components/SegmentedControl';
import { StatePanel } from '../../components/StatePanel';
import { fetchK8sEventsOverlay, k8sKeys } from './api';
import type { EventsOverlayMetric, K8sOverlayEvent } from './types';

interface EventsOverlayTimelineProps {
  namespace?: string;
  windowMinutes?: number;
  refreshInterval?: number;
  involvedName?: string;
}

const METRIC_OPTIONS: { value: EventsOverlayMetric; label: string }[] = [
  { value: 'cpu', label: 'CPU cụm' },
  { value: 'restarts', label: 'Pod restarts' },
  { value: 'errors', label: 'Lỗi 5xx' },
  { value: 'latency', label: 'Độ trễ p95' },
];

type EventFilter = 'all' | 'Warning' | 'Normal';

function formatAxisTime(epochSec: number): string {
  return new Date(epochSec * 1000).toLocaleTimeString('vi-VN', {
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

function formatMetricNum(value: number, unit: string): string {
  if (unit === '%') return `${value.toFixed(1)}%`;
  if (value >= 1000) return `${(value / 1000).toFixed(1)}k`;
  if (value >= 10) return value.toFixed(1);
  if (value >= 0.01) return value.toFixed(2);
  return '0';
}

export const EventsOverlayTimeline: React.FC<EventsOverlayTimelineProps> = ({
  namespace,
  windowMinutes = 60,
  refreshInterval = 15000,
  involvedName,
}) => {
  const [metric, setMetric] = useState<EventsOverlayMetric>('cpu');
  const [eventType, setEventType] = useState<EventFilter>('all');
  const [selectedEventId, setSelectedEventId] = useState<string | null>(null);

  const query = useQuery({
    queryKey: k8sKeys.events({ namespace, metric, eventType, windowMinutes, involvedName }),
    queryFn: ({ signal }) =>
      fetchK8sEventsOverlay({
        namespace: namespace || undefined,
        metric,
        eventType: eventType === 'all' ? undefined : eventType,
        windowMinutes,
        involvedName,
        signal,
      }),
    refetchInterval: refreshInterval || false,
  });

  const data = query.data;
  const events = data?.events ?? [];
  const metricOverlay = data?.metric_overlay;

  const { points, minTime, maxTime, maxVal } = useMemo(() => {
    const start = data?.start ?? Math.floor(Date.now() / 1000) - windowMinutes * 60;
    const end = data?.end ?? Math.floor(Date.now() / 1000);
    const firstSeries = metricOverlay?.series?.[0];
    const pts = (firstSeries?.values ?? []).map(([ts, raw]) => ({
      time: ts,
      value: Math.max(0, Number.parseFloat(raw) || 0),
    }));
    const peak = pts.reduce((acc, p) => Math.max(acc, p.value), 0);
    return {
      points: pts,
      minTime: start,
      maxTime: Math.max(end, start + 60),
      maxVal: peak > 0 ? peak * 1.15 : 1,
    };
  }, [data, metricOverlay, windowMinutes]);

  const selectedEvent: K8sOverlayEvent | null = useMemo(
    () => events.find((ev) => ev.id === selectedEventId) ?? null,
    [events, selectedEventId],
  );

  const width = 760;
  const height = 220;
  const pad = { top: 18, right: 20, bottom: 42, left: 52 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  const getX = (epoch: number) => {
    const clamped = Math.min(maxTime, Math.max(minTime, epoch));
    return pad.left + ((clamped - minTime) / (maxTime - minTime)) * plotW;
  };
  const getY = (val: number) => pad.top + plotH - (val / maxVal) * plotH;

  const linePath = useMemo(() => {
    if (points.length === 0) return '';
    return points
      .map((pt, idx) => `${idx === 0 ? 'M' : 'L'} ${getX(pt.time).toFixed(1)} ${getY(pt.value).toFixed(1)}`)
      .join(' ');
  }, [points, minTime, maxTime, maxVal]);

  const areaPath = useMemo(() => {
    if (points.length < 2) return '';
    const firstX = getX(points[0].time).toFixed(1);
    const lastX = getX(points[points.length - 1].time).toFixed(1);
    const baseY = (pad.top + plotH).toFixed(1);
    return `${linePath} L ${lastX} ${baseY} L ${firstX} ${baseY} Z`;
  }, [linePath, points, minTime, maxTime]);

  const yTicks = [0, 0.33, 0.66, 1].map((ratio) => {
    const v = maxVal * ratio;
    return { y: getY(v), label: formatMetricNum(v, metricOverlay?.unit ?? '') };
  });

  const xTicks = [0, 0.25, 0.5, 0.75, 1].map((ratio) => {
    const t = minTime + (maxTime - minTime) * ratio;
    return { x: getX(t), label: formatAxisTime(t) };
  });

  const inWindowEvents = useMemo(
    () => events.filter((ev) => ev.epoch_sec >= minTime - 60 && ev.epoch_sec <= maxTime + 60),
    [events, minTime, maxTime],
  );

  return (
    <section className="k8s-card k8s-events-card" aria-label="Dòng thời gian sự kiện K8s kết hợp chỉ số">
      <header className="k8s-card-head">
        <div className="k8s-card-title">
          <h3>Events Overlay Timeline</h3>
          <p className="k8s-card-sub">
            Đối chiếu trực tiếp sự kiện Kubernetes &amp; Alertmanager lên đường diễn biến chỉ số theo thời gian.
          </p>
        </div>
        <div className="k8s-card-controls">
          <SegmentedControl<EventsOverlayMetric>
            label="Chỉ số nền"
            value={metric}
            onChange={setMetric}
            options={METRIC_OPTIONS}
          />
          <SegmentedControl<EventFilter>
            label="Lọc mức độ sự kiện"
            value={eventType}
            onChange={setEventType}
            options={[
              { value: 'all', label: 'Tất cả', count: data?.summary.total },
              { value: 'Warning', label: 'Warning', count: data?.summary.warning, tone: 'warn' },
              { value: 'Normal', label: 'Normal', count: data?.summary.normal },
            ]}
          />
          <button
            type="button"
            className="button button-icon"
            aria-label="Làm mới dòng thời gian sự kiện"
            onClick={() => void query.refetch()}
            disabled={query.isFetching}
          >
            <RotateCw size={14} className={query.isFetching ? 'is-spinning' : ''} />
          </button>
        </div>
      </header>

      {query.isPending ? (
        <StatePanel state="loading" title="Đang tải dữ liệu Events Overlay…" />
      ) : query.isError ? (
        <StatePanel
          state="error"
          title="Không tải được dòng thời gian sự kiện"
          description={query.error.message}
          action={
            <button type="button" className="button" onClick={() => void query.refetch()}>
              Tải lại sự kiện K8s
            </button>
          }
        />
      ) : (
        <>
          <div className="k8s-legend-row">
            <span className="k8s-legend-item">
              <i className="k8s-swatch" data-series="usage" aria-hidden="true" />
              {metricOverlay?.label ?? 'Chỉ số'} {metricOverlay?.unit ? `(${metricOverlay.unit})` : ''}
            </span>
            <span className="k8s-legend-item">
              <i className="k8s-swatch k8s-swatch-diamond" data-series="warn" aria-hidden="true" />
              Sự kiện Warning ({data?.summary.warning ?? 0})
            </span>
            <span className="k8s-legend-item">
              <i className="k8s-swatch k8s-swatch-dot" data-series="normal" aria-hidden="true" />
              Sự kiện Normal ({data?.summary.normal ?? 0})
            </span>
          </div>

          <div className="k8s-timeline-svg-wrap">
            <svg
              viewBox={`0 0 ${width} ${height}`}
              className="k8s-timeline-svg"
              role="img"
              aria-label={`Biểu đồ ${metricOverlay?.label ?? 'chỉ số'} kết hợp ${inWindowEvents.length} sự kiện K8s`}
            >
              <defs>
                <linearGradient id="k8s-overlay-fill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="var(--k8s-accent-1)" stopOpacity={0.22} />
                  <stop offset="100%" stopColor="var(--k8s-accent-1)" stopOpacity={0} />
                </linearGradient>
              </defs>

              {/* Hairline Y gridlines */}
              {yTicks.map((t, idx) => (
                <g key={idx}>
                  <line
                    x1={pad.left}
                    y1={t.y}
                    x2={width - pad.right}
                    y2={t.y}
                    stroke="var(--k8s-rule)"
                    strokeWidth="1"
                  />
                  <text x={pad.left - 8} y={t.y + 3} textAnchor="end" className="k8s-axis-label">
                    {t.label}
                  </text>
                </g>
              ))}

              {/* Metric series */}
              {areaPath && <path d={areaPath} fill="url(#k8s-overlay-fill)" />}
              {linePath ? (
                <path
                  d={linePath}
                  fill="none"
                  stroke="var(--k8s-accent-1)"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              ) : (
                <text x={pad.left + plotW / 2} y={pad.top + plotH / 2} textAnchor="middle" className="k8s-axis-empty">
                  Chưa có mẫu chỉ số từ Prometheus trong cửa sổ {windowMinutes} phút
                </text>
              )}

              {/* Event rail baseline */}
              <line
                x1={pad.left}
                y1={pad.top + plotH + 14}
                x2={width - pad.right}
                y2={pad.top + plotH + 14}
                stroke="var(--token-line)"
                strokeWidth="1"
              />

              {/* Selected event vertical correlation crosshair */}
              {selectedEvent && (
                <line
                  x1={getX(selectedEvent.epoch_sec)}
                  y1={pad.top}
                  x2={getX(selectedEvent.epoch_sec)}
                  y2={pad.top + plotH + 14}
                  stroke={selectedEvent.type === 'Warning' ? 'var(--k8s-warn)' : 'var(--k8s-accent-1)'}
                  strokeWidth="1.5"
                />
              )}

              {/* Event markers overlaid on timeline */}
              {inWindowEvents.map((ev) => {
                const x = getX(ev.epoch_sec);
                const y = pad.top + plotH + 14;
                const isSelected = selectedEventId === ev.id;
                const isWarn = ev.type === 'Warning';
                return (
                  <g
                    key={ev.id}
                    className={`k8s-event-marker${isSelected ? ' is-selected' : ''}`}
                    role="button"
                    tabIndex={0}
                    aria-label={`${ev.type} ${ev.reason} trên ${ev.involved_name} lúc ${formatAxisTime(ev.epoch_sec)}`}
                    onClick={() => setSelectedEventId((cur) => (cur === ev.id ? null : ev.id))}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        setSelectedEventId((cur) => (cur === ev.id ? null : ev.id));
                      }
                    }}
                  >
                    <line
                      x1={x}
                      y1={pad.top + 4}
                      x2={x}
                      y2={y - 6}
                      stroke={isWarn ? 'var(--k8s-warn)' : 'var(--k8s-accent-2)'}
                      strokeWidth={isSelected ? 1.5 : 1}
                      opacity={isSelected ? 0.85 : 0.25}
                    />
                    {isWarn ? (
                      <polygon
                        points={`${x},${y - 6} ${x + 6},${y} ${x},${y + 6} ${x - 6},${y}`}
                        fill="var(--k8s-warn)"
                        stroke={isSelected ? 'var(--token-text)' : 'var(--ink)'}
                        strokeWidth={isSelected ? 1.5 : 1}
                      />
                    ) : (
                      <circle
                        cx={x}
                        cy={y}
                        r={isSelected ? 5 : 4}
                        fill="var(--k8s-accent-1)"
                        stroke={isSelected ? 'var(--token-text)' : 'var(--ink)'}
                        strokeWidth={isSelected ? 1.5 : 1}
                      />
                    )}
                    <title>{`${ev.reason} (${ev.involved_kind}/${ev.involved_name}): ${ev.message}`}</title>
                  </g>
                );
              })}

              {/* X-axis time ticks */}
              {xTicks.map((t, idx) => (
                <text
                  key={idx}
                  x={t.x}
                  y={height - 6}
                  textAnchor={idx === 0 ? 'start' : idx === xTicks.length - 1 ? 'end' : 'middle'}
                  className="k8s-axis-label"
                >
                  {t.label}
                </text>
              ))}
            </svg>
          </div>

          {selectedEvent && (
            <div className="k8s-selected-event-banner" role="region" aria-label="Chi tiết sự kiện đang chọn">
              <div className="k8s-selected-event-head">
                <span className="k8s-event-badge" data-type={selectedEvent.type.toLowerCase()}>
                  {selectedEvent.type === 'Warning' ? (
                    <AlertTriangle size={12} aria-hidden="true" />
                  ) : (
                    <Info size={12} aria-hidden="true" />
                  )}
                  {selectedEvent.reason}
                </span>
                <span className="mono k8s-muted">
                  {selectedEvent.involved_kind}/{selectedEvent.involved_name} · ns {selectedEvent.namespace}
                </span>
                <time className="mono k8s-muted" dateTime={selectedEvent.timestamp}>
                  {new Date(selectedEvent.timestamp).toLocaleTimeString('vi-VN')}
                </time>
                <button
                  type="button"
                  className="dashboard-inline-action"
                  onClick={() => setSelectedEventId(null)}
                >
                  Bỏ chọn
                </button>
              </div>
              <p className="k8s-selected-event-msg">{selectedEvent.message}</p>
            </div>
          )}

          {events.length === 0 ? (
            <p className="k8s-quiet-note">
              Không ghi nhận sự kiện Kubernetes hoặc cảnh báo Alertmanager trong cửa sổ {windowMinutes} phút.
            </p>
          ) : (
            <div className="k8s-events-feed-wrap" tabIndex={0} role="region" aria-label="Danh sách sự kiện K8s">
              <table className="k8s-table k8s-events-table">
                <caption className="visually-hidden">Danh sách sự kiện Kubernetes và Alertmanager</caption>
                <thead>
                  <tr>
                    <th scope="col">Thời gian</th>
                    <th scope="col">Loại &amp; Lý do</th>
                    <th scope="col">Đối tượng</th>
                    <th scope="col">Nội dung</th>
                    <th scope="col">Số lần</th>
                  </tr>
                </thead>
                <tbody>
                  {events.slice(0, 20).map((ev) => {
                    const isSelected = selectedEventId === ev.id;
                    return (
                      <tr
                        key={ev.id}
                        className={isSelected ? 'is-selected' : undefined}
                        onClick={() => setSelectedEventId((cur) => (cur === ev.id ? null : ev.id))}
                      >
                        <td className="mono">{formatAxisTime(ev.epoch_sec)}</td>
                        <td>
                          <span className="k8s-event-badge" data-type={ev.type.toLowerCase()}>
                            {ev.source === 'alertmanager' ? (
                              <BellRing size={11} aria-hidden="true" />
                            ) : ev.type === 'Warning' ? (
                              <AlertTriangle size={11} aria-hidden="true" />
                            ) : (
                              <Info size={11} aria-hidden="true" />
                            )}
                            {ev.reason}
                          </span>
                        </td>
                        <td className="mono">
                          {ev.involved_kind}/{ev.involved_name}
                          <small className="k8s-cell-sub">{ev.namespace}</small>
                        </td>
                        <td className="k8s-event-msg-cell">{ev.message}</td>
                        <td className="mono">{ev.count}×</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  );
};
