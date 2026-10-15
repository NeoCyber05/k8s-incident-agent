import React, { useState, useMemo } from 'react';
import { MetricSeries } from '../../api/types';

interface MetricTimeSeriesChartProps {
  series: MetricSeries[];
  title?: string;
  unit?: string;
  height?: number;
  color?: string;
  fillOpacity?: number;
  className?: string;
}

const COLOR_PALETTE = [
  '#79a9c2', // Primary accent cyan
  '#7d9eac', // Sage / green
  '#d4865e', // Warning orange
  '#c98291', // Danger rose
  '#9a8bc4', // Purple
  '#63b3ed', // Blue
];

export const MetricTimeSeriesChart: React.FC<MetricTimeSeriesChartProps> = ({
  series = [],
  title,
  unit = '',
  height = 200,
  color = '#79a9c2',
  fillOpacity = 0.15,
  className = '',
}) => {
  const [hoverIndex, setHoverIndex] = useState<{ seriesIdx: number; pointIdx: number } | null>(null);

  // Flatten and calculate min/max/current across all series
  const { allPoints, minVal, maxVal, minTime, maxTime, stats } = useMemo(() => {
    let minV = Infinity;
    let maxV = -Infinity;
    let minT = Infinity;
    let maxT = -Infinity;

    const parsedSeries = (series || []).map((s, sIdx) => {
      const metric = s.metric || {};
      const rawLabel = Object.entries(metric)
        .map(([key, value]) => `${key}="${value}"`)
        .join(' ');
      const pts = (s.values || []).map(([ts, val]) => {
        const numVal = parseFloat(val) || 0;
        const timeSec = ts;
        if (numVal < minV) minV = numVal;
        if (numVal > maxV) maxV = numVal;
        if (timeSec < minT) minT = timeSec;
        if (timeSec > maxT) maxT = timeSec;
        return { time: timeSec, value: numVal };
      });
      return {
        label: metric.service || metric.destination_canonical_service || metric.pod || metric.instance || `Chuỗi ${sIdx + 1}`,
        rawLabel,
        points: pts,
      };
    });

    if (minV === Infinity) minV = 0;
    if (maxV === -Infinity) maxV = 1;
    if (minV === maxV) maxV = minV + 1; // avoid divide by zero

    // Range buffer (10% padding top)
    const vSpan = maxV - minV;
    const adjustedMax = maxV + vSpan * 0.1;
    const adjustedMin = Math.max(0, minV - vSpan * 0.05);

    // Current, avg, peak
    let totalVals = 0;
    let countVals = 0;
    let peak = 0;
    let current = 0;

    parsedSeries.forEach((s) => {
      s.points.forEach((p) => {
        totalVals += p.value;
        countVals++;
        if (p.value > peak) peak = p.value;
      });
      if (s.points.length > 0) {
        current = s.points[s.points.length - 1].value;
      }
    });

    const avg = countVals > 0 ? totalVals / countVals : 0;

    return {
      allPoints: parsedSeries,
      minVal: unit === '%' ? 0 : adjustedMin,
      maxVal: unit === '%' ? 100 : adjustedMax,
      minTime: minT === Infinity ? 0 : minT,
      maxTime: maxT === -Infinity ? 1 : maxT,
      stats: { current, peak, avg },
    };
  }, [series, unit]);

  const width = 600;
  const padding = { top: 20, right: 24, bottom: 28, left: 52 };
  const chartW = width - padding.left - padding.right;
  const chartH = height - padding.top - padding.bottom;

  const getX = (time: number) => {
    if (maxTime === minTime) return padding.left;
    return padding.left + ((time - minTime) / (maxTime - minTime)) * chartW;
  };

  const getY = (val: number) => {
    if (maxVal === minVal) return padding.top + chartH / 2;
    const normalized = (val - minVal) / (maxVal - minVal);
    return padding.top + chartH - normalized * chartH;
  };

  const formatValue = (num: number) => {
    if (unit === '%') return num.toLocaleString('vi-VN', { maximumFractionDigits: 2 });
    if (num >= 1000000) return `${(num / 1000000).toFixed(2)}M`;
    if (num >= 1000) return `${(num / 1000).toFixed(1)}k`;
    if (num >= 10) return num.toFixed(1);
    if (num >= 0.01) return num.toFixed(2);
    if (num > 0) return num.toFixed(3);
    return '0';
  };

  const formatTime = (epochSec: number) => {
    const d = new Date(epochSec * 1000);
    return d.toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
  };

  const hasData = allPoints.some((s) => s.points.length > 0);

  // Y-axis grid ticks (4 intervals)
  const yTicks = (unit === '%' ? [0, 0.25, 0.5, 0.75, 1] : [0, 0.33, 0.66, 1]).map((ratio) => {
    const val = minVal + (maxVal - minVal) * ratio;
    return {
      y: getY(val),
      label: `${formatValue(val)}${unit ? ' ' + unit : ''}`,
    };
  });

  // X-axis ticks (3 intervals)
  const xTicks = hasData
    ? [0, 0.5, 1].map((ratio) => {
        const time = minTime + (maxTime - minTime) * ratio;
        return {
          x: getX(time),
          label: formatTime(time),
        };
      })
    : [];

  const activePoint = useMemo(() => {
    if (!hoverIndex) return null;
    const s = allPoints[hoverIndex.seriesIdx];
    if (!s) return null;
    const pt = s.points[hoverIndex.pointIdx];
    if (!pt) return null;
    return {
      x: getX(pt.time),
      y: getY(pt.value),
      time: formatTime(pt.time),
      value: `${formatValue(pt.value)} ${unit}`.trim(),
      label: s.label,
    };
  }, [hoverIndex, allPoints, minTime, maxTime, minVal, maxVal]);

  return (
    <div className={`metric-chart-card ${className}`}>
      <div className="metric-chart-header">
        {title && <span className="metric-chart-title">{title}</span>}
        {hasData && (
          <div className="metric-chart-stats">
            <span className="stat-pill">
              <span className="stat-label">Hiện tại:</span>
              <strong>{formatValue(stats.current)} {unit}</strong>
            </span>
            <span className="stat-pill">
              <span className="stat-label">Cao nhất:</span>
              <strong>{formatValue(stats.peak)} {unit}</strong>
            </span>
            <span className="stat-pill">
              <span className="stat-label">Trung bình:</span>
              <strong>{formatValue(stats.avg)} {unit}</strong>
            </span>
          </div>
        )}
      </div>

      <div className="metric-chart-body">
        {!hasData ? (
          <div className="metric-chart-empty metric-chart-empty-compact">
            Chưa có mẫu trong khoảng thời gian này
          </div>
        ) : (
          <svg
            viewBox={`0 0 ${width} ${height}`}
            className="metric-svg"
            style={{ height }}
            preserveAspectRatio="none"
            onMouseLeave={() => setHoverIndex(null)}
          >
            <defs>
              {allPoints.map((_, idx) => {
                const strokeColor = COLOR_PALETTE[idx % COLOR_PALETTE.length] || color;
                return (
                  <linearGradient id={`grad-${idx}`} key={idx} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={strokeColor} stopOpacity={fillOpacity * 2} />
                    <stop offset="100%" stopColor={strokeColor} stopOpacity={0} />
                  </linearGradient>
                );
              })}
            </defs>

            {/* Horizontal Gridlines & Y-labels */}
            {yTicks.map((t, idx) => (
              <g key={idx} className="chart-grid-row">
                <line
                  x1={padding.left}
                  y1={t.y}
                  x2={width - padding.right}
                  y2={t.y}
                  stroke="rgba(255, 255, 255, 0.07)"
                  strokeDasharray="3 3"
                />
                <text
                  x={padding.left - 8}
                  y={t.y + 3}
                  textAnchor="end"
                  fontSize="9"
                  fontFamily="var(--mono)"
                  fill="var(--subtle)"
                >
                  {t.label}
                </text>
              </g>
            ))}

            {/* X-axis ticks */}
            {xTicks.map((t, idx) => (
              <text
                key={idx}
                x={t.x}
                y={height - 8}
                textAnchor={idx === 0 ? 'start' : idx === xTicks.length - 1 ? 'end' : 'middle'}
                fontSize="9"
                fontFamily="var(--mono)"
                fill="var(--subtle)"
              >
                {t.label}
              </text>
            ))}

            {/* Series Paths */}
            {allPoints.map((s, sIdx) => {
              if (s.points.length === 0) return null;
              const strokeColor = COLOR_PALETTE[sIdx % COLOR_PALETTE.length] || color;

              // Build line path
              const lineCommands = s.points.map((pt, pIdx) => {
                const x = getX(pt.time);
                const y = getY(pt.value);
                return `${pIdx === 0 ? 'M' : 'L'} ${x} ${y}`;
              });
              const linePath = lineCommands.join(' ');

              // Build area path
              const firstX = getX(s.points[0].time);
              const lastX = getX(s.points[s.points.length - 1].time);
              const bottomY = padding.top + chartH;
              const areaPath = `${linePath} L ${lastX} ${bottomY} L ${firstX} ${bottomY} Z`;

              return (
                <g key={sIdx}>
                  <path d={areaPath} fill={`url(#grad-${sIdx})`} />
                  <path
                    d={linePath}
                    fill="none"
                    stroke={strokeColor}
                    strokeWidth="1.75"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </g>
              );
            })}

            {/* Interactive hover overlay points */}
            {allPoints.map((s, sIdx) =>
              s.points.map((pt, pIdx) => (
                <circle
                  key={`${sIdx}-${pIdx}`}
                  cx={getX(pt.time)}
                  cy={getY(pt.value)}
                  r={hoverIndex?.seriesIdx === sIdx && hoverIndex?.pointIdx === pIdx ? 4 : 2}
                  fill={COLOR_PALETTE[sIdx % COLOR_PALETTE.length]}
                  opacity={hoverIndex?.seriesIdx === sIdx && hoverIndex?.pointIdx === pIdx ? 1 : 0.4}
                  className="chart-point-target"
                  onMouseEnter={() => setHoverIndex({ seriesIdx: sIdx, pointIdx: pIdx })}
                />
              ))
            )}

            {/* Crosshair indicator on hover */}
            {activePoint && (
              <g className="chart-crosshair">
                <line
                  x1={activePoint.x}
                  y1={padding.top}
                  x2={activePoint.x}
                  y2={padding.top + chartH}
                  stroke="rgba(255, 255, 255, 0.3)"
                  strokeDasharray="2 2"
                />
                <circle cx={activePoint.x} cy={activePoint.y} r={4.5} fill="#fff" stroke="var(--accent)" strokeWidth="2" />
              </g>
            )}
          </svg>
        )}

        {/* Hover Tooltip card */}
        {activePoint && (
          <div
            className="chart-tooltip"
            style={{
              left: `${(activePoint.x / width) * 100}%`,
              top: `${(activePoint.y / height) * 100}%`,
            }}
          >
            <div className="tooltip-time">{activePoint.time}</div>
            <div className="tooltip-val">{activePoint.value}</div>
            {activePoint.label && <div className="tooltip-label">{activePoint.label}</div>}
          </div>
        )}
      </div>

      {allPoints.length > 1 && (
        <div className="metric-chart-legends">
          {allPoints.map((s, sIdx) => (
            <div className="legend-item" key={sIdx} title={s.rawLabel || s.label}>
              <span
                className="legend-dot"
                style={{ backgroundColor: COLOR_PALETTE[sIdx % COLOR_PALETTE.length] }}
              />
              <span className="legend-name mono">{s.label}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
