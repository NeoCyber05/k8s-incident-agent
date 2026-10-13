import { Link } from 'react-router-dom';
import { ArrowUpRight } from 'lucide-react';
import { Sparkline } from '../../components/Sparkline';
import type { ApplicationSlo, SloObjective } from './types';
import {
  budgetFill, formatBudget, formatBurn, formatPercent, isMeasured,
  objectiveLabel, objectiveTarget, stateLabel,
} from './model';

// Layout inspired by versus-incident SLORecommendationsPage (MIT).
// Attribution: ../../components/versus-incident.LICENSE.
export function SloCard({ slo }: { slo: ApplicationSlo }) {
  return (
    <article className="slo-card" data-state={slo.state} aria-label={slo.display_name}>
      <header className="slo-card-head">
        <div>
          <h3>{slo.display_name}</h3>
          <small>{slo.namespace} · cửa sổ {slo.compliance_window}</small>
          {slo.service_name && <small className="slo-measurement">Gateway đo lường: {slo.service_name}</small>}
        </div>
        <span className="slo-state" data-state={slo.state}>{stateLabel[slo.state]}</span>
      </header>
      {slo.reason && <p className="slo-reason">{slo.reason}</p>}
      {slo.objectives.map(objective => <ObjectiveRow key={objective.kind} objective={objective} />)}
      <footer className="slo-card-foot">
        <Link to={'/cloud-topology?' + new URLSearchParams({ application_id: slo.application_id })}>Xem dịch vụ</Link>
        <ArrowUpRight size={12} aria-hidden />
      </footer>
    </article>
  );
}

function ObjectiveRow({ objective: o }: { objective: SloObjective }) {
  const fill = budgetFill(o.budget_remaining);
  const label = objectiveLabel[o.kind];
  return (
    <section className="slo-objective" data-state={o.state} aria-label={label}>
      <div className="slo-objective-head">
        <strong>{label}</strong><small>{objectiveTarget(o)}</small>
        <span className="slo-objective-state" data-state={o.state}>{stateLabel[o.state]}</span>
      </div>
      <div className="slo-objective-body">
        <div className="slo-attained"><span>{formatPercent(o.attained)}</span><small>đạt được</small></div>
        <ObjectiveHistory data={o.series} label={`${label} 1 giờ gần nhất`} />
      </div>
      <div className="slo-budget">
        <div className="slo-budget-label"><span>Ngân sách lỗi còn lại</span><b>{formatBudget(o.budget_remaining)}</b></div>
        <div className="slo-budget-bar" data-unknown={fill === null} role="progressbar"
          aria-label={`Ngân sách lỗi ${label}`} aria-valuemin={0} aria-valuemax={100}
          aria-valuenow={fill === null ? undefined : Math.round(fill * 100)}
          aria-valuetext={fill === null ? 'Chưa có dữ liệu' : formatBudget(o.budget_remaining)}>
          {fill !== null && <i style={{ width: `${fill * 100}%` }} />}
        </div>
      </div>
      <dl className="slo-burn">
        <div><dt>Burn 5 phút</dt><dd data-hot={isMeasured(o.burn_rate_short) && o.burn_rate_short >= 2}>{formatBurn(o.burn_rate_short)}</dd></div>
        <div><dt>Burn 1 giờ</dt><dd data-hot={isMeasured(o.burn_rate_long) && o.burn_rate_long >= 1}>{formatBurn(o.burn_rate_long)}</dd></div>
      </dl>
    </section>
  );
}

function ObjectiveHistory({ data, label }: { data: (number | null)[]; label: string }) {
  const values = data.filter(isMeasured);
  if (!values.length) return <small className="slo-history-empty">Chưa có lịch sử 1 giờ</small>;
  const min = Math.min(...values);
  const max = Math.max(...values);
  if (values.length === data.length && values.length >= 2 && min !== max) {
    return <Sparkline data={data} aria-label={label} width={96} height={28} />;
  }

  // Preserve the original time slots across gaps; the shared Sparkline removes
  // nulls. Keep that established component untouched for its existing callers.
  const segments: string[][] = [];
  let segment: string[] = [];
  data.forEach((value, index) => {
    if (!isMeasured(value)) {
      if (segment.length) segments.push(segment);
      segment = [];
      return;
    }
    const x = data.length === 1 ? 48 : 2 + index / (data.length - 1) * 92;
    const y = max === min ? 14 : 26 - (value - min) / (max - min) * 24;
    segment.push(`${x.toFixed(1)},${y.toFixed(1)}`);
  });
  if (segment.length) segments.push(segment);
  return (
    <svg className="ui-sparkline slo-history" role="img" aria-label={label} viewBox="0 0 96 28" width={96} height={28}>
      {segments.map((points, index) => points.length === 1
        ? <circle key={index} cx={points[0].split(',')[0]} cy={points[0].split(',')[1]} r="1.5" fill="currentColor" />
        : <polyline key={index} points={points.join(' ')} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />)}
    </svg>
  );
}
