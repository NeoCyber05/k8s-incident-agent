import React, { useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import {
  AlertOctagon,
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Cpu,
  HelpCircle,
  Layers,
  MessageSquareText,
  Network,
  RotateCw,
  Terminal,
} from 'lucide-react';
import { KpiTile } from '../../components/KpiTile';
import { PageHeader } from '../../components/PageHeader';
import { PeekPanel } from '../../components/PeekPanel';
import { SearchInput } from '../../components/SearchInput';
import { SegmentedControl } from '../../components/SegmentedControl';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { fetchK8sPodLogs, fetchK8sWorkloads, k8sKeys } from './api';
import { EventsOverlayTimeline } from './EventsOverlayTimeline';
import { TraceWaterfall } from './TraceWaterfall';
import type { K8sPodItem, K8sWorkloadItem } from './types';
import './k8s.css';

type WorkloadsView = 'workloads' | 'pods' | 'timeline';

function workloadTone(status: string): StatusBadgeTone {
  if (status === 'healthy') return 'success';
  if (status === 'degraded') return 'warning';
  if (status === 'failed') return 'danger';
  return 'info';
}

function workloadLabel(status: string): string {
  if (status === 'healthy') return 'Khỏe mạnh';
  if (status === 'degraded') return 'Suy giảm';
  if (status === 'failed') return 'Lỗi / 0 ready';
  return 'Chưa rõ';
}

function podTone(pod: K8sPodItem): StatusBadgeTone {
  if (pod.reason && ['CrashLoopBackOff', 'OOMKilled', 'ImagePullBackOff', 'ErrImagePull'].includes(pod.reason)) {
    return 'danger';
  }
  if (pod.phase === 'Failed') return 'danger';
  if (pod.phase === 'Pending' || !pod.ready) return 'warning';
  if (pod.phase === 'Running' && pod.ready) return 'success';
  return 'info';
}

function formatCores(val: number | null): string {
  if (val == null || !Number.isFinite(val)) return '—';
  return val < 1 ? `${Math.round(val * 1000)}m` : `${val.toFixed(2)}c`;
}

function formatMem(mi: number | null): string {
  if (mi == null || !Number.isFinite(mi)) return '—';
  return mi >= 1024 ? `${(mi / 1024).toFixed(2)} GiB` : `${Math.round(mi)} MiB`;
}

export const WorkloadsPage: React.FC = () => {
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const initialView = params.get('view');
  const [view, setView] = useState<WorkloadsView>(
    initialView === 'pods' || initialView === 'timeline' ? initialView : 'workloads',
  );
  const [namespace, setNamespace] = useState<string>(params.get('namespace') ?? '');
  const [kind, setKind] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [search, setSearch] = useState<string>(params.get('search') ?? '');
  const [selectedWorkload, setSelectedWorkload] = useState<K8sWorkloadItem | null>(null);
  const [selectedPod, setSelectedPod] = useState<K8sPodItem | null>(null);
  const [previousLogs, setPreviousLogs] = useState<boolean>(false);

  const query = useQuery({
    queryKey: k8sKeys.workloads({
      namespace: namespace || undefined,
      kind: kind === 'all' ? undefined : kind,
      status: statusFilter === 'all' ? undefined : statusFilter,
      search: search || undefined,
    }),
    queryFn: ({ signal }) =>
      fetchK8sWorkloads({
        namespace: namespace || undefined,
        kind: kind === 'all' ? undefined : kind,
        status: statusFilter === 'all' ? undefined : statusFilter,
        search: search || undefined,
        signal,
      }),
    refetchInterval: 15000,
  });

  const data = query.data;
  const workloads = data?.workloads ?? [];
  const pods = data?.pods ?? [];

  const inspectedPod = useMemo(() => {
    if (selectedPod) return selectedPod;
    if (selectedWorkload) {
      return (
        pods.find(
          (p) =>
            p.namespace === selectedWorkload.namespace &&
            p.name.startsWith(selectedWorkload.name),
        ) ?? null
      );
    }
    return null;
  }, [selectedPod, selectedWorkload, pods]);

  const podLogsQuery = useQuery({
    queryKey: inspectedPod
      ? k8sKeys.podLogs(inspectedPod.namespace, inspectedPod.name, undefined, previousLogs)
      : ['k8s', 'pod-logs', 'idle'],
    enabled: Boolean(inspectedPod),
    queryFn: ({ signal }) =>
      fetchK8sPodLogs({
        namespace: inspectedPod!.namespace,
        podName: inspectedPod!.name,
        tailLines: 80,
        previous: previousLogs,
        signal,
      }),
  });

  const healthyWorkloads = workloads.filter((w) => w.status === 'healthy').length;
  const runningPods = pods.filter((p) => p.phase === 'Running' && p.ready).length;
  const unhealthyPods = pods.filter((p) => !p.ready || p.phase === 'Failed').length;
  const totalRestarts = pods.reduce((sum, p) => sum + (p.restarts || 0), 0);

  const handleNamespaceChange = (nextNs: string) => {
    setNamespace(nextNs);
    const next = new URLSearchParams(params);
    if (nextNs) next.set('namespace', nextNs);
    else next.delete('namespace');
    setParams(next, { replace: true });
  };

  const closePeek = () => {
    setSelectedWorkload(null);
    setSelectedPod(null);
    setPreviousLogs(false);
  };

  const refreshAll = () => {
    void query.refetch();
    void queryClient.invalidateQueries({ queryKey: k8sKeys.all });
  };

  const peekOpen = Boolean(selectedWorkload || selectedPod);
  const peekTitle = selectedPod
    ? selectedPod.name
    : selectedWorkload
      ? `${selectedWorkload.kind}/${selectedWorkload.name}`
      : '';
  const peekKey = selectedPod
    ? `pod:${selectedPod.namespace}/${selectedPod.name}`
    : selectedWorkload
      ? `wl:${selectedWorkload.namespace}/${selectedWorkload.kind}/${selectedWorkload.name}`
      : '';

  return (
    <div className="k8s-workloads-page">
      <PageHeader
        eyebrow={`Kubernetes · ${data?.cluster ?? 'Cụm vận hành'}`}
        title="Workloads K8s"
        description="Theo dõi Deployments, StatefulSets, DaemonSets, trạng thái Pod, log trực tiếp và dòng thời gian sự kiện."
        actions={
          <div className="k8s-overview-actions">
            <SegmentedControl<WorkloadsView>
              label="Chế độ xem Workloads"
              value={view}
              onChange={setView}
              options={[
                { value: 'workloads', label: 'Workloads', count: workloads.length },
                { value: 'pods', label: 'Pods', count: pods.length },
                { value: 'timeline', label: 'Events & Traces' },
              ]}
            />
            <Link className="button" to="/cloud-topology">
              <Network size={14} aria-hidden="true" />
              Topology
            </Link>
            <button
              type="button"
              className="button button-icon"
              aria-label="Làm mới danh sách workloads"
              onClick={refreshAll}
              disabled={query.isFetching}
            >
              <RotateCw size={14} className={query.isFetching ? 'is-spinning' : ''} />
            </button>
          </div>
        }
      />

      <div className="k8s-kpi-grid">
        <KpiTile
          label="Workloads sẵn sàng"
          icon={Layers}
          tone={workloads.length > 0 && healthyWorkloads < workloads.length ? 'warn' : 'ok'}
          loading={query.isPending}
          value={data ? `${healthyWorkloads}/${workloads.length}` : undefined}
          foot={namespace ? `Namespace ${namespace}` : `${data?.namespaces.length ?? 0} namespaces`}
        />
        <KpiTile
          label="Pods Ready"
          icon={CheckCircle2}
          tone={unhealthyPods > 0 ? 'critical' : 'ok'}
          loading={query.isPending}
          value={data ? `${runningPods}/${pods.length}` : undefined}
          foot={unhealthyPods > 0 ? `${unhealthyPods} Pod chưa sẵn sàng` : 'Tất cả Pod ổn định'}
        />
        <KpiTile
          label="Tổng Restarts"
          icon={AlertTriangle}
          tone={totalRestarts > 0 ? 'warn' : undefined}
          loading={query.isPending}
          value={data ? totalRestarts : undefined}
          foot="Tích lũy trên các container hiện tại"
        />
        <KpiTile
          label="Nguồn dữ liệu K8s"
          icon={Cpu}
          tone={data?.sources.kubernetes_api === 'available' ? 'ok' : 'info'}
          loading={query.isPending}
          value={
            data
              ? data.sources.kubernetes_api === 'available'
                ? 'K8s API'
                : data.sources.prometheus === 'available'
                  ? 'Prometheus'
                  : 'Targets'
              : undefined
          }
          foot={
            data?.sources.kubernetes_api === 'available'
              ? 'Kết nối trực tiếp Action Runner'
              : 'Đọc từ Prometheus / Target Catalog'
          }
        />
      </div>

      <div className="k8s-workloads-toolbar" role="region" aria-label="Bộ lọc Workloads">
        <select
          className="select dashboard-header-select"
          aria-label="Lọc namespace"
          value={namespace}
          onChange={(e) => handleNamespaceChange(e.target.value)}
        >
          <option value="">Tất cả namespaces</option>
          {(data?.namespaces ?? []).map((ns) => (
            <option key={ns} value={ns}>
              {ns}
            </option>
          ))}
        </select>

        {view === 'workloads' && (
          <SegmentedControl<string>
            label="Loại Workload"
            value={kind}
            onChange={setKind}
            options={[
              { value: 'all', label: 'Tất cả' },
              { value: 'Deployment', label: 'Deployment' },
              { value: 'StatefulSet', label: 'StatefulSet' },
              { value: 'DaemonSet', label: 'DaemonSet' },
            ]}
          />
        )}

        {view !== 'timeline' && (
          <SegmentedControl<string>
            label="Trạng thái sức khỏe"
            value={statusFilter}
            onChange={setStatusFilter}
            options={[
              { value: 'all', label: 'Tất cả' },
              { value: 'healthy', label: 'Khỏe mạnh' },
              { value: 'degraded', label: 'Suy giảm', tone: 'warn' },
              { value: 'failed', label: 'Lỗi', tone: 'critical' },
            ]}
          />
        )}

        <SearchInput
          value={search}
          onChange={setSearch}
          placeholder="Tìm workload, pod hoặc lý do lỗi…"
          ariaLabel="Tìm workload hoặc pod"
        />
      </div>

      {query.isPending ? (
        <StatePanel state="loading" title="Đang thu thập trạng thái Workloads K8s…" />
      ) : query.isError ? (
        <StatePanel
          state="error"
          title="Không tải được Workloads K8s"
          description={query.error.message}
          action={
            <button type="button" className="button" onClick={() => void query.refetch()}>
              Thử lại
            </button>
          }
        />
      ) : view === 'workloads' ? (
        workloads.length === 0 ? (
          <StatePanel
            state="empty"
            title="Chưa có workload nào khớp bộ lọc"
            description="Kiểm tra kết nối cụm Kubernetes/Action Runner hoặc thử xóa bộ lọc hiện tại."
          />
        ) : (
          <div className="k8s-table-wrapper" tabIndex={0} role="region" aria-label="Bảng Kubernetes Workloads">
            <table className="k8s-table">
              <caption className="visually-hidden">Danh sách Deployments, StatefulSets và DaemonSets trong cụm</caption>
              <thead>
                <tr>
                  <th scope="col">Workload</th>
                  <th scope="col">Loại</th>
                  <th scope="col">Trạng thái</th>
                  <th scope="col">Replicas</th>
                  <th scope="col">CPU / RAM</th>
                  <th scope="col">Restarts</th>
                  <th scope="col">Image</th>
                </tr>
              </thead>
              <tbody>
                {workloads.map((wl) => {
                  const desired = wl.replicas ?? 0;
                  const ready = wl.ready_replicas ?? 0;
                  const ratio = desired > 0 ? Math.min(100, Math.round((ready / desired) * 100)) : 0;
                  const isSelected =
                    selectedWorkload?.name === wl.name &&
                    selectedWorkload?.namespace === wl.namespace &&
                    selectedWorkload?.kind === wl.kind;
                  return (
                    <tr
                      key={`${wl.namespace}/${wl.kind}/${wl.name}`}
                      className={isSelected ? 'is-selected' : undefined}
                      onClick={() => {
                        setSelectedPod(null);
                        setSelectedWorkload(wl);
                      }}
                    >
                      <td>
                        <strong className="mono">{wl.name}</strong>
                        <small className="k8s-cell-sub">{wl.namespace}</small>
                      </td>
                      <td>
                        <span className="tag">{wl.kind}</span>
                      </td>
                      <td>
                        <StatusBadge tone={workloadTone(wl.status)}>{workloadLabel(wl.status)}</StatusBadge>
                      </td>
                      <td>
                        <div className="k8s-replica-bar">
                          <span className="mono">
                            {wl.ready_replicas ?? '—'}/{wl.replicas ?? '—'}
                          </span>
                          <span className="k8s-replica-track" aria-hidden="true">
                            <span
                              className="k8s-replica-fill"
                              data-status={wl.status}
                              style={{ width: `${ratio}%` }}
                            />
                          </span>
                        </div>
                      </td>
                      <td className="mono">
                        {formatCores(wl.cpu_usage_cores)} · {formatMem(wl.memory_usage_mi)}
                      </td>
                      <td className="mono">
                        <span className="k8s-restart-count" data-high={wl.restarts >= 3}>
                          {wl.restarts}
                        </span>
                      </td>
                      <td className="mono k8s-muted">
                        {wl.images[0] ? wl.images[0].split('/').slice(-1)[0] : '—'}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )
      ) : view === 'pods' ? (
        pods.length === 0 ? (
          <StatePanel
            state="empty"
            title="Chưa có Pod nào khớp bộ lọc"
            description="Thử chuyển namespace hoặc xóa từ khóa tìm kiếm."
          />
        ) : (
          <div className="k8s-table-wrapper" tabIndex={0} role="region" aria-label="Bảng Kubernetes Pods">
            <table className="k8s-table">
              <caption className="visually-hidden">Danh sách Pods và trạng thái container</caption>
              <thead>
                <tr>
                  <th scope="col">Pod</th>
                  <th scope="col">Trạng thái</th>
                  <th scope="col">Containers</th>
                  <th scope="col">Restarts</th>
                  <th scope="col">Node</th>
                  <th scope="col">CPU / RAM</th>
                </tr>
              </thead>
              <tbody>
                {pods.map((pod) => {
                  const isSelected = selectedPod?.name === pod.name && selectedPod?.namespace === pod.namespace;
                  return (
                    <tr
                      key={`${pod.namespace}/${pod.name}`}
                      className={isSelected ? 'is-selected' : undefined}
                      onClick={() => {
                        setSelectedWorkload(null);
                        setSelectedPod(pod);
                      }}
                    >
                      <td>
                        <strong className="mono">{pod.name}</strong>
                        <small className="k8s-cell-sub">{pod.namespace}</small>
                      </td>
                      <td>
                        <StatusBadge tone={podTone(pod)}>
                          {pod.reason || pod.phase}
                        </StatusBadge>
                      </td>
                      <td className="mono">
                        {pod.ready_containers}/{pod.total_containers}
                      </td>
                      <td className="mono">
                        <span className="k8s-restart-count" data-high={pod.restarts >= 3}>
                          {pod.restarts}
                        </span>
                      </td>
                      <td className="mono k8s-muted">{pod.node_name ?? '—'}</td>
                      <td className="mono">
                        {formatCores(pod.cpu_usage_cores)} · {formatMem(pod.memory_usage_mi)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )
      ) : (
        <div className="k8s-deep-dive">
          <EventsOverlayTimeline namespace={namespace || undefined} windowMinutes={60} />
          <TraceWaterfall namespace={namespace || undefined} durationMinutes={30} />
        </div>
      )}

      <PeekPanel
        open={peekOpen}
        onClose={closePeek}
        title={peekTitle}
        eyebrow={selectedPod ? `Pod · ${selectedPod.namespace}` : selectedWorkload ? `${selectedWorkload.kind} · ${selectedWorkload.namespace}` : ''}
        ariaLabel="Chi tiết tài nguyên Kubernetes"
        focusKey={peekKey}
        scrollKey={peekKey}
      >
        {selectedWorkload && (
          <div className="k8s-peek-section">
            <h3>Thông tin Workload</h3>
            <dl className="meta-list">
              <div className="meta-row"><dt>Trạng thái</dt><dd><StatusBadge tone={workloadTone(selectedWorkload.status)}>{workloadLabel(selectedWorkload.status)}</StatusBadge></dd></div>
              <div className="meta-row"><dt>Replicas</dt><dd className="mono">{selectedWorkload.ready_replicas ?? '—'} / {selectedWorkload.replicas ?? '—'}</dd></div>
              <div className="meta-row"><dt>CPU / RAM</dt><dd className="mono">{formatCores(selectedWorkload.cpu_usage_cores)} · {formatMem(selectedWorkload.memory_usage_mi)}</dd></div>
              <div className="meta-row"><dt>Restarts</dt><dd className="mono">{selectedWorkload.restarts}</dd></div>
              {selectedWorkload.images.length > 0 && (
                <div className="meta-row"><dt>Images</dt><dd className="mono">{selectedWorkload.images.join(', ')}</dd></div>
              )}
            </dl>
            <div className="k8s-overview-actions">
              <Link className="button" to={`/cloud-topology?service=${encodeURIComponent(selectedWorkload.name)}`}>
                <Network size={14} aria-hidden="true" />
                Mở Topology
                <ArrowUpRight size={13} aria-hidden="true" />
              </Link>
              {selectedWorkload.target_id && (
                <Link className="button button-primary" to={`/assistant?target=${encodeURIComponent(selectedWorkload.target_id)}`}>
                  <MessageSquareText size={14} aria-hidden="true" />
                  Điều tra với Trợ lý AI
                </Link>
              )}
            </div>
          </div>
        )}

        {inspectedPod && (
          <>
            <div className="k8s-peek-section">
              <h3>Pod đang kiểm tra: <span className="mono">{inspectedPod.name}</span></h3>
              <dl className="meta-list">
                <div className="meta-row"><dt>Phase / Lý do</dt><dd><StatusBadge tone={podTone(inspectedPod)}>{inspectedPod.reason || inspectedPod.phase}</StatusBadge></dd></div>
                <div className="meta-row"><dt>Node / IP</dt><dd className="mono">{inspectedPod.node_name ?? '—'} · {inspectedPod.pod_ip ?? '—'}</dd></div>
                <div className="meta-row"><dt>Requests</dt><dd className="mono">{inspectedPod.cpu_request_m != null ? `${inspectedPod.cpu_request_m}m` : '—'} CPU · {formatMem(inspectedPod.memory_request_mi)}</dd></div>
                <div className="meta-row"><dt>Limits</dt><dd className="mono">{inspectedPod.cpu_limit_m != null ? `${inspectedPod.cpu_limit_m}m` : '—'} CPU · {formatMem(inspectedPod.memory_limit_mi)}</dd></div>
              </dl>

              {inspectedPod.containers.length > 0 && (
                <ul className="k8s-container-list" role="list">
                  {inspectedPod.containers.map((c, idx) => (
                    <li key={c.name ?? idx}>
                      <div className="k8s-subhead">
                        <strong className="mono">{c.name ?? 'container'}</strong>
                        <span className="mono">
                          {c.ready ? <CheckCircle2 size={12} aria-hidden="true" /> : c.state === 'waiting' ? <AlertOctagon size={12} aria-hidden="true" /> : <HelpCircle size={12} aria-hidden="true" />}{' '}
                          {c.reason || c.state} · {c.restarts} restarts
                        </span>
                      </div>
                      <small className="mono k8s-muted">{c.image ?? '—'}</small>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="k8s-peek-section">
              <div className="k8s-subhead">
                <h3><Terminal size={13} aria-hidden="true" /> Tail Logs ({podLogsQuery.data?.source ?? 'đang tải'})</h3>
                <div className="k8s-card-controls">
                  <label className="k8s-checkbox-pill">
                    <input
                      type="checkbox"
                      checked={previousLogs}
                      onChange={(e) => setPreviousLogs(e.target.checked)}
                    />
                    <span>Previous</span>
                  </label>
                  <button
                    type="button"
                    className="button button-icon"
                    aria-label="Làm mới log pod"
                    onClick={() => void podLogsQuery.refetch()}
                    disabled={podLogsQuery.isFetching}
                  >
                    <RotateCw size={13} className={podLogsQuery.isFetching ? 'is-spinning' : ''} />
                  </button>
                </div>
              </div>
              {podLogsQuery.isPending ? (
                <p className="k8s-quiet-note" role="status">Đang tải log container…</p>
              ) : podLogsQuery.isError ? (
                <p className="k8s-quiet-note" role="alert">Không tải được log: {podLogsQuery.error.message}</p>
              ) : podLogsQuery.data && podLogsQuery.data.lines.length > 0 ? (
                <pre className="k8s-logs-box">{podLogsQuery.data.lines.join('\n')}</pre>
              ) : (
                <p className="k8s-quiet-note">Chưa có dòng log nào khả dụng từ Kubernetes API hoặc Loki.</p>
              )}
            </div>
          </>
        )}
      </PeekPanel>
    </div>
  );
};
