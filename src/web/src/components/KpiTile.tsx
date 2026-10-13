import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Sparkline } from './Sparkline';
import { useCountUp } from './useCountUp';

export type KpiTone = 'ok' | 'warn' | 'critical' | 'info';

// Ported from versus-incident (MIT); see ./versus-incident.LICENSE.
// A single loading flag keeps stale values from appearing current during refresh.
export function KpiTile({
  label,
  value,
  loading = false,
  icon: Icon,
  tone,
  foot,
  spark,
  sparkLabel,
  to,
}: {
  label: string;
  value: ReactNode;
  loading?: boolean;
  icon?: LucideIcon;
  tone?: KpiTone;
  foot?: ReactNode;
  /** Observed values only; flat data renders no invented trend line. */
  spark?: (number | null)[];
  /** Screen-reader summary required when a sparkline is shown. */
  sparkLabel?: string;
  to?: string;
}) {
  const shown = typeof value === 'number' ? <CountUp n={value} /> : value ?? '—';
  const body = (
    <>
      <div className="ui-kpi-head">
        <span className="ui-kpi-label">{label}</span>
        {Icon && <Icon size={14} aria-hidden="true" />}
      </div>
      {loading ? (
        <div className="ui-kpi-skeleton" aria-hidden="true" />
      ) : (
        <div className="ui-kpi-row">
          <span className="ui-kpi-value">{shown}</span>
          {spark && sparkLabel && <Sparkline data={spark} aria-label={sparkLabel} width={72} height={22} />}
        </div>
      )}
      {foot && <span className="ui-kpi-foot">{foot}</span>}
    </>
  );

  return to ? (
    <Link className="ui-kpi" data-tone={tone} data-loading={loading || undefined} aria-busy={loading} to={to}>{body}</Link>
  ) : (
    <div className="ui-kpi" data-tone={tone} data-loading={loading || undefined} aria-busy={loading}>{body}</div>
  );
}

function CountUp({ n }: { n: number }) {
  return <>{useCountUp(n).toLocaleString('vi-VN', { maximumFractionDigits: Number.isInteger(n) ? 0 : 20 })}</>;
}
