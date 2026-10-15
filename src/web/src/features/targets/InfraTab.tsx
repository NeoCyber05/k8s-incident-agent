import { useQueries, useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ExternalLink, MessageSquareText } from 'lucide-react';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { fetchTarget, fetchTargets } from './api';

export function stateTone(state: string): StatusBadgeTone {
  const normalized = state.toLowerCase();
  if (normalized === 'ready') return 'success';
  if (normalized === 'degraded') return 'warning';
  if (normalized === 'failed') return 'danger';
  return 'info';
}

function safeHttpUrl(value: string | null | undefined): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null;
  } catch {
    return null;
  }
}

function observedTime(value: string | null | undefined): string {
  if (!value) return 'Chưa có thời điểm quan sát';
  const date = new Date(value);
  return Number.isFinite(date.getTime())
    ? `Cập nhật ${date.toLocaleString('vi-VN')}`
    : 'Chưa có thời điểm quan sát';
}

function RetryButton({ retry, pending }: { retry: () => unknown; pending: boolean }) {
  return <button type="button" className="infra-retry" onClick={() => void retry()} disabled={pending}>Thử lại</button>;
}

// Infrastructure observations are exclusively supplied by the target APIs.
export function InfraTab() {
  const targets = useQuery({ queryKey: ['targets'], queryFn: fetchTargets, refetchInterval: 10000 });
  const contexts = useQueries({ queries: (targets.data ?? []).map(target => ({
    queryKey: ['target', target.target_id], queryFn: () => fetchTarget(target.target_id), refetchInterval: 30000,
  })) });

  if (targets.isPending) return <StatePanel state="loading" title="Đang tải hạ tầng..." />;
  if (targets.isError && !targets.data) return <StatePanel state="error" title="Không thể tải danh sách mục tiêu"
    action={<RetryButton retry={targets.refetch} pending={targets.isFetching} />} />;
  const items = targets.data ?? [];
  const staleList = targets.isError && targets.data !== undefined;
  return (
    <div className="infra-tab">
      {staleList && <StatePanel state="error" title="Danh sách chưa được cập nhật"
        description="Đang hiển thị dữ liệu lần tải trước."
        action={<RetryButton retry={targets.refetch} pending={targets.isFetching} />} />}
      {!items.length ? <StatePanel state="empty" title="Không có mục tiêu vận hành nào" /> : (
        <div className="infra-grid">
          {items.map((target, index) => {
            const query = contexts[index];
            const ctx = query?.data;
            const workloads = ctx?.workloads;
            const endpoints = ctx?.endpoints;
            const telemetry = ctx?.telemetry_source;
            const knownReadiness = workloads?.length && workloads.every(workload => typeof workload.ready === 'boolean');
            const ready = workloads?.filter(workload => workload.ready === true).length;
            return (
              <article key={target.target_id} className="infra-card" aria-label={target.application_id}>
                <header className="infra-card-head">
                  <div><h3>{target.application_id}</h3><small>{ctx?.cluster ?? '—'} / {target.namespace}</small></div>
                  <StatusBadge tone={stateTone(target.observed_state)}>{target.observed_state}</StatusBadge>
                </header>
                {query?.isError && <StatePanel state="error"
                  title={ctx ? 'Chi tiết chưa được cập nhật' : 'Không thể tải chi tiết mục tiêu'}
                  description={ctx ? 'Đang hiển thị dữ liệu lần tải trước.' : undefined}
                  action={<RetryButton retry={query.refetch} pending={query.isFetching} />} />}
                {!ctx && !query?.isError && <p className="infra-pending">Đang tải chi tiết…</p>}
                {ctx && <>
                  <section>
                    <h4>Workloads {knownReadiness ? <small>{ready}/{workloads?.length} sẵn sàng</small> : null}</h4>
                    {!workloads ? <p className="infra-unknown">Chưa có dữ liệu workloads</p>
                      : !workloads.length ? <p className="infra-empty">Không có workloads</p>
                        : <ul className="infra-workloads">{workloads.map(workload => <li key={workload.name} data-ready={workload.ready}>
                          <i aria-hidden /><span>{workload.name}</span>
                          <small>{workload.ready === true ? 'Sẵn sàng' : workload.ready === false ? 'Chưa sẵn sàng' : 'Chưa có dữ liệu'}</small>
                        </li>)}</ul>}
                  </section>
                  <section>
                    <h4>Endpoints</h4>
                    {!endpoints ? <p className="infra-unknown">Chưa có dữ liệu endpoints</p>
                      : !endpoints.length ? <p className="infra-empty">Không có endpoints</p>
                        : <div className="infra-table-wrap"><table className="infra-table">
                          <thead><tr><th>Tên</th><th>Port</th><th>NodePort</th><th>Trạng thái</th></tr></thead>
                          <tbody>{endpoints.map(endpoint => {
                            const url = safeHttpUrl(endpoint.url);
                            return <tr key={endpoint.name}>
                              <td>{url ? <a href={url} target="_blank" rel="noopener noreferrer">{endpoint.name}<ExternalLink size={11} aria-hidden /></a> : endpoint.name}</td>
                              <td>{Number.isFinite(endpoint.port) ? endpoint.port : '—'}</td>
                              <td>{endpoint.gateway_port != null && Number.isFinite(endpoint.gateway_port) ? endpoint.gateway_port : '—'}</td>
                              <td>{endpoint.ready === true ? 'Sẵn sàng' : endpoint.ready === false ? 'Chưa sẵn sàng' : 'Chưa có dữ liệu'}</td>
                            </tr>;
                          })}</tbody>
                        </table></div>}
                  </section>
                  <section>
                    <h4>Telemetry {telemetry && <small>{telemetry.source_id}</small>}</h4>
                    {telemetry ? <div className="infra-links">{([
                      ['Prometheus', telemetry.prometheus_url], ['Loki', telemetry.loki_url], ['Alertmanager', telemetry.alertmanager_url],
                    ] as const).map(([label, value]) => {
                      const url = safeHttpUrl(value);
                      return url ? <a key={label} href={url} target="_blank" rel="noopener noreferrer">{label}<ExternalLink size={11} aria-hidden /></a>
                        : <span className="infra-unknown" key={label}>{label} — liên kết không khả dụng</span>;
                    })}</div> : <p className="infra-unknown">Chưa có cấu hình telemetry</p>}
                  </section>
                </>}
                <footer className="infra-card-foot">
                  <span><span>{observedTime(ctx ? ctx.observed_at : target.observed_at)}</span>{ctx?.target_generation ? ` · generation ${ctx.target_generation}` : ''}</span>
                  <Link className="target-action-link" to={`/assistant?target=${encodeURIComponent(target.target_id)}`}>
                    <MessageSquareText size={14} aria-hidden />Điều tra với Trợ lý AI
                  </Link>
                </footer>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
