import React, { useMemo, useState } from 'react';
import { AlertTriangle, CheckCircle2, Cpu, HardDrive, Layers } from 'lucide-react';
import { SegmentedControl } from '../../components/SegmentedControl';
import type { K8sNamespaceBreakdown, K8sNodeCapacity } from './types';

type CapacityScope = 'nodes' | 'namespaces';
type CapacityMetric = 'cpu' | 'memory' | 'pods';

interface ClusterCapacityChartProps {
  nodes: K8sNodeCapacity[];
  namespaces: K8sNamespaceBreakdown[];
  loading?: boolean;
}

function formatCores(val: number | null): string {
  if (val == null || !Number.isFinite(val)) return '—';
  return val < 1 ? `${Math.round(val * 1000)}m` : `${val.toFixed(2)}c`;
}

function formatMemory(mi: number | null): string {
  if (mi == null || !Number.isFinite(mi)) return '—';
  return mi >= 1024 ? `${(mi / 1024).toFixed(2)} GiB` : `${Math.round(mi)} MiB`;
}

export const ClusterCapacityChart: React.FC<ClusterCapacityChartProps> = ({
  nodes,
  namespaces,
  loading = false,
}) => {
  const [scope, setScope] = useState<CapacityScope>('nodes');
  const [metric, setMetric] = useState<CapacityMetric>('cpu');
  const [activeRow, setActiveRow] = useState<string | null>(null);

  const rows = useMemo(() => {
    if (scope === 'nodes') {
      return nodes.map((node) => {
        if (metric === 'cpu') {
          const capacity = node.cpu_allocatable_cores ?? 0;
          const used = node.cpu_usage_cores ?? 0;
          const requested = node.cpu_request_cores ?? 0;
          const maxRef = Math.max(capacity, used, requested, 0.1);
          const pct = capacity > 0 ? Math.min(100, Math.round((used / capacity) * 100)) : null;
          return {
            id: node.name,
            label: node.name,
            sublabel: node.roles.join(', '),
            ready: node.ready,
            pressure: node.pressure,
            usedRatio: Math.min(1, used / maxRef),
            reqRatio: Math.min(1, requested / maxRef),
            usedText: formatCores(node.cpu_usage_cores),
            reqText: node.cpu_request_cores != null ? formatCores(node.cpu_request_cores) : null,
            capText: formatCores(node.cpu_allocatable_cores),
            pct,
          };
        }
        if (metric === 'memory') {
          const capacity = node.memory_allocatable_mi ?? 0;
          const used = node.memory_usage_mi ?? 0;
          const requested = node.memory_request_mi ?? 0;
          const maxRef = Math.max(capacity, used, requested, 1);
          const pct = capacity > 0 ? Math.min(100, Math.round((used / capacity) * 100)) : null;
          return {
            id: node.name,
            label: node.name,
            sublabel: node.roles.join(', '),
            ready: node.ready,
            pressure: node.pressure,
            usedRatio: Math.min(1, used / maxRef),
            reqRatio: Math.min(1, requested / maxRef),
            usedText: formatMemory(node.memory_usage_mi),
            reqText: node.memory_request_mi != null ? formatMemory(node.memory_request_mi) : null,
            capText: formatMemory(node.memory_allocatable_mi),
            pct,
          };
        }
        const capacity = node.pods_allocatable ?? 110;
        const used = node.pods_count;
        const maxRef = Math.max(capacity, used, 1);
        const pct = capacity > 0 ? Math.min(100, Math.round((used / capacity) * 100)) : null;
        return {
          id: node.name,
          label: node.name,
          sublabel: node.roles.join(', '),
          ready: node.ready,
          pressure: node.pressure,
          usedRatio: Math.min(1, used / maxRef),
          reqRatio: 0,
          usedText: `${used} pods`,
          reqText: null,
          capText: node.pods_allocatable != null ? `${node.pods_allocatable} max` : '—',
          pct,
        };
      });
    }

    const nsList = namespaces;
    const maxCpu = Math.max(...nsList.map((n) => n.cpu_usage_cores ?? 0), 0.1);
    const maxMem = Math.max(...nsList.map((n) => n.memory_usage_mi ?? 0), 1);
    const maxPods = Math.max(
      ...nsList.map((n) => n.pods_running + n.pods_pending + n.pods_failed + n.pods_crashloop + n.pods_unknown),
      1,
    );

    return nsList.map((ns) => {
      const totalPods = ns.pods_running + ns.pods_pending + ns.pods_failed + ns.pods_crashloop + ns.pods_unknown;
      const unhealthy = ns.pods_failed + ns.pods_crashloop > 0;
      if (metric === 'cpu') {
        const val = ns.cpu_usage_cores ?? 0;
        return {
          id: ns.namespace,
          label: ns.namespace,
          sublabel: `${ns.workloads_ready}/${ns.workloads_total} workloads`,
          ready: !unhealthy,
          pressure: unhealthy ? ['PodUnhealthy'] : [],
          usedRatio: Math.min(1, val / maxCpu),
          reqRatio: 0,
          usedText: formatCores(ns.cpu_usage_cores),
          reqText: null,
          capText: `${totalPods} pods`,
          pct: null,
        };
      }
      if (metric === 'memory') {
        const val = ns.memory_usage_mi ?? 0;
        return {
          id: ns.namespace,
          label: ns.namespace,
          sublabel: `${ns.workloads_ready}/${ns.workloads_total} workloads`,
          ready: !unhealthy,
          pressure: unhealthy ? ['PodUnhealthy'] : [],
          usedRatio: Math.min(1, val / maxMem),
          reqRatio: 0,
          usedText: formatMemory(ns.memory_usage_mi),
          reqText: null,
          capText: `${totalPods} pods`,
          pct: null,
        };
      }
      return {
        id: ns.namespace,
        label: ns.namespace,
        sublabel: `${ns.total_restarts} restarts`,
        ready: !unhealthy,
        pressure: unhealthy ? ['PodUnhealthy'] : [],
        usedRatio: Math.min(1, totalPods / maxPods),
        reqRatio: 0,
        usedText: `${totalPods} pods`,
        reqText: null,
        capText: `${ns.pods_running} running`,
        pct: totalPods > 0 ? Math.round((ns.pods_running / totalPods) * 100) : null,
      };
    });
  }, [nodes, namespaces, scope, metric]);

  const rowHeight = 46;
  const chartW = 520;
  const labelW = 148;
  const valueW = 136;
  const barAreaW = chartW - labelW - valueW;
  const svgHeight = Math.max(rows.length * rowHeight + 28, 120);
  const gridStops = [0, 0.25, 0.5, 0.75, 1];

  return (
    <section className="k8s-card k8s-capacity-card" aria-label="Năng lực tài nguyên cụm Kubernetes">
      <header className="k8s-card-head">
        <div className="k8s-card-title">
          <h3>Năng lực tài nguyên (Capacity)</h3>
          <p className="k8s-card-sub">
            {scope === 'nodes'
              ? 'So sánh mức sử dụng thực tế và request trên ngưỡng phân bổ (allocatable) của từng node.'
              : 'Phân bổ tiêu thụ tài nguyên theo từng namespace trong cụm.'}
          </p>
        </div>
        <div className="k8s-card-controls">
          <SegmentedControl<CapacityScope>
            label="Phạm vi dung lượng"
            value={scope}
            onChange={setScope}
            options={[
              { value: 'nodes', label: 'Node' },
              { value: 'namespaces', label: 'Namespace' },
            ]}
          />
          <SegmentedControl<CapacityMetric>
            label="Tài nguyên hiển thị"
            value={metric}
            onChange={setMetric}
            options={[
              { value: 'cpu', label: <><Cpu size={12} aria-hidden="true" />CPU</> },
              { value: 'memory', label: <><HardDrive size={12} aria-hidden="true" />RAM</> },
              { value: 'pods', label: <><Layers size={12} aria-hidden="true" />Pods</> },
            ]}
          />
        </div>
      </header>

      <div className="k8s-legend-row" aria-label="Chú giải biểu đồ dung lượng">
        <span className="k8s-legend-item">
          <i className="k8s-swatch" data-series="usage" aria-hidden="true" />
          Sử dụng thực tế
        </span>
        {scope === 'nodes' && metric !== 'pods' && (
          <span className="k8s-legend-item">
            <i className="k8s-swatch" data-series="request" aria-hidden="true" />
            Resource requests
          </span>
        )}
        <span className="k8s-legend-item">
          <i className="k8s-swatch" data-series="warn" aria-hidden="true" />
          Ngưỡng cao (≥ 80%)
        </span>
      </div>

      {loading ? (
        <div className="k8s-empty-box" role="status">Đang thu thập dữ liệu dung lượng cụm…</div>
      ) : rows.length === 0 ? (
        <div className="k8s-empty-box">
          Chưa có dữ liệu {scope === 'nodes' ? 'node' : 'namespace'} từ Kubernetes API hoặc Prometheus.
        </div>
      ) : (
        <div className="k8s-svg-scroll">
          <svg
            viewBox={`0 0 ${chartW} ${svgHeight}`}
            className="k8s-capacity-svg"
            role="img"
            aria-label={`Biểu đồ dung lượng ${metric.toUpperCase()} theo ${scope === 'nodes' ? 'node' : 'namespace'}`}
          >
            {/* Hairline vertical gridlines starting at zero */}
            {gridStops.map((ratio) => {
              const x = labelW + ratio * barAreaW;
              return (
                <g key={ratio}>
                  <line
                    x1={x}
                    y1={8}
                    x2={x}
                    y2={svgHeight - 20}
                    stroke="var(--k8s-rule)"
                    strokeWidth="1"
                  />
                  {scope === 'nodes' && (
                    <text
                      x={x}
                      y={svgHeight - 6}
                      textAnchor={ratio === 0 ? 'start' : ratio === 1 ? 'end' : 'middle'}
                      className="k8s-axis-label"
                    >
                      {Math.round(ratio * 100)}%
                    </text>
                  )}
                </g>
              );
            })}

            {rows.map((row, idx) => {
              const y = 14 + idx * rowHeight;
              const isHigh = (row.pct ?? 0) >= 85;
              const isWarn = (row.pct ?? 0) >= 70 && !isHigh;
              const fillVar = isHigh
                ? 'var(--k8s-danger)'
                : isWarn
                  ? 'var(--k8s-warn)'
                  : 'var(--k8s-accent-1)';
              const usedW = Math.max(row.usedRatio > 0 ? 3 : 0, row.usedRatio * barAreaW);
              const reqW = row.reqRatio * barAreaW;
              const isFocused = activeRow === row.id;

              return (
                <g
                  key={row.id}
                  className={`k8s-cap-row${isFocused ? ' is-focused' : ''}`}
                  tabIndex={0}
                  onMouseEnter={() => setActiveRow(row.id)}
                  onMouseLeave={() => setActiveRow(null)}
                  onFocus={() => setActiveRow(row.id)}
                  onBlur={() => setActiveRow(null)}
                >
                  <title>
                    {`${row.label}: ${row.usedText}${row.reqText ? ` · req ${row.reqText}` : ''} / ${row.capText}`}
                  </title>
                  <text x={0} y={y + 12} className="k8s-row-name">
                    {row.label.length > 20 ? `${row.label.slice(0, 19)}…` : row.label}
                  </text>
                  <text x={0} y={y + 26} className="k8s-row-meta">
                    {row.sublabel}
                    {row.pressure.length > 0 ? ` · ${row.pressure[0]}` : ''}
                  </text>

                  {/* Track */}
                  <rect
                    x={labelW}
                    y={y + 5}
                    width={barAreaW}
                    height={14}
                    rx={2}
                    fill="var(--token-surface-soft)"
                    stroke="var(--token-line)"
                    strokeWidth="1"
                  />

                  {/* Requests underlay bar */}
                  {reqW > 0 && (
                    <rect
                      x={labelW}
                      y={y + 5}
                      width={reqW}
                      height={14}
                      rx={2}
                      fill="var(--k8s-accent-3)"
                      opacity={0.55}
                    />
                  )}

                  {/* Actual usage bar (rounded only at data end via rx=2) */}
                  {usedW > 0 && (
                    <rect
                      x={labelW}
                      y={y + 6}
                      width={usedW}
                      height={12}
                      rx={2}
                      fill={fillVar}
                    />
                  )}

                  {/* Right tabular figures */}
                  <text x={chartW} y={y + 13} textAnchor="end" className="k8s-row-figure">
                    {row.usedText}
                    {row.pct != null ? ` (${row.pct}%)` : ''}
                  </text>
                  <text x={chartW} y={y + 26} textAnchor="end" className="k8s-row-meta">
                    {row.reqText ? `req ${row.reqText} / ` : ''}
                    {row.capText}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>
      )}

      {scope === 'nodes' && nodes.length > 0 && (
        <ul className="k8s-node-status-strip" aria-label="Tình trạng sẵn sàng của từng node">
          {nodes.map((node) => (
            <li key={node.name} data-ready={node.ready}>
              {node.ready ? (
                <CheckCircle2 size={12} aria-hidden="true" />
              ) : (
                <AlertTriangle size={12} aria-hidden="true" />
              )}
              <span className="mono">{node.name}</span>
              <small>{node.ready ? 'Ready' : 'NotReady'}</small>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
};
