import React, { useEffect, useMemo, useRef, useState } from 'react';

import { SERIES } from './chartColors';

const GRID = '#1f293d';
const AXIS_TEXT = '#9ca3af';
const SURFACE = '#111827';

export interface Series {
  label: string;
  color: string;
  values: (number | null)[];
}

function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!ref.current) return;
    const ro = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  return [ref, width];
}

function niceMax(v: number): number {
  if (v <= 0) return 1;
  const exp = Math.pow(10, Math.floor(Math.log10(v)));
  const n = v / exp;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * exp;
}

function formatTime(ts: number, spanSeconds: number): string {
  const d = new Date(ts * 1000);
  if (spanSeconds <= 2 * 86400) return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return d.toLocaleDateString([], { month: 'short', day: 'numeric' });
}

function formatFull(ts: number): string {
  return new Date(ts * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

const PAD = { top: 10, right: 12, bottom: 22, left: 52 };

/** Time-series line chart: one y-axis, gaps where data is missing, crosshair tooltip on hover. */
export const LineChart: React.FC<{
  ts: number[];
  series: Series[];
  height?: number;
  yMax?: number;
  format: (v: number) => string;
  bucketSeconds: number;
  emptyText?: string;
}> = ({ ts, series, height = 160, yMax, format, bucketSeconds, emptyText = 'No samples yet' }) => {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);

  const hasData = series.some((s) => s.values.some((v) => v !== null));
  const nums = useMemo(() => series.flatMap((s) => s.values.filter((v): v is number => v !== null)), [series]);
  // Zero-based unless a value is negative (e.g. outdoor temperatures below 0 °C).
  const min = useMemo(() => {
    const low = Math.min(0, ...nums);
    return low < 0 ? -niceMax(-low * 1.1) : 0;
  }, [nums]);
  const max = useMemo(() => {
    if (yMax !== undefined) return yMax;
    const peak = Math.max(0, ...nums);
    return peak > 0 || min === 0 ? niceMax(peak * 1.1) : 0;
  }, [nums, yMax, min]);

  const innerW = Math.max(10, width - PAD.left - PAD.right);
  const innerH = height - PAD.top - PAD.bottom;
  const t0 = ts[0] ?? 0;
  const t1 = ts.length ? ts[ts.length - 1] : 1;
  const span = Math.max(bucketSeconds, t1 - t0);
  const x = (t: number) => PAD.left + ((t - t0) / span) * innerW;
  const range = max - min || 1;
  const y = (v: number) => PAD.top + innerH - ((Math.max(min, Math.min(v, max)) - min) / range) * innerH;

  const paths = series.map((s) => {
    let d = '';
    let pen = false;
    s.values.forEach((v, i) => {
      // A gap longer than two buckets (HomeOrch off, node unreachable) breaks the line.
      const gap = i > 0 && ts[i] - ts[i - 1] > bucketSeconds * 2.5;
      if (v === null || gap) pen = false;
      if (v === null) return;
      d += `${pen ? 'L' : 'M'}${x(ts[i]).toFixed(1)},${y(v).toFixed(1)}`;
      pen = true;
    });
    return d;
  });

  const ticks = [min, (min + max) / 2, max];
  const xTicks = width > 0 && ts.length > 1 ? [t0, t0 + span / 2, t1] : [];

  const onMove = (e: React.MouseEvent<SVGRectElement>) => {
    if (!ts.length) return;
    const rect = (e.target as SVGRectElement).getBoundingClientRect();
    const t = t0 + ((e.clientX - rect.left) / rect.width) * span;
    let best = 0;
    for (let i = 1; i < ts.length; i++) if (Math.abs(ts[i] - t) < Math.abs(ts[best] - t)) best = i;
    setHover(best);
  };

  return (
    <div ref={ref} className="relative w-full" style={{ height }}>
      {width > 0 && (
        <svg width={width} height={height} role="img" aria-label={series.map((s) => s.label).join(', ')}>
          {ticks.map((t) => (
            <g key={t}>
              <line x1={PAD.left} x2={width - PAD.right} y1={y(t)} y2={y(t)} stroke={GRID} strokeWidth={1} />
              <text x={PAD.left - 6} y={y(t) + 3} textAnchor="end" fontSize={10} fill={AXIS_TEXT}>
                {format(t)}
              </text>
            </g>
          ))}
          {xTicks.map((t, i) => (
            <text
              key={i}
              x={x(t)}
              y={height - 6}
              textAnchor={i === 0 ? 'start' : i === xTicks.length - 1 ? 'end' : 'middle'}
              fontSize={10}
              fill={AXIS_TEXT}
            >
              {formatTime(t, span)}
            </text>
          ))}
          {paths.map((d, i) => (
            <path key={i} d={d} fill="none" stroke={series[i].color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
          ))}
          {hover !== null && ts[hover] !== undefined && (
            <g>
              <line x1={x(ts[hover])} x2={x(ts[hover])} y1={PAD.top} y2={PAD.top + innerH} stroke="#4b5563" strokeWidth={1} />
              {series.map((s, i) =>
                s.values[hover] !== null ? (
                  <circle
                    key={i}
                    cx={x(ts[hover])}
                    cy={y(s.values[hover] as number)}
                    r={4}
                    fill={s.color}
                    stroke={SURFACE}
                    strokeWidth={2}
                  />
                ) : null
              )}
            </g>
          )}
          <rect
            x={PAD.left}
            y={PAD.top}
            width={innerW}
            height={innerH}
            fill="transparent"
            onMouseMove={onMove}
            onMouseLeave={() => setHover(null)}
          />
        </svg>
      )}
      {!hasData && (
        <div className="absolute inset-0 flex items-center justify-center text-xs text-gray-500 pointer-events-none">
          {emptyText}
        </div>
      )}
      {hover !== null && ts[hover] !== undefined && (
        <div
          className="absolute z-10 pointer-events-none rounded-lg bg-dark-900 border border-dark-600 px-2.5 py-1.5 text-[11px] shadow-xl"
          style={{
            top: 4,
            left: Math.min(Math.max(x(ts[hover]) + 10, 0), Math.max(0, width - 160)),
          }}
        >
          <div className="text-gray-400 mb-0.5">{formatFull(ts[hover])}</div>
          {series.map((s, i) => (
            <div key={i} className="flex items-center gap-1.5 text-gray-200 whitespace-nowrap">
              <span className="w-2 h-2 rounded-full" style={{ background: s.color }} />
              <span className="text-gray-400">{s.label}</span>
              <span className="font-semibold">{s.values[hover] === null ? '—' : format(s.values[hover] as number)}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

export const Legend: React.FC<{ items: { label: string; color: string }[] }> = ({ items }) => (
  <div className="flex flex-wrap gap-3 text-[11px] text-gray-400">
    {items.map((it) => (
      <span key={it.label} className="flex items-center gap-1.5">
        <span className="w-2.5 h-2.5 rounded-sm" style={{ background: it.color }} />
        {it.label}
      </span>
    ))}
  </div>
);

/** Stacked daily bars with a per-bar tooltip. */
export const StackedBars: React.FC<{
  labels: string[];
  series: Series[];
  height?: number;
}> = ({ labels, series, height = 160 }) => {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const totals = labels.map((_, i) => series.reduce((sum, s) => sum + (s.values[i] ?? 0), 0));
  const max = niceMax(Math.max(1, ...totals));
  const innerW = Math.max(10, width - PAD.left - PAD.right);
  const innerH = height - PAD.top - PAD.bottom;
  const slot = innerW / Math.max(1, labels.length);
  const barW = Math.max(2, Math.min(28, slot - 4));
  const y = (v: number) => PAD.top + innerH - (v / max) * innerH;
  const ticks = [0, max / 2, max];
  const labelEvery = Math.ceil(labels.length / Math.max(1, Math.floor(innerW / 60)));

  return (
    <div ref={ref} className="relative w-full" style={{ height }}>
      {width > 0 && (
        <svg width={width} height={height} role="img" aria-label="Activity per day">
          {ticks.map((t) => (
            <g key={t}>
              <line x1={PAD.left} x2={width - PAD.right} y1={y(t)} y2={y(t)} stroke={GRID} strokeWidth={1} />
              <text x={PAD.left - 6} y={y(t) + 3} textAnchor="end" fontSize={10} fill={AXIS_TEXT}>
                {Number.isInteger(t) ? t : t.toFixed(1)}
              </text>
            </g>
          ))}
          {labels.map((label, i) => {
            const cx = PAD.left + slot * i + slot / 2;
            let acc = 0;
            return (
              <g key={label} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
                <rect x={PAD.left + slot * i} y={PAD.top} width={slot} height={innerH} fill="transparent" />
                {series.map((s, si) => {
                  const v = s.values[i] ?? 0;
                  if (!v) return null;
                  const top = y(acc + v);
                  const h = y(acc) - top;
                  acc += v;
                  // 2px surface gap between stacked segments.
                  return (
                    <rect
                      key={si}
                      x={cx - barW / 2}
                      y={top + 1}
                      width={barW}
                      height={Math.max(1, h - 2)}
                      rx={2}
                      fill={s.color}
                      opacity={hover === null || hover === i ? 1 : 0.5}
                    />
                  );
                })}
                {i % labelEvery === 0 && (
                  <text x={cx} y={height - 6} textAnchor="middle" fontSize={10} fill={AXIS_TEXT}>
                    {new Date(label + 'T00:00:00').toLocaleDateString([], { month: 'short', day: 'numeric' })}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      )}
      {hover !== null && (
        <div
          className="absolute z-10 pointer-events-none rounded-lg bg-dark-900 border border-dark-600 px-2.5 py-1.5 text-[11px] shadow-xl"
          style={{ top: 4, left: Math.min(PAD.left + slot * hover + slot, Math.max(0, width - 150)) }}
        >
          <div className="text-gray-400 mb-0.5">
            {new Date(labels[hover] + 'T00:00:00').toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' })}
          </div>
          {series.map((s, i) => (
            <div key={i} className="flex items-center gap-1.5 text-gray-200 whitespace-nowrap">
              <span className="w-2 h-2 rounded-full" style={{ background: s.color }} />
              <span className="text-gray-400">{s.label}</span>
              <span className="font-semibold">{s.values[hover] ?? 0}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

/** Tiny CPU trend for table rows; no axes, decoration only next to the numbers. */
export const Sparkline: React.FC<{ values: (number | null)[]; color?: string; width?: number; height?: number }> = ({
  values,
  color = SERIES[0],
  width = 96,
  height = 24,
}) => {
  const nums = values.filter((v): v is number => v !== null);
  if (nums.length < 2) return <span className="text-gray-600 text-[11px]">—</span>;
  const max = Math.max(1, ...nums);
  let d = '';
  values.forEach((v, i) => {
    if (v === null) return;
    const px = (i / Math.max(1, values.length - 1)) * (width - 2) + 1;
    const py = height - 1 - (v / max) * (height - 2);
    d += `${d ? 'L' : 'M'}${px.toFixed(1)},${py.toFixed(1)}`;
  });
  return (
    <svg width={width} height={height} aria-hidden="true">
      <path d={d} fill="none" stroke={color} strokeWidth={1.5} strokeLinejoin="round" />
    </svg>
  );
};
