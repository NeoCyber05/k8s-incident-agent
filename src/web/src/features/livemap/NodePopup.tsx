import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { BrainCircuit, ArrowUpRight, TrendingUp, Network, MapPin } from 'lucide-react';
import { NEARBY_RADIUS_M, fetchItsNearbyDevices, fetchItsNodeAssessment, itsQueryKeys } from './api';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { FORECAST_LABEL, GRADE_LABEL, HEALTH_LABEL, kindLabel, metricRows, type MapNode } from './model';
import type { ItsHealth, ItsIncident, ItsNodeAssessment, ItsRootAnalysis } from './types';

export function healthTone(health: ItsHealth): StatusBadgeTone {
  if (health === 'online') return 'success';
  if (health === 'degraded') return 'warning';
  if (health === 'critical' || health === 'offline') return 'danger';
  return 'neutral';
}

const PENDING_STATES = new Set(['QUEUED', 'COLLECTING_CONTEXT', 'ANALYZING']);

export function analysisFor(incident: ItsIncident | undefined, nodeId?: string): ItsRootAnalysis | null {
  if (!incident) return null;
  const own = nodeId ? incident.root_alerts.find((root) => root.node_id === nodeId) : undefined;
  return (own ?? incident.root_alerts.find((root) => root.analysis?.summary) ?? incident.root_alerts[0])?.analysis ?? null;
}

export function AiSummary({ analysis }: { analysis: ItsRootAnalysis | null }) {
  if (!analysis) {
    return <p className="livemap-ai-text muted">Chưa có phân tích AI cho sự cố này.</p>;
  }
  if (PENDING_STATES.has(analysis.state)) {
    return <p className="livemap-ai-text muted">AI đang thu thập bằng chứng và phân tích nguyên nhân…</p>;
  }
  if (!analysis.summary) {
    return <p className="livemap-ai-text muted">Không đủ dữ liệu để kết luận ({analysis.state}).</p>;
  }
  return (
    <div className="livemap-ai-body">
      {analysis.top_cause ? (
        <p className="livemap-ai-cause">
          {analysis.top_cause}
          {analysis.confidence != null ? (
            <span className="mono"> · {Math.round(analysis.confidence * 100)}%</span>
          ) : null}
        </p>
      ) : null}
      <p className="livemap-ai-text">{analysis.summary}</p>
      {analysis.causal_chain.length > 0 ? (
        <ol className="livemap-chain">
          {analysis.causal_chain.slice(0, 4).map((link, index) => (
            <li key={`${link.from_node}-${link.to_node}-${index}`}>
              <span className="mono">{link.from_node}</span>
              <span className="livemap-chain-arrow" aria-hidden="true">→</span>
              <span className="mono">{link.to_node}</span>
              <span className="livemap-chain-mechanism">{link.mechanism}</span>
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  );
}

export function HealthScore({ node }: { node: MapNode }) {
  if (node.score === null) return null;
  return (
    <section className="livemap-score" data-grade={node.grade} aria-label="Điểm sức khỏe">
      <div className="livemap-score-head">
        <span>Điểm sức khỏe</span>
        <strong className="mono">
          {node.score}
          <small>/100</small>
        </strong>
        <span className="livemap-score-grade">{GRADE_LABEL[node.grade]}</span>
      </div>
      <div className="livemap-score-bar" aria-hidden="true">
        <i style={{ width: `${node.score}%` }} />
      </div>
      {node.components.length > 1 ? (
        <ul className="livemap-score-parts">
          {node.components.map((part) => (
            <li key={part.key} data-weak={part.score < 80}>
              <span>{part.label}</span>
              <span className="mono">{Math.round(part.score)}</span>
              <span className="livemap-score-detail">{part.detail}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {node.forecasts.map((forecast) => (
        <div key={forecast.kind} className="livemap-forecast" data-testid={`forecast-${node.id}-${forecast.kind}`}>
          <TrendingUp size={13} aria-hidden="true" />
          <div>
            <p className="livemap-forecast-title">Dự báo · {FORECAST_LABEL[forecast.kind]}</p>
            <p className="livemap-forecast-text">{forecast.message}</p>
          </div>
        </div>
      ))}
    </section>
  );
}

const ASSESSED_HEALTH = new Set<ItsHealth>(['degraded', 'critical', 'offline']);

function recommendationText(assessment: ItsNodeAssessment): string | null {
  const action = assessment.recommended_action;
  if (!action) return null;
  if (action.tool === 'its_reset_poe_port') {
    const port = action.switch_id && action.switch_port ? ` cổng ${action.switch_port} · ${action.switch_id}` : '';
    return `Reset PoE${port} cho ${action.device_id} (cần phê duyệt)`;
  }
  return `Phiếu sửa chữa cho ${action.node_id}${action.category ? ` (${action.category})` : ''}`;
}

/** Patient-0 and blast radius exactly as the agent's topology tool concluded. */
export function AgentAssessment({ nodeId }: { nodeId: string }) {
  const query = useQuery({
    queryKey: itsQueryKeys.assessment(nodeId),
    queryFn: () => fetchItsNodeAssessment(nodeId),
    staleTime: 5000,
    refetchInterval: 10000,
    retry: false,
  });
  if (query.isPending) {
    return <p className="livemap-ai-text muted">Agent đang truy vết topology…</p>;
  }
  const assessment = query.data;
  if (!assessment || !assessment.available) {
    return <p className="livemap-ai-text muted">Không truy vết được: telemetry thiết bị không khả dụng.</p>;
  }
  const root = assessment.suspected_root;
  if (!root) {
    return <p className="livemap-ai-text">Không thấy lỗi trên đường phụ thuộc của {nodeId}.</p>;
  }
  const isSelf = root.node_id === nodeId;
  const devices = assessment.blast_radius?.devices.length ?? 0;
  const recommendation = recommendationText(assessment);
  return (
    <dl className="livemap-assessment" data-testid={`assessment-${nodeId}`}>
      <div>
        <dt>Patient-0</dt>
        <dd>
          <span className="mono">{root.node_id}</span> · {root.reason}
          {isSelf ? ' (chính thiết bị này)' : ` — ${nodeId} chỉ là triệu chứng`}
        </dd>
      </div>
      {assessment.healthy_upstream.length > 0 ? (
        <div>
          <dt>Phía trên vẫn tốt</dt>
          <dd className="mono">{assessment.healthy_upstream.join(', ')}</dd>
        </div>
      ) : null}
      <div>
        <dt>Vùng ảnh hưởng</dt>
        <dd>{devices} thiết bị</dd>
      </div>
      {recommendation ? (
        <div>
          <dt>Đề xuất</dt>
          <dd>{recommendation}</dd>
        </div>
      ) : null}
    </dl>
  );
}

/** Devices within NEARBY_RADIUS_M (MongoDB $geoNear): candidates to cover a failing device. */
export function NearbyDevices({ nodeId, healthById }: { nodeId: string; healthById?: ReadonlyMap<string, ItsHealth> }) {
  const query = useQuery({
    queryKey: itsQueryKeys.nearby(nodeId),
    queryFn: () => fetchItsNearbyDevices(nodeId),
    staleTime: 60_000,
    retry: false,
  });
  if (query.isPending) {
    return <p className="livemap-ai-text muted">Đang tìm thiết bị lân cận…</p>;
  }
  if (query.isError) {
    return <p className="livemap-ai-text muted">Không tra cứu được thiết bị lân cận.</p>;
  }
  if (query.data.assets.length === 0) {
    return <p className="livemap-ai-text muted">Không có thiết bị nào trong bán kính {NEARBY_RADIUS_M} m.</p>;
  }
  return (
    <ul className="livemap-nearby" data-testid={`nearby-${nodeId}`}>
      {query.data.assets.map((asset) => {
        const health = healthById?.get(asset.id);
        return (
          <li key={asset.id}>
            <span className="mono">{asset.id}</span>
            <span className="livemap-nearby-distance mono">{Math.round(asset.distance_m)} m</span>
            {health ? <StatusBadge tone={healthTone(health)}>{HEALTH_LABEL[health]}</StatusBadge> : null}
          </li>
        );
      })}
    </ul>
  );
}

export function NodePopup({
  node,
  incidents,
  healthById,
}: {
  node: MapNode;
  incidents: ItsIncident[];
  healthById?: ReadonlyMap<string, ItsHealth>;
}) {
  const incident = node.incident ? incidents.find((item) => item.incident_id === node.incident?.incidentId) : undefined;
  const attributes = [
    ['Model', node.attributes.model],
    ['Hướng', node.attributes.heading],
    ['Cổng switch', node.switchId ? `${node.switchId}${node.attributes.switch_port ? ` · P${node.attributes.switch_port}` : ''}` : undefined],
    ['Nguồn cấp', node.attributes.power_feed],
    ['Tủ kỹ thuật', node.kind !== 'cabinet' ? node.cabinetId ?? undefined : undefined],
  ].filter((entry): entry is [string, string] => Boolean(entry[1]));

  return (
    <div className="livemap-node-card" data-testid={`node-popup-${node.id}`}>
      <header className="livemap-node-head">
        <div>
          <span className="livemap-node-kind">
            {kindLabel(node)} · {node.siteName}
            {node.realTelemetry ? <span className="livemap-real-badge">Thiết bị thật</span> : null}
          </span>
          <h3 className="mono">{node.id}</h3>
        </div>
        <StatusBadge tone={healthTone(node.health)}>{HEALTH_LABEL[node.health]}</StatusBadge>
      </header>

      {node.reasons.length > 0 ? (
        <ul className="livemap-reasons">
          {node.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      ) : null}

      <HealthScore node={node} />

      <dl className="livemap-metrics">
        {metricRows(node).map((row) => (
          <div key={row.label} data-tone={row.tone ?? 'normal'}>
            <dt>{row.label}</dt>
            <dd className="mono">{row.value}</dd>
          </div>
        ))}
      </dl>

      {attributes.length > 0 ? (
        <dl className="livemap-attributes">
          {attributes.map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      ) : null}

      {ASSESSED_HEALTH.has(node.health) ? (
        <section className="livemap-ai" data-role="assessment" aria-label="Agent đánh giá">
          <div className="livemap-ai-head">
            <Network size={14} aria-hidden="true" />
            <span>Agent đánh giá (truy vết topology)</span>
          </div>
          <AgentAssessment nodeId={node.id} />
        </section>
      ) : null}

      {node.kind !== 'cabinet' && ASSESSED_HEALTH.has(node.health) ? (
        <section className="livemap-ai" data-role="nearby" aria-label="Thiết bị lân cận">
          <div className="livemap-ai-head">
            <MapPin size={14} aria-hidden="true" />
            <span>Thiết bị lân cận (≤ {NEARBY_RADIUS_M} m)</span>
          </div>
          <NearbyDevices nodeId={node.id} healthById={healthById} />
        </section>
      ) : null}

      {node.incident ? (
        <section className="livemap-ai" data-role={node.incident.role}>
          <div className="livemap-ai-head">
            <BrainCircuit size={14} aria-hidden="true" />
            <span>{node.incident.role === 'root' ? 'Nguyên nhân gốc của sự cố' : 'Nằm trong vùng ảnh hưởng'}</span>
          </div>
          <p className="livemap-ai-incident">{node.incident.title}</p>
          <AiSummary analysis={analysisFor(incident, node.id)} />
          <Link className="livemap-link" to={`/incidents/${node.incident.incidentId}`}>
            Mở sự cố <ArrowUpRight size={13} aria-hidden="true" />
          </Link>
        </section>
      ) : null}
    </div>
  );
}
