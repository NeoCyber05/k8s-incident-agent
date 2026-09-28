import { Link } from 'react-router-dom';
import { BrainCircuit, ArrowUpRight, TrendingUp } from 'lucide-react';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { FORECAST_LABEL, GRADE_LABEL, HEALTH_LABEL, KIND_LABEL, metricRows, type MapNode } from './model';
import type { ItsHealth, ItsIncident, ItsRootAnalysis } from './types';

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

export function NodePopup({ node, incidents }: { node: MapNode; incidents: ItsIncident[] }) {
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
          <span className="livemap-node-kind">{KIND_LABEL[node.kind]} · {node.siteName}</span>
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
