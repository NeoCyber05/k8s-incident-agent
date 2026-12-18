import React, { useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  Cpu,
  GitBranch,
  Layers,
  Network,
  Server,
  type LucideIcon,
} from 'lucide-react';
import { KpiTile } from '../../components/KpiTile';
import { StatePanel } from '../../components/StatePanel';
import { fetchK8sClusterOverview, k8sKeys } from './api';
import { ClusterCapacityChart } from './ClusterCapacityChart';
import { PodHealthChart } from './PodHealthChart';
import { EventsOverlayTimeline } from './EventsOverlayTimeline';
import { TraceWaterfall } from './TraceWaterfall';
import './k8s.css';

interface K8sClusterOverviewProps {
  timeRangeMinutes?: number;
  refreshInterval?: number;
}

type DeepDiveTab = 'events' | 'traces';

const DEEP_TABS: { id: DeepDiveTab; label: string; icon: LucideIcon }[] = [
  { id: 'events', label: 'Events Overlay Timeline', icon: Activity },
  { id: 'traces', label: 'Trace Waterfall', icon: GitBranch },
];

export const K8sClusterOverview: React.FC<K8sClusterOverviewProps> = ({
  timeRangeMinutes = 15,
  refreshInterval = 15000,
}) => {
  const [namespace, setNamespace] = useState<string>('');
  const [deepTab, setDeepTab] = useState<DeepDiveTab>('events');
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const query = useQuery({
    queryKey: k8sKeys.overview(namespace || undefined, timeRangeMinutes),
    queryFn: ({ signal }) =>
      fetchK8sClusterOverview({
        namespace: namespace || undefined,
        windowMinutes: timeRangeMinutes,
        signal,
      }),
    refetchInterval: refreshInterval || false,
  });

  const data = query.data;
  const summary = data?.summary;
  const loading = query.isPending;

  const unhealthyPods = summary
    ? summary.pods_crashloop + summary.pods_failed + summary.pods_degraded
    : 0;

  return (
    <section className="k8s-cluster-overview" aria-label="Tổng quan cụm Kubernetes">
      <header className="k8s-overview-head">
        <div>
          <div className="k8s-overview-title-row">
            <h2>Tổng quan cụm Kubernetes</h2>
            {data?.cluster && <span className="k8s-cluster-pill mono">{data.cluster}</span>}
          </div>
          <p className="k8s-card-sub">
            Năng lực nút cụm, sức khỏe Pod, dòng thời gian sự kiện kết hợp chỉ số và phân rã Trace phân tán.
          </p>
        </div>

        <div className="k8s-overview-actions">
          <select
            className="select dashboard-header-select"
            aria-label="Lọc theo namespace Kubernetes"
            value={namespace}
            onChange={(e) => setNamespace(e.target.value)}
          >
            <option value="">Tất cả namespaces</option>
            {(data?.namespaces ?? []).map((ns) => (
              <option key={ns} value={ns}>
                {ns}
              </option>
            ))}
          </select>

          <Link className="button" to="/workloads">
            <Layers size={14} aria-hidden="true" />
            Workloads
            <ArrowUpRight size={13} aria-hidden="true" />
          </Link>
          <Link className="button" to="/cloud-topology">
            <Network size={14} aria-hidden="true" />
            Topology
            <ArrowUpRight size={13} aria-hidden="true" />
          </Link>
        </div>
      </header>

      {data && (
        <div className="k8s-source-strip" aria-label="Tình trạng nguồn dữ liệu Kubernetes">
          {(
            [
              ['Kubernetes API', data.sources.kubernetes_api],
              ['Prometheus', data.sources.prometheus],
              ['Fleet Targets', data.sources.targets],
            ] as const
          ).map(([label, state]) => (
            <span key={label} className="k8s-source-pill" data-state={state}>
              <i aria-hidden="true" />
              {label}: {state === 'available' ? 'Sẵn sàng' : 'Chưa kết nối'}
            </span>
          ))}
        </div>
      )}

      {query.isError && !data ? (
        <StatePanel
          state="error"
          title="Không tải được tổng quan cụm Kubernetes"
          description={query.error.message}
          action={
            <button type="button" className="button" onClick={() => void query.refetch()}>
              Tải lại cụm K8s
            </button>
          }
        />
      ) : (
        <>
          <div className="k8s-kpi-grid">
            <KpiTile
              label="Nodes sẵn sàng"
              icon={Server}
              tone={summary && summary.nodes_total > 0 && summary.nodes_ready < summary.nodes_total ? 'warn' : 'ok'}
              loading={loading}
              value={summary ? `${summary.nodes_ready}/${summary.nodes_total}` : undefined}
              foot={summary ? `${summary.workloads_ready}/${summary.workloads_total} workloads khỏe` : undefined}
            />
            <KpiTile
              label="Pods hoạt động"
              icon={Layers}
              tone={unhealthyPods > 0 ? 'critical' : 'ok'}
              loading={loading}
              value={summary ? `${summary.pods_running}/${summary.pods_total}` : undefined}
              foot={
                summary
                  ? unhealthyPods > 0
                    ? `${unhealthyPods} bất ổn · ${summary.total_restarts} restarts`
                    : `${summary.total_restarts} restarts tích lũy`
                  : undefined
              }
            />
            <KpiTile
              label="Mức dùng CPU / RAM"
              icon={Cpu}
              tone={
                summary && ((summary.cpu_utilization_pct ?? 0) >= 85 || (summary.memory_utilization_pct ?? 0) >= 85)
                  ? 'warn'
                  : 'info'
              }
              loading={loading}
              value={
                summary
                  ? summary.cpu_utilization_pct != null
                    ? `${summary.cpu_utilization_pct}%`
                    : summary.cpu_usage_cores != null
                      ? `${summary.cpu_usage_cores.toFixed(2)}c`
                      : '—'
                  : undefined
              }
              foot={
                summary
                  ? summary.memory_utilization_pct != null
                    ? `RAM ${summary.memory_utilization_pct}% (${Math.round(summary.memory_usage_mi ?? 0)} MiB)`
                    : summary.memory_usage_mi != null
                      ? `RAM ${Math.round(summary.memory_usage_mi)} MiB`
                      : 'Chưa có mẫu cAdvisor'
                  : undefined
              }
            />
            <KpiTile
              label="Sự kiện Warning K8s"
              icon={AlertTriangle}
              tone={summary && summary.warning_events_count > 0 ? 'warn' : undefined}
              loading={loading}
              value={summary?.warning_events_count}
              foot={namespace ? `Namespace ${namespace}` : 'Toàn cụm'}
            />
          </div>

          <div className="k8s-viz-grid">
            <ClusterCapacityChart
              nodes={data?.nodes ?? []}
              namespaces={data?.namespaces_breakdown ?? []}
              loading={loading}
            />
            <PodHealthChart health={data?.pod_health} loading={loading} />
          </div>

          <div className="k8s-deep-dive">
            <div className="k8s-deep-tabs" role="tablist" aria-label="Phân tích chuyên sâu Kubernetes">
              {DEEP_TABS.map((item, idx) => {
                const Icon = item.icon;
                const selected = deepTab === item.id;
                return (
                  <button
                    key={item.id}
                    ref={(el) => {
                      tabRefs.current[idx] = el;
                    }}
                    id={`k8s-deep-tab-${item.id}`}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    aria-controls={`k8s-deep-panel-${item.id}`}
                    tabIndex={selected ? 0 : -1}
                    className={`k8s-deep-tab${selected ? ' is-active' : ''}`}
                    onClick={() => setDeepTab(item.id)}
                    onKeyDown={(e) => {
                      if (['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(e.key)) {
                        e.preventDefault();
                        const next =
                          e.key === 'Home'
                            ? 0
                            : e.key === 'End'
                              ? DEEP_TABS.length - 1
                              : (idx + (e.key === 'ArrowRight' ? 1 : DEEP_TABS.length - 1)) % DEEP_TABS.length;
                        setDeepTab(DEEP_TABS[next].id);
                        tabRefs.current[next]?.focus();
                      }
                    }}
                  >
                    <Icon size={14} />
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </div>

            <div
              id={`k8s-deep-panel-${deepTab}`}
              role="tabpanel"
              aria-labelledby={`k8s-deep-tab-${deepTab}`}
              className="k8s-deep-panel"
            >
              {deepTab === 'events' ? (
                <EventsOverlayTimeline
                  namespace={namespace || undefined}
                  windowMinutes={Math.max(timeRangeMinutes, 30)}
                  refreshInterval={refreshInterval}
                />
              ) : (
                <TraceWaterfall
                  namespace={namespace || undefined}
                  durationMinutes={timeRangeMinutes}
                  refreshInterval={refreshInterval}
                />
              )}
            </div>
          </div>
        </>
      )}
    </section>
  );
};
