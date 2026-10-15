import clsx from 'clsx';

// Ported from versus-incident (MIT); see ./versus-incident.LICENSE.
// Empty and flat input intentionally renders nothing rather than inventing a trend.
export function Sparkline({
  data,
  width = 80,
  height = 20,
  className,
  'aria-label': ariaLabel,
}: {
  data: (number | null)[];
  width?: number;
  height?: number;
  className?: string;
  'aria-label': string;
}) {
  const values = data.filter((value): value is number => value != null && Number.isFinite(value));
  if (values.length < 2) return null;

  const max = Math.max(...values);
  const min = Math.min(...values);
  if (max === min) return null;

  const pad = 2;
  const plotWidth = Math.max(0, width - pad * 2);
  const plotHeight = Math.max(0, height - pad * 2);
  const points = values
    .map((value, index) => {
      const x = pad + (index / (values.length - 1)) * plotWidth;
      const y = pad + plotHeight - ((value - min) / (max - min)) * plotHeight;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');

  return (
    <svg className={clsx('ui-sparkline', className)} role="img" aria-label={ariaLabel} viewBox={`0 0 ${width} ${height}`} width={width} height={height}>
      <polyline points={points} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}
