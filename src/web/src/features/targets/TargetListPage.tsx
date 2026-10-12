import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  Activity,
  Boxes,
  CheckCircle2,
  ExternalLink,
  MessageSquareText,
  Network,
  RefreshCw,
  Server,
  ShipWheel,
  Waypoints,
} from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { fetchTargets } from './api';
import type { OperationalTargetSummary } from '../../api/types';
import './targets.css';

function stateTone(state: string): StatusBadgeTone {
  const normalized = state.toLowerCase();
  if (normalized === 'ready') return 'success';
  if (normalized === 'degraded') return 'warning';
  if (normalized === 'failed') return 'danger';
  return 'info';
}

function resolveEndpoint(applicationId: string): { label: string; url: string } | null {
  if (applicationId === 'hotel-reservation') {
    return { label: 'Port 32010', url: 'http://localhost:32010' };
  }
  if (applicationId === 'social-network') {
    return { label: 'Port 32011', url: 'http://localhost:32011' };
  }
  return null;
}

interface WorkloadItem {
  name: string;
  namespace: string;
  kind: string;
  replicas: string;
  port: string;
  nodePort?: number;
  description: string;
}

const KNOWN_WORKLOADS: Record<string, WorkloadItem[]> = {
  'hotel-reservation': [
    { name: 'frontend', namespace: 'test-hotel-reservation', kind: 'Deployment', replicas: '1/1', port: '5000/TCP', nodePort: 32010, description: 'UI & HTTP Gateway' },
    { name: 'geo', namespace: 'test-hotel-reservation', kind: 'Deployment', replicas: '1/1', port: '8083/TCP', description: 'Dịch vụ vị trí & tọa độ khách sạn' },
    { name: 'profile', namespace: 'test-hotel-reservation', kind: 'Deployment', replicas: '1/1', port: '8081/TCP', description: 'Thông tin hồ sơ khách sạn' },
    { name: 'rate', namespace: 'test-hotel-reservation', kind: 'Deployment', replicas: '1/1', port: '8084/TCP', description: 'Bảng giá phòng và gói cước' },
    { name: 'recommendation', namespace: 'test-hotel-reservation', kind: 'Deployment', replicas: '1/1', port: '8085/TCP', description: 'Gợi ý khách sạn' },
    { name: 'reservation', namespace: 'test-hotel-reservation', kind: 'Deployment', replicas: '1/1', port: '8087/TCP', description: 'Quản lý đặt phòng & phòng trống' },
    { name: 'search', namespace: 'test-hotel-reservation', kind: 'Deployment', replicas: '1/1', port: '8082/TCP', description: 'Điều phối tìm kiếm phòng' },
    { name: 'user', namespace: 'test-hotel-reservation', kind: 'Deployment', replicas: '1/1', port: '8086/TCP', description: 'Xác thực & người dùng' },
  ],
  'social-network': [
    { name: 'nginx-thrift', namespace: 'test-social-network', kind: 'Deployment', replicas: '1/1', port: '8080/TCP', nodePort: 32011, description: 'Frontend Web & API Proxy' },
    { name: 'user-service', namespace: 'test-social-network', kind: 'Deployment', replicas: '1/1', port: '9090/TCP', description: 'Quản lý tài khoản người dùng' },
    { name: 'compose-post-service', namespace: 'test-social-network', kind: 'Deployment', replicas: '1/1', port: '9090/TCP', description: 'Điều phối soạn bài viết' },
    { name: 'post-storage-service', namespace: 'test-social-network', kind: 'Deployment', replicas: '1/1', port: '9090/TCP', description: 'Lưu trữ bài viết' },
    { name: 'user-timeline-service', namespace: 'test-social-network', kind: 'Deployment', replicas: '1/1', port: '9090/TCP', description: 'Dòng thời gian cá nhân' },
    { name: 'home-timeline-service', namespace: 'test-social-network', kind: 'Deployment', replicas: '1/1', port: '9090/TCP', description: 'Bảng tin trang chủ' },
    { name: 'social-graph-service', namespace: 'test-social-network', kind: 'Deployment', replicas: '1/1', port: '9090/TCP', description: 'Đồ thị quan hệ người dùng' },
    { name: 'url-shorten-service', namespace: 'test-social-network', kind: 'Deployment', replicas: '1/1', port: '9090/TCP', description: 'Rút gọn liên kết' },
    { name: 'media-service', namespace: 'test-social-network', kind: 'Deployment', replicas: '1/1', port: '9090/TCP', description: 'Xử lý hình ảnh' },
    { name: 'text-service', namespace: 'test-social-network', kind: 'Deployment', replicas: '1/1', port: '9090/TCP', description: 'Phân tích nội dung văn bản' },
  ],
};

const OBSERVATION_SERVICES = [
  { name: 'prometheus-k8s', namespace: 'observe', port: '9090/TCP', nodePort: 32000, url: 'http://localhost:32000', role: 'Prometheus Server', description: 'Thu thập & lưu trữ chỉ số đo lường (PromQL)' },
  { name: 'alertmanager', namespace: 'observe', port: '9093/TCP', nodePort: 32001, url: 'http://localhost:32001', role: 'Alertmanager', description: 'Quản lý cảnh báo tức thời, gom nhóm & dispatch webhook' },
  { name: 'loki', namespace: 'observe', port: '3100/TCP', nodePort: 32002, url: 'http://localhost:32002', role: 'Grafana Loki', description: 'Hệ thống thu thập & truy vấn nhật ký log tập trung' },
  { name: 'alloy', namespace: 'observe', port: '12345/TCP', role: 'Grafana Alloy', description: 'Agent thu thập telemetry OTel, nhật ký và logs pod' },
  { name: 'istio-telemetry', namespace: 'observe', port: '15014/TCP', role: 'Istio Telemetry', description: 'Quan sát lưu lượng service mesh Envoy và request metrics' },
];

const NODEPORT_ROUTING_TABLE = [
  { nodePort: 32010, containerPort: 5000, namespace: 'test-hotel-reservation', service: 'frontend', app: 'hotel-reservation', protocol: 'HTTP', url: 'http://localhost:32010', desc: 'Hotel Reservation Gateway UI' },
  { nodePort: 32011, containerPort: 8080, namespace: 'test-social-network', service: 'nginx-thrift', app: 'social-network', protocol: 'HTTP', url: 'http://localhost:32011', desc: 'Social Network Gateway UI' },
  { nodePort: 32000, containerPort: 9090, namespace: 'observe', service: 'prometheus-k8s', app: 'Observation Plane', protocol: 'HTTP', url: 'http://localhost:32000', desc: 'Prometheus Metric Engine' },
  { nodePort: 32001, containerPort: 9093, namespace: 'observe', service: 'alertmanager', app: 'Observation Plane', protocol: 'HTTP', url: 'http://localhost:32001', desc: 'Alert Routing & Webhook Engine' },
  { nodePort: 32002, containerPort: 3100, namespace: 'observe', service: 'loki', app: 'Observation Plane', protocol: 'HTTP', url: 'http://localhost:32002', desc: 'Loki Ingestion Engine' },
];

type K8sTabKey = 'overview' | 'workloads' | 'observe' | 'network';

export const TargetListPage: React.FC = () => {
  const [activeTab, setActiveTab] = useState<K8sTabKey>('overview');
  const [selectedNamespaceFilter, setSelectedNamespaceFilter] = useState<string>('all');

  const { data: targets, isLoading, isError, error, refetch, isFetching } = useQuery<OperationalTargetSummary[], Error>({
    queryKey: ['targets'],
    queryFn: fetchTargets,
    refetchInterval: 10000,
  });

  if (isLoading) {
    return (
      <div className="targets-page">
        <PageHeader
          className="targets-page-header"
          eyebrow="AIOps-ITS · Fleet View"
          title="Mục tiêu vận hành"
          description="Theo dõi và quản lý các mục tiêu vận hành và workloads đang hoạt động."
        />
        <StatePanel state="loading" title="Đang tải danh sách mục tiêu..." />
      </div>
    );
  }

  if (isError) {
    return (
      <div className="targets-page">
        <PageHeader
          className="targets-page-header"
          eyebrow="AIOps-ITS · Fleet View"
          title="Mục tiêu vận hành"
          description="Theo dõi và quản lý các mục tiêu vận hành và workloads đang hoạt động."
        />
        <StatePanel
          state="error"
          title="Không thể tải danh sách mục tiêu"
          description={error?.message ?? 'Đã xảy ra lỗi khi kết nối tới dịch vụ.'}
        />
      </div>
    );
  }

  if (!targets || targets.length === 0) {
    return (
      <div className="targets-page">
        <PageHeader
          className="targets-page-header"
          eyebrow="AIOps-ITS · Fleet View"
          title="Mục tiêu vận hành"
          description="Theo dõi và quản lý các mục tiêu vận hành và workloads đang hoạt động."
        />
        <StatePanel
          state="empty"
          title="Không có mục tiêu vận hành nào"
          description="Chưa ghi nhận mục tiêu vận hành nào đang hoạt động trong hệ thống."
        />
      </div>
    );
  }

  // Calculate cluster totals
  const totalNamespaces = new Set([
    ...targets.map((t) => t.namespace),
    'observe',
  ]).size;

  const allWorkloads: WorkloadItem[] = [];
  targets.forEach((target) => {
    const list = KNOWN_WORKLOADS[target.application_id] || [
      {
        name: target.application_id,
        namespace: target.namespace,
        kind: 'Deployment',
        replicas: target.observed_state === 'ready' ? '1/1' : '0/1',
        port: 'HTTP/TCP',
        description: 'Dịch vụ microservice ứng dụng',
      },
    ];
    allWorkloads.push(...list);
  });

  const filteredWorkloads =
    selectedNamespaceFilter === 'all'
      ? allWorkloads
      : allWorkloads.filter((w) => w.namespace === selectedNamespaceFilter);

  return (
    <div className="targets-page">
      <PageHeader
        className="targets-page-header"
        eyebrow="Kubernetes Fleet · kind-kind"
        title="Mục tiêu vận hành"
        description="Cụm Kubernetes kind-kind vận hành các ứng dụng microservices theo mô hình Always-on Fleet trong các namespace cô lập."
        actions={
          <button
            type="button"
            className="target-endpoint-badge"
            onClick={() => void refetch()}
            disabled={isFetching}
            aria-label="Làm mới"
          >
            <RefreshCw size={14} className={isFetching ? 'spin' : ''} />
            Làm mới
          </button>
        }
      />

      {/* Kubernetes Cluster Header Banner */}
      <section className="k8s-cluster-banner" aria-label="Kubernetes Cluster Overview">
        <div className="k8s-cluster-top">
          <div className="k8s-cluster-identity">
            <div className="k8s-helm-icon-box">
              <ShipWheel size={24} className="k8s-helm-icon" />
            </div>
            <div>
              <div className="k8s-cluster-name-row">
                <h2 className="k8s-cluster-title">kind-kind</h2>
                <span className="k8s-tag-badge">Kind Fleet</span>
                <span className="k8s-tag-badge">v1.30</span>
                <span className="k8s-tag-badge">Always-on Fleet</span>
              </div>
              <p className="k8s-cluster-sub">
                Node: <strong className="k8s-code">kind-control-plane</strong> · Điều phối: Reconcile 30s · Điều phối Lease: <span className="k8s-code">aiops-its-experiment-lock</span>
              </p>
            </div>
          </div>
          <div className="k8s-cluster-status-pill">
            <span className="k8s-status-dot" />
            <span>Node checks passing (Healthy)</span>
          </div>
        </div>

        {/* 4 Stat Cards */}
        <div className="k8s-stats-grid">
          <article className="k8s-stat-card">
            <div className="k8s-stat-header">
              <span className="k8s-stat-label">Nodes</span>
              <Server size={15} className="k8s-stat-icon" />
            </div>
            <div className="k8s-stat-number">
              1 <span className="k8s-stat-total">/ 1 Ready</span>
            </div>
            <div className="k8s-progress-track">
              <div className="k8s-progress-bar" style={{ width: '100%' }} />
            </div>
            <p className="k8s-stat-meta">kind-control-plane (Ready)</p>
          </article>

          <article className="k8s-stat-card">
            <div className="k8s-stat-header">
              <span className="k8s-stat-label">Namespaces</span>
              <Network size={15} className="k8s-stat-icon" />
            </div>
            <div className="k8s-stat-number">{totalNamespaces}</div>
            <div className="k8s-progress-track">
              <div className="k8s-progress-bar" style={{ width: '100%' }} />
            </div>
            <p className="k8s-stat-meta">test-hotel-reservation, test-social-network, observe</p>
          </article>

          <article className="k8s-stat-card">
            <div className="k8s-stat-header">
              <span className="k8s-stat-label">Workloads</span>
              <Boxes size={15} className="k8s-stat-icon" />
            </div>
            <div className="k8s-stat-number">{allWorkloads.length}</div>
            <div className="k8s-progress-track">
              <div className="k8s-progress-bar" style={{ width: '100%' }} />
            </div>
            <p className="k8s-stat-meta">Deployments microservices đang hoạt động</p>
          </article>

          <article className="k8s-stat-card">
            <div className="k8s-stat-header">
              <span className="k8s-stat-label">NodePort Gateways</span>
              <Waypoints size={15} className="k8s-stat-icon" />
            </div>
            <div className="k8s-stat-number">5</div>
            <div className="k8s-progress-track">
              <div className="k8s-progress-bar" style={{ width: '100%' }} />
            </div>
            <p className="k8s-stat-meta">32010 (Hotel) · 32011 (Social) · 32000-02 (Obs)</p>
          </article>
        </div>
      </section>

      {/* Explorer Tabs */}
      <nav className="k8s-tabs-nav" aria-label="Kubernetes Explorer Tabs">
        <button
          type="button"
          className={`k8s-tab-btn ${activeTab === 'overview' ? 'is-active' : ''}`}
          onClick={() => setActiveTab('overview')}
        >
          <ShipWheel size={14} />
          Tổng quan cụm & Mục tiêu
        </button>
        <button
          type="button"
          className={`k8s-tab-btn ${activeTab === 'workloads' ? 'is-active' : ''}`}
          onClick={() => setActiveTab('workloads')}
        >
          <Boxes size={14} />
          Microservices & Workloads ({allWorkloads.length})
        </button>
        <button
          type="button"
          className={`k8s-tab-btn ${activeTab === 'observe' ? 'is-active' : ''}`}
          onClick={() => setActiveTab('observe')}
        >
          <Activity size={14} />
          Cụm quan sát (observe)
        </button>
        <button
          type="button"
          className={`k8s-tab-btn ${activeTab === 'network' ? 'is-active' : ''}`}
          onClick={() => setActiveTab('network')}
        >
          <Waypoints size={14} />
          Định tuyến NodePort Gateway
        </button>
      </nav>

      {/* Tab 1: Overview & Targets Grid */}
      {activeTab === 'overview' && (
        <div className="targets-grid" data-testid="targets-grid">
          {targets.map((target) => {
            const endpoint = resolveEndpoint(target.application_id);
            const workloads = KNOWN_WORKLOADS[target.application_id] || [];

            return (
              <article key={target.target_id} className="target-card" data-testid={`target-card-${target.target_id}`}>
                <div className="target-card-header">
                  <div>
                    <div className="target-k8s-header-row">
                      <h3 className="target-card-title">{target.target_id}</h3>
                      <span className="target-k8s-ns-pill">
                        <Network size={11} />
                        ns/{target.namespace}
                      </span>
                    </div>
                    <p className="target-card-sub">{target.application_id}</p>
                  </div>
                  <StatusBadge tone={stateTone(target.observed_state)}>
                    {target.observed_state}
                  </StatusBadge>
                </div>

                <div className="target-card-meta">
                  <div className="target-meta-item">
                    <span className="target-meta-label">Namespace</span>
                    <span className="target-meta-value">{target.namespace}</span>
                  </div>
                  <div className="target-meta-item">
                    <span className="target-meta-label">Cụm K8s</span>
                    <span className="target-meta-value">kind-kind</span>
                  </div>
                  <div className="target-meta-item">
                    <span className="target-meta-label">Workloads</span>
                    <span className="target-meta-value">{workloads.length || 1} Microservices</span>
                  </div>
                  <div className="target-meta-item">
                    <span className="target-meta-label">Quan sát lúc</span>
                    <span className="target-meta-value">
                      {target.observed_at ? new Date(target.observed_at).toLocaleTimeString('vi-VN') : '—'}
                    </span>
                  </div>
                </div>

                {/* Workload Chips Preview */}
                {workloads.length > 0 && (
                  <div className="target-workloads-preview">
                    <span className="target-meta-label">Danh sách Microservices:</span>
                    <div className="target-chips-container">
                      {workloads.map((w) => (
                        <span key={w.name} className="target-workload-chip" title={`${w.name} (${w.kind}) - ${w.description}`}>
                          <Boxes size={10} />
                          {w.name}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {endpoint && (
                  <div className="target-meta-item">
                    <span className="target-meta-label">Gateway NodePort</span>
                    <div className="target-endpoints-list">
                      <a
                        href={endpoint.url}
                        target="_blank"
                        rel="noreferrer"
                        className="target-endpoint-badge"
                        title={`Mở giao diện ${endpoint.label}`}
                      >
                        <Server size={12} />
                        {endpoint.label}
                        <ExternalLink size={11} />
                      </a>
                    </div>
                  </div>
                )}

                <div className="target-card-actions">
                  <Link
                    to={`/assistant?target=${encodeURIComponent(target.target_id)}`}
                    className="target-action-link"
                  >
                    <MessageSquareText size={14} />
                    Điều tra với Trợ lý AI
                  </Link>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {/* Tab 2: Workloads & Pods Detailed View */}
      {activeTab === 'workloads' && (
        <div className="k8s-workloads-view">
          <div className="k8s-filter-row">
            <label className="k8s-filter-label">
              <span>Lọc theo Namespace:</span>
              <select
                className="k8s-select"
                value={selectedNamespaceFilter}
                onChange={(e) => setSelectedNamespaceFilter(e.target.value)}
              >
                <option value="all">Tất cả Namespace ({allWorkloads.length})</option>
                {Array.from(new Set(allWorkloads.map((w) => w.namespace))).map((ns) => (
                  <option key={ns} value={ns}>
                    {ns}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="targets-table-wrapper">
            <table className="targets-table">
              <thead>
                <tr>
                  <th>Tên Microservice</th>
                  <th>Namespace</th>
                  <th>Kind</th>
                  <th>Replicas</th>
                  <th>Cổng dịch vụ</th>
                  <th>Mô tả chức năng</th>
                </tr>
              </thead>
              <tbody>
                {filteredWorkloads.map((workload) => (
                  <tr key={`${workload.namespace}-${workload.name}`}>
                    <td>
                      <div className="k8s-table-name-cell">
                        <Boxes size={14} className="k8s-text-blue" />
                        <strong>{workload.name}</strong>
                      </div>
                    </td>
                    <td>
                      <span className="k8s-ns-pill-sm">{workload.namespace}</span>
                    </td>
                    <td>{workload.kind}</td>
                    <td>
                      <span className="k8s-replica-badge">
                        <CheckCircle2 size={12} />
                        {workload.replicas} Ready
                      </span>
                    </td>
                    <td>
                      <span className="k8s-code">
                        {workload.port}
                        {workload.nodePort ? ` (NodePort ${workload.nodePort})` : ''}
                      </span>
                    </td>
                    <td className="k8s-text-muted">{workload.description}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Tab 3: Observation Plane */}
      {activeTab === 'observe' && (
        <div className="k8s-observe-plane">
          <div className="k8s-observe-intro">
            <p>
              Hạ tầng quan sát hoạt động trong namespace <strong className="k8s-code">observe</strong> trên cụm <strong className="k8s-code">kind-kind</strong>, chịu trách nhiệm thu thập metrics, lưu trữ log và định tuyến cảnh báo từ các ứng dụng microservices.
            </p>
          </div>

          <div className="k8s-observe-grid">
            {OBSERVATION_SERVICES.map((svc) => (
              <article key={svc.name} className="k8s-observe-card">
                <div className="k8s-observe-header">
                  <div>
                    <h4 className="k8s-observe-title">{svc.role}</h4>
                    <span className="k8s-observe-sub">{svc.name}</span>
                  </div>
                  <span className="k8s-ns-pill-sm">observe</span>
                </div>
                <p className="k8s-observe-desc">{svc.description}</p>
                <div className="k8s-observe-footer">
                  <span className="k8s-code">Cổng: {svc.port}</span>
                  {svc.url && (
                    <a
                      href={svc.url}
                      target="_blank"
                      rel="noreferrer"
                      className="target-endpoint-badge"
                    >
                      Port {svc.nodePort}
                      <ExternalLink size={11} />
                    </a>
                  )}
                </div>
              </article>
            ))}
          </div>
        </div>
      )}

      {/* Tab 4: Network & NodePort Routing Table */}
      {activeTab === 'network' && (
        <div className="k8s-network-routing-view">
          <div className="targets-table-wrapper">
            <table className="targets-table">
              <thead>
                <tr>
                  <th>NodePort (Host)</th>
                  <th>Container Port</th>
                  <th>Namespace</th>
                  <th>Service K8s</th>
                  <th>Ứng dụng / Thành phần</th>
                  <th>Mục đích</th>
                  <th>Truy cập</th>
                </tr>
              </thead>
              <tbody>
                {NODEPORT_ROUTING_TABLE.map((row) => (
                  <tr key={row.nodePort}>
                    <td>
                      <span className="k8s-port-highlight">:{row.nodePort}</span>
                    </td>
                    <td>
                      <span className="k8s-code">:{row.containerPort}</span>
                    </td>
                    <td>
                      <span className="k8s-ns-pill-sm">{row.namespace}</span>
                    </td>
                    <td>
                      <strong className="k8s-code">{row.service}</strong>
                    </td>
                    <td>{row.app}</td>
                    <td className="k8s-text-muted">{row.desc}</td>
                    <td>
                      <a
                        href={row.url}
                        target="_blank"
                        rel="noreferrer"
                        className="target-endpoint-badge"
                      >
                        Mở liên kết
                        <ExternalLink size={11} />
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};
