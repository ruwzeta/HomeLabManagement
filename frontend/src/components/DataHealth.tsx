import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  HeartPulse,
  RefreshCw,
  Loader2,
  AlertCircle,
  CircleCheck,
  CircleAlert,
  CircleHelp,
  TriangleAlert,
  Activity,
  TrendingUp,
  TrendingDown,
  Minus,
  Sparkles,
  Send,
  Plus,
  Trash2,
  Save,
  Search,
  ChevronDown,
  ChevronRight,
  HardDrive,
  Container,
  Thermometer,
  Archive,
  Server,
} from 'lucide-react';
import { api } from '../api';
import type {
  Anomaly,
  DataGap,
  DataHealthOverview,
  DataHealthSettings,
  DataHealthTrends,
  Digest,
  HAEntityOption,
  HealthStatus,
  LLMEndpoint,
  SourceHealth,
  SourceKind,
  SourceSeries,
  TrackedSensor,
  Trend,
} from '../types';
import { LineChart, Legend } from './charts';
import { SERIES } from './chartColors';

type View = 'overview' | 'sources' | 'trends' | 'settings';
type SeriesRange = '24h' | '7d' | '30d';

const REFRESH_MS = 60000;
const card = 'rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden';
const cardTitle = 'text-xs font-semibold tracking-wider uppercase text-gray-400';
const btn =
  'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
const btnPrimary = `${btn} bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20`;
const inputCls =
  'px-3 py-1.5 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200 focus:outline-none focus:border-cyan-500';

const STATUS_STYLE: Record<HealthStatus, { text: string; bg: string; label: string; icon: typeof CircleCheck }> = {
  pass: { text: 'text-emerald-300', bg: 'bg-emerald-500/15', label: 'OK', icon: CircleCheck },
  warn: { text: 'text-amber-300', bg: 'bg-amber-500/15', label: 'Warning', icon: TriangleAlert },
  fail: { text: 'text-rose-300', bg: 'bg-rose-500/15', label: 'Failing', icon: CircleAlert },
  unknown: { text: 'text-gray-400', bg: 'bg-dark-700', label: 'No data', icon: CircleHelp },
};

const KIND_LABEL: Record<SourceKind, string> = { node: 'Node', container: 'Container', sensor: 'Sensor', backup: 'Backup' };
const KIND_ICON: Record<SourceKind, typeof Server> = { node: Server, container: Container, sensor: Thermometer, backup: Archive };

const GAP_STYLE: Record<DataGap['cause'], { color: string; label: string }> = {
  homeorch_off: { color: '#6b7280', label: 'HomeOrch off' },
  offline: { color: '#e5484d', label: 'Offline' },
  unavailable: { color: '#c98500', label: 'Unavailable' },
  missing: { color: '#8b5cf6', label: 'No value' },
};

const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

const fmtCoverage = (v: number | null) => (v === null ? '—' : `${(v * 100).toFixed(v >= 0.995 ? 0 : 1)}%`);
const fmtNum = (v: number | null | undefined, digits = 1) =>
  v === null || v === undefined ? '—' : Math.abs(v) >= 100 ? Math.round(v).toString() : v.toFixed(digits).replace(/\.0+$/, '');

function agoTs(ts: number | null): string {
  if (!ts) return '—';
  const mins = Math.round((Date.now() / 1000 - ts) / 60);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  if (mins < 48 * 60) return `${Math.round(mins / 60)} h ago`;
  return `${Math.round(mins / 1440)} days ago`;
}

function duration(seconds: number): string {
  const mins = Math.round(seconds / 60);
  if (mins < 60) return `${mins} min`;
  if (mins < 48 * 60) return `${(mins / 60).toFixed(mins < 600 ? 1 : 0)} h`;
  return `${Math.round(mins / 1440)} days`;
}

const when = (ts: number) =>
  new Date(ts * 1000).toLocaleString([], { weekday: 'short', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });

function scoreColor(score: number | null): string {
  if (score === null) return 'text-gray-400';
  if (score >= 90) return 'text-emerald-300';
  if (score >= 60) return 'text-amber-300';
  return 'text-rose-300';
}

const StatusBadge: React.FC<{ status: HealthStatus }> = ({ status }) => {
  const s = STATUS_STYLE[status];
  const Icon = s.icon;
  return (
    <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium ${s.bg} ${s.text}`}>
      <Icon className="w-3 h-3" /> {s.label}
    </span>
  );
};

/** Min-max scaled line for small trend previews (unlike Sparkline, which starts at 0). */
const MiniLine: React.FC<{ values: number[]; color?: string; width?: number; height?: number; limit?: number | null }> = ({
  values,
  color = SERIES[0],
  width = 140,
  height = 36,
  limit,
}) => {
  if (values.length < 2) return <span className="text-gray-600 text-[11px]">—</span>;
  const lo = Math.min(...values);
  const hi = Math.max(...values, limit ?? -Infinity);
  const span = hi - lo || 1;
  const y = (v: number) => height - 2 - ((v - lo) / span) * (height - 4);
  const d = values
    .map((v, i) => `${i ? 'L' : 'M'}${((i / (values.length - 1)) * (width - 2) + 1).toFixed(1)},${y(v).toFixed(1)}`)
    .join('');
  return (
    <svg width={width} height={height} aria-hidden="true">
      {limit !== null && limit !== undefined && (
        <line x1={0} x2={width} y1={y(limit)} y2={y(limit)} stroke="#e5484d" strokeDasharray="3 3" strokeWidth={1} />
      )}
      <path d={d} fill="none" stroke={color} strokeWidth={1.75} strokeLinejoin="round" />
    </svg>
  );
};

/** A strip across the chart's time range with each gap drawn in its cause's colour. */
const GapStrip: React.FC<{ start: number; end: number; gaps: DataGap[] }> = ({ start, end, gaps }) => {
  const span = Math.max(1, end - start);
  return (
    <div>
      <div className="relative h-3 rounded bg-emerald-500/20 overflow-hidden" aria-label="Data coverage timeline">
        {gaps.map((g, i) => {
          const left = Math.max(0, ((g.start - start) / span) * 100);
          const right = Math.min(100, ((g.end - start) / span) * 100);
          if (right <= 0 || left >= 100) return null;
          return (
            <div
              key={i}
              className="absolute top-0 bottom-0"
              style={{ left: `${left}%`, width: `${Math.max(0.4, right - left)}%`, background: GAP_STYLE[g.cause].color }}
              title={`${GAP_STYLE[g.cause].label}: ${when(g.start)} for ${duration(g.end - g.start)}`}
            />
          );
        })}
      </div>
      <div className="mt-1.5">
        <Legend
          items={[
            { label: 'Data present', color: 'rgba(16,185,129,0.45)' },
            ...Object.values(GAP_STYLE).map((g) => ({ label: g.label, color: g.color })),
          ]}
        />
      </div>
    </div>
  );
};

const AnomalyRow: React.FC<{ a: Anomaly }> = ({ a }) => {
  const high = a.value > a.high;
  return (
    <div className="flex items-start gap-3 py-2">
      <span className={`mt-0.5 p-1.5 rounded-lg ${a.ongoing ? 'bg-amber-500/15 text-amber-300' : 'bg-dark-700 text-gray-400'}`}>
        <Activity className="w-3.5 h-3.5" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="text-sm text-white">
          {high ? 'High' : 'Low'} {a.label === a.label.toUpperCase() ? a.label : a.label.toLowerCase()} on <span className="font-semibold">{a.source_name}</span>
        </div>
        <div className="text-xs text-gray-400">
          {fmtNum(a.value)}
          {a.unit} now, normally {fmtNum(a.low)}–{fmtNum(a.high)}
          {a.unit} at this time · {a.ongoing
            ? a.ts - a.started < 60
              ? 'just started'
              : `for ${duration(a.ts - a.started)}`
            : `ended, from ${when(a.started)}`}
        </div>
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------

export const DataHealth: React.FC<{ onProblemCount?: (count: number) => void }> = ({ onProblemCount }) => {
  const [view, setView] = useState<View>('overview');
  const [data, setData] = useState<DataHealthOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  const load = useCallback(
    async (force = false) => {
      setError(null);
      if (force) setRefreshing(true);
      try {
        const d = force ? await api.refreshDataHealth() : await api.getDataHealth();
        setData(d);
        onProblemCount?.(d.counts.fail ?? 0);
      } catch (err: any) {
        setError(err.message || 'Failed to load Data Health');
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [onProblemCount]
  );

  useEffect(() => {
    load();
    const timer = setInterval(() => load(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  const openSource = (id: string) => {
    setSelected(id);
    setView('sources');
  };

  if (loading && !data) {
    return (
      <div className="flex items-center justify-center py-24 text-cyan-400">
        <Loader2 className="w-8 h-8 animate-spin" />
      </div>
    );
  }

  const views: { id: View; label: string }[] = [
    { id: 'overview', label: 'Overview' },
    { id: 'sources', label: 'Sources' },
    { id: 'trends', label: 'Trends' },
    { id: 'settings', label: 'Settings' },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white flex items-center gap-2">
            <HeartPulse className="w-5 h-5 text-cyan-400" /> Data Health
          </h2>
          <p className="text-sm text-gray-400 mt-1">
            How complete and believable your homelab's data is, and what it says. Checked every 5 minutes.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex rounded-lg border border-dark-600 overflow-hidden text-xs" role="tablist" aria-label="Data Health views">
            {views.map((v) => (
              <button
                key={v.id}
                role="tab"
                aria-selected={view === v.id}
                onClick={() => setView(v.id)}
                className={`px-3 py-1.5 ${view === v.id ? 'bg-cyan-500/15 text-cyan-300' : 'bg-dark-900 text-gray-400 hover:text-gray-200'}`}
              >
                {v.label}
              </button>
            ))}
          </div>
          <button className={btnNeutral} onClick={() => load(true)} title="Run the checks now" disabled={refreshing}>
            <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-center gap-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0" /> {error}
        </div>
      )}
      {data && !data.sampling && (
        <div className="p-3 rounded-xl bg-amber-950/40 border border-amber-800 text-amber-200 text-xs">
          Sampling is off (HOMEORCH_METRICS_SAMPLER=false), so no new data is collected or checked.
        </div>
      )}
      {data?.ha_error && (
        <div className="p-3 rounded-xl bg-amber-950/40 border border-amber-800 text-amber-200 text-xs">
          Home Assistant sensors aren't being sampled: {data.ha_error}
        </div>
      )}
      {data && data.sensors_configured === 0 && view !== 'settings' && (
        <div className="p-3 rounded-xl bg-cyan-950/30 border border-cyan-900 text-cyan-200 text-xs flex items-center justify-between gap-3">
          <span>No Home Assistant sensors are tracked yet. Pick the ones you care about (thermometers, gaming sensors…).</span>
          <button className={btnPrimary} onClick={() => setView('settings')}>
            <Plus className="w-3.5 h-3.5" /> Add sensors
          </button>
        </div>
      )}

      {data && view === 'overview' && <OverviewView data={data} onOpen={openSource} onDigest={(d) => setData({ ...data, latest_digest: d })} />}
      {data && view === 'sources' && <SourcesView data={data} selected={selected} onSelect={setSelected} />}
      {view === 'trends' && <TrendsView />}
      {view === 'settings' && <SettingsView onSaved={() => load(true)} />}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Overview
// ---------------------------------------------------------------------------

const OverviewView: React.FC<{ data: DataHealthOverview; onOpen: (id: string) => void; onDigest: (d: Digest) => void }> = ({
  data,
  onOpen,
  onDigest,
}) => {
  const attention = data.sources.filter((s) => s.status === 'fail' || s.status === 'warn');
  const history = data.score_history.map((d) => d.score);
  return (
    <div className="space-y-6">
      <div className="grid gap-4 grid-cols-2 lg:grid-cols-4">
        <div className={`${card} p-4`}>
          <div className={cardTitle}>Health score</div>
          <div className="flex items-end justify-between gap-2 mt-2">
            <div className={`text-4xl font-bold ${scoreColor(data.score)}`}>
              {data.score ?? '—'}
              <span className="text-base text-gray-500 font-medium">/100</span>
            </div>
            <MiniLine values={history} width={90} height={32} color={SERIES[2]} />
          </div>
          <div className="text-[11px] text-gray-500 mt-1">
            {history.length > 1 ? `Last ${history.length} days` : 'History builds up day by day'}
          </div>
        </div>
        <div className={`${card} p-4`}>
          <div className={cardTitle}>Sources</div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 mt-3 text-sm whitespace-nowrap">
            <span className="text-emerald-300 font-semibold">{data.counts.pass ?? 0} OK</span>
            <span className="text-amber-300 font-semibold">{data.counts.warn ?? 0} warn</span>
            <span className="text-rose-300 font-semibold">{data.counts.fail ?? 0} failing</span>
          </div>
          <div className="text-[11px] text-gray-500 mt-2">
            {data.sources.length} checked
            {data.counts.unknown ? `, ${data.counts.unknown} without data yet` : ''}
          </div>
        </div>
        <div className={`${card} p-4`}>
          <div className={cardTitle}>HomeOrch sampler</div>
          <div className={`text-3xl font-bold mt-2 ${scoreColor(data.homeorch_uptime_24h === null ? null : data.homeorch_uptime_24h * 100)}`}>
            {fmtCoverage(data.homeorch_uptime_24h)}
          </div>
          <div className="text-[11px] text-gray-500 mt-1">of the last 24 h with data collected</div>
        </div>
        <div className={`${card} p-4`}>
          <div className={cardTitle}>Anomalies now</div>
          <div className={`text-3xl font-bold mt-2 ${data.anomalies.length ? 'text-amber-300' : 'text-gray-200'}`}>
            {data.anomalies.length}
          </div>
          <div className="text-[11px] text-gray-500 mt-1">compared with the usual for this hour of the week</div>
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-5">
        <div className={`${card} lg:col-span-3`}>
          <div className="p-4 border-b border-dark-700 flex items-center justify-between">
            <span className={cardTitle}>Needs attention</span>
            <span className="text-[11px] text-gray-500">
              {data.generated_at ? `checked ${agoTs(data.generated_at)}` : ''}
            </span>
          </div>
          {attention.length === 0 ? (
            <div className="p-6 text-sm text-gray-400 flex items-center gap-2">
              <CircleCheck className="w-4 h-4 text-emerald-400" /> Everything looks complete and believable.
            </div>
          ) : (
            <div className="divide-y divide-dark-700">
              {attention.slice(0, 10).map((s) => {
                const Icon = KIND_ICON[s.kind];
                const main = s.issues.find((i) => i.kind !== 'gap') ?? s.issues[0];
                return (
                  <button
                    key={s.id}
                    onClick={() => onOpen(s.id)}
                    className="w-full text-left p-3 px-4 flex items-start gap-3 hover:bg-dark-700/40"
                  >
                    <Icon className="w-4 h-4 mt-0.5 text-gray-400 flex-shrink-0" />
                    <div className="min-w-0 flex-1">
                      <div className="text-sm text-white flex items-center gap-2 flex-wrap">
                        <span className="font-semibold">{s.name}</span>
                        <span className="text-[11px] text-gray-500">{KIND_LABEL[s.kind]}</span>
                      </div>
                      {main && <div className="text-xs text-gray-400 mt-0.5">{main.message}</div>}
                      {s.issues.length > 1 && (
                        <div className="text-[11px] text-gray-500 mt-0.5">+{s.issues.length - 1} more</div>
                      )}
                    </div>
                    <StatusBadge status={s.status} />
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className={`${card} lg:col-span-2`}>
          <div className="p-4 border-b border-dark-700">
            <span className={cardTitle}>Anomalies</span>
          </div>
          <div className="px-4 py-2 divide-y divide-dark-700">
            {data.anomalies.length === 0 ? (
              <div className="py-4 text-sm text-gray-400">
                Nothing unusual right now. Baselines need about a week of data before anomalies are flagged.
              </div>
            ) : (
              data.anomalies.map((a) => <AnomalyRow key={`${a.source_id}|${a.metric}`} a={a} />)
            )}
          </div>
        </div>
      </div>

      <DigestCard digest={data.latest_digest} onDigest={onDigest} />
    </div>
  );
};

const DigestCard: React.FC<{ digest: Digest | null; onDigest: (d: Digest) => void }> = ({ digest, onDigest }) => {
  const [busy, setBusy] = useState<'build' | 'send' | null>(null);
  const [showFacts, setShowFacts] = useState(false);
  const [history, setHistory] = useState<Digest[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const build = async (send: boolean) => {
    setBusy(send ? 'send' : 'build');
    setError(null);
    try {
      onDigest(await api.createDigest(send));
      setHistory(null);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className={card}>
      <div className="p-4 border-b border-dark-700 flex items-center justify-between gap-2 flex-wrap">
        <div className="flex items-center gap-2">
          <Sparkles className="w-4 h-4 text-gray-400" />
          <span className={cardTitle}>Weekly digest</span>
          {digest && <span className="text-[11px] text-gray-500">{new Date(digest.created_at).toLocaleString()}</span>}
        </div>
        <div className="flex items-center gap-2">
          <button className={btnNeutral} onClick={() => build(false)} disabled={busy !== null}>
            {busy === 'build' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />} Build now
          </button>
          <button className={btnPrimary} onClick={() => build(true)} disabled={busy !== null}>
            {busy === 'send' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3.5 h-3.5" />} Build and send
          </button>
        </div>
      </div>
      <div className="p-4 space-y-3">
        {error && <div className="text-xs text-rose-300">{error}</div>}
        {!digest ? (
          <p className="text-sm text-gray-400">
            The first digest arrives on the schedule set in Settings, once HomeOrch has a day of data. You can also build one now.
          </p>
        ) : (
          <>
            <p className="text-sm text-gray-200 leading-relaxed">{digest.summary}</p>
            <div className="text-[11px] text-gray-500 flex flex-wrap gap-x-3">
              <span>{digest.model ? `Written by ${digest.model}` : 'Built-in summary (no model set)'}</span>
              {digest.sent && <span>· sent to Home Assistant</span>}
              {digest.llm_error && <span className="text-amber-300">· model failed: {digest.llm_error}</span>}
            </div>
            <button
              className="text-[11px] text-gray-400 hover:text-gray-200 flex items-center gap-1"
              onClick={() => setShowFacts((v) => !v)}
            >
              {showFacts ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />} The facts behind it (
              {digest.facts.length})
            </button>
            {showFacts && (
              <ul className="list-disc pl-5 text-xs text-gray-400 space-y-1">
                {digest.facts.map((f, i) => (
                  <li key={i}>{f}</li>
                ))}
              </ul>
            )}
          </>
        )}
        <button
          className="text-[11px] text-gray-400 hover:text-gray-200 flex items-center gap-1"
          onClick={async () => setHistory(history ? null : await api.getDigests(12))}
        >
          {history ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />} Past digests
        </button>
        {history && (
          <div className="divide-y divide-dark-700 border border-dark-700 rounded-xl">
            {history.length === 0 && <div className="p-3 text-xs text-gray-500">None yet.</div>}
            {history.map((d) => (
              <div key={d.id} className="p-3 text-xs">
                <div className="text-gray-500 mb-1">
                  {new Date(d.period_start * 1000).toLocaleDateString()} – {new Date(d.period_end * 1000).toLocaleDateString()}
                  {d.score !== null && <span className={`ml-2 font-semibold ${scoreColor(d.score)}`}>{d.score}/100</span>}
                </div>
                <div className="text-gray-300">{d.summary}</div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Sources
// ---------------------------------------------------------------------------

const SourcesView: React.FC<{ data: DataHealthOverview; selected: string | null; onSelect: (id: string | null) => void }> = ({
  data,
  selected,
  onSelect,
}) => {
  const [kind, setKind] = useState<SourceKind | 'all'>('all');
  const [problemsOnly, setProblemsOnly] = useState(false);
  const rows = data.sources.filter(
    (s) => (kind === 'all' || s.kind === kind) && (!problemsOnly || s.status === 'warn' || s.status === 'fail')
  );
  const current = data.sources.find((s) => s.id === selected) ?? null;
  const detailRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (selected) detailRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }, [selected]);

  return (
    <div className="space-y-6">
      <div className={card}>
        <div className="p-4 border-b border-dark-700 flex items-center justify-between gap-2 flex-wrap">
          <div className="flex items-center gap-1.5 flex-wrap">
            {(['all', 'node', 'sensor', 'container', 'backup'] as const).map((k) => (
              <button
                key={k}
                onClick={() => setKind(k)}
                aria-pressed={kind === k}
                className={`px-2.5 py-1 rounded-full text-[11px] border ${
                  kind === k ? 'bg-cyan-500/15 border-cyan-500/40 text-cyan-300' : 'border-dark-600 text-gray-400 hover:text-gray-200'
                }`}
              >
                {k === 'all' ? 'All' : `${KIND_LABEL[k]}s`}
              </button>
            ))}
          </div>
          <label className="flex items-center gap-2 text-xs text-gray-400">
            <input type="checkbox" checked={problemsOnly} onChange={(e) => setProblemsOnly(e.target.checked)} /> Problems only
          </label>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="text-gray-500 text-left">
              <tr className="border-b border-dark-700">
                <th className="px-4 py-2 font-medium">Source</th>
                <th className="px-3 py-2 font-medium">Status</th>
                <th className="px-3 py-2 font-medium text-right">24 h</th>
                <th className="px-3 py-2 font-medium text-right hidden md:table-cell">7 d</th>
                <th className="px-3 py-2 font-medium text-right hidden md:table-cell">30 d</th>
                <th className="px-3 py-2 font-medium hidden sm:table-cell">Last seen</th>
                <th className="px-3 py-2 font-medium text-right hidden sm:table-cell">Latest</th>
                <th className="px-4 py-2 font-medium hidden lg:table-cell">Issue</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-dark-700">
              {rows.map((s) => {
                const Icon = KIND_ICON[s.kind];
                const main = s.issues.find((i) => i.kind !== 'gap') ?? s.issues[0];
                return (
                  <tr
                    key={s.id}
                    onClick={() => onSelect(s.id === selected ? null : s.id)}
                    className={`cursor-pointer ${s.id === selected ? 'bg-cyan-500/5' : 'hover:bg-dark-700/40'}`}
                  >
                    <td className="px-4 py-2.5">
                      <div className="flex items-center gap-2 text-gray-200">
                        <Icon className="w-3.5 h-3.5 text-gray-500 flex-shrink-0" />
                        <span className="font-medium truncate max-w-[16rem]">{s.name}</span>
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <StatusBadge status={s.status} />
                    </td>
                    <td className="px-3 py-2.5 text-right text-gray-300 tabular-nums">{fmtCoverage(s.coverage_24h)}</td>
                    <td className="px-3 py-2.5 text-right text-gray-400 tabular-nums hidden md:table-cell">{fmtCoverage(s.coverage_7d)}</td>
                    <td className="px-3 py-2.5 text-right text-gray-400 tabular-nums hidden md:table-cell">{fmtCoverage(s.coverage_30d)}</td>
                    <td className="px-3 py-2.5 text-gray-400 hidden sm:table-cell">{agoTs(s.last_seen)}</td>
                    <td className="px-3 py-2.5 text-right text-gray-300 tabular-nums hidden sm:table-cell whitespace-nowrap">
                      {s.last_value !== null ? `${fmtNum(s.last_value)} ${s.unit}` : s.last_state ?? '—'}
                    </td>
                    <td className="px-4 py-2.5 text-gray-400 hidden lg:table-cell truncate max-w-[22rem]">{main?.message ?? ''}</td>
                  </tr>
                );
              })}
              {rows.length === 0 && (
                <tr>
                  <td colSpan={8} className="px-4 py-6 text-center text-gray-500">
                    Nothing to show.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        <div className="px-4 py-2 border-t border-dark-700 text-[11px] text-gray-500">
          Coverage is the share of minutes HomeOrch was sampling in which the source gave a usable value.
        </div>
      </div>

      <div ref={detailRef}>{current && <SourceDetail source={current} />}</div>
    </div>
  );
};

const SourceDetail: React.FC<{ source: SourceHealth }> = ({ source }) => {
  const [range, setRange] = useState<SeriesRange>('24h');
  const [series, setSeries] = useState<SourceSeries | null>(null);
  const [error, setError] = useState<string | null>(null);
  const charted = source.kind !== 'backup' && source.id !== 'homeorch:sampler';

  useEffect(() => {
    if (!charted) return;
    let cancelled = false;
    setSeries(null);
    setError(null);
    api
      .getDataHealthSeries(source.id, range)
      .then((s) => !cancelled && setSeries(s))
      .catch((err) => !cancelled && setError(err.message));
    return () => {
      cancelled = true;
    };
  }, [source.id, range, charted]);

  const [now] = useState(() => Math.floor(Date.now() / 1000));
  const rangeSeconds = { '24h': 86400, '7d': 7 * 86400, '30d': 30 * 86400 }[range];
  const units = series ? Array.from(new Set(series.lines.map((l) => l.unit))) : [];

  return (
    <div className={card}>
      <div className="p-4 border-b border-dark-700 flex items-center justify-between gap-2 flex-wrap">
        <div className="flex items-center gap-2">
          <span className="text-sm font-semibold text-white">{source.name}</span>
          <StatusBadge status={source.status} />
          {source.score !== null && <span className={`text-xs ${scoreColor(source.score)}`}>score {source.score}</span>}
        </div>
        {charted && (
          <div className="flex rounded-lg border border-dark-600 overflow-hidden text-xs" role="group" aria-label="Chart range">
            {(['24h', '7d', '30d'] as SeriesRange[]).map((r) => (
              <button
                key={r}
                onClick={() => setRange(r)}
                aria-pressed={range === r}
                className={`px-3 py-1 ${range === r ? 'bg-cyan-500/15 text-cyan-300' : 'bg-dark-900 text-gray-400 hover:text-gray-200'}`}
              >
                {r}
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="p-4 grid gap-6 lg:grid-cols-3">
        <div className="lg:col-span-2 space-y-4">
          {charted && (
            <>
              {error && <div className="text-xs text-rose-300">{error}</div>}
              {!series && !error && (
                <div className="h-44 flex items-center justify-center text-cyan-400">
                  <Loader2 className="w-5 h-5 animate-spin" />
                </div>
              )}
              {series && (
                <>
                  <LineChart
                    ts={series.ts}
                    bucketSeconds={series.bucket_seconds}
                    height={180}
                    series={series.lines.map((l, i) => ({ label: l.label, color: SERIES[i % SERIES.length], values: l.values }))}
                    yMax={units.length === 1 && units[0] === '%' ? 100 : undefined}
                    format={(v) => `${fmtNum(v)}${units.length === 1 ? (units[0] === '%' ? '%' : ` ${units[0]}`) : ''}`}
                  />
                  {series.lines.length > 1 && (
                    <Legend items={series.lines.map((l, i) => ({ label: `${l.label} (${l.unit})`, color: SERIES[i % SERIES.length] }))} />
                  )}
                </>
              )}
            </>
          )}
          {range !== '30d' || !charted ? (
            <div>
              <div className="text-[11px] text-gray-500 mb-1.5">Gaps, last {charted ? range : '7d'}</div>
              <GapStrip
                start={now - (charted ? rangeSeconds : 7 * 86400)}
                end={now}
                gaps={source.gaps}
              />
            </div>
          ) : (
            <div className="text-[11px] text-gray-500">Gap details are kept for the last 7 days.</div>
          )}
          {series && series.anomalies.length > 0 && (
            <div>
              <div className="text-[11px] text-gray-500 mb-1">Anomalies in this range</div>
              <div className="divide-y divide-dark-700">
                {series.anomalies.map((a, i) => (
                  <AnomalyRow key={i} a={a} />
                ))}
              </div>
            </div>
          )}
        </div>
        <div className="space-y-4">
          <div>
            <div className="text-[11px] text-gray-500 mb-1.5">Issues</div>
            {source.issues.length === 0 ? (
              <div className="text-xs text-gray-400 flex items-center gap-1.5">
                <CircleCheck className="w-3.5 h-3.5 text-emerald-400" /> None
              </div>
            ) : (
              <ul className="space-y-2">
                {source.issues.map((i, idx) => (
                  <li key={idx} className="text-xs flex items-start gap-2">
                    {i.severity === 'fail' ? (
                      <CircleAlert className="w-3.5 h-3.5 text-rose-300 mt-0.5 flex-shrink-0" />
                    ) : (
                      <TriangleAlert className="w-3.5 h-3.5 text-amber-300 mt-0.5 flex-shrink-0" />
                    )}
                    <span className="text-gray-300">{i.message}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
          {source.gaps.length > 0 && (
            <div>
              <div className="text-[11px] text-gray-500 mb-1.5">Recent gaps</div>
              <ul className="space-y-1 text-xs text-gray-400">
                {source.gaps.slice(0, 8).map((g, i) => (
                  <li key={i} className="flex items-center gap-2">
                    <span className="w-2 h-2 rounded-sm flex-shrink-0" style={{ background: GAP_STYLE[g.cause].color }} />
                    {when(g.start)} · {duration(g.end - g.start)} · {GAP_STYLE[g.cause].label}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Trends
// ---------------------------------------------------------------------------

const TrendsView: React.FC = () => {
  const [data, setData] = useState<DataHealthTrends | null>(null);
  const [showAll, setShowAll] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.getDataHealthTrends().then(setData).catch((err) => setError(err.message));
  }, []);

  if (error) return <div className="text-xs text-rose-300">{error}</div>;
  if (!data) {
    return (
      <div className="flex items-center justify-center py-16 text-cyan-400">
        <Loader2 className="w-6 h-6 animate-spin" />
      </div>
    );
  }
  const disks = data.trends.filter((t) => t.metric === 'disk');
  const others = data.trends.filter((t) => t.metric !== 'disk');
  const allComparisons = data.comparisons
    .filter((c) => (c.this_week ?? 0) !== 0 || (c.last_week ?? 0) !== 0)
    .sort((a, b) => Math.abs(b.change_percent ?? 0) - Math.abs(a.change_percent ?? 0));
  const comparisons = showAll ? allComparisons : allComparisons.slice(0, 12);

  return (
    <div className="space-y-6">
      <div>
        <div className={`${cardTitle} mb-3 flex items-center gap-2`}>
          <HardDrive className="w-3.5 h-3.5" /> Disk forecasts
        </div>
        {disks.length === 0 ? (
          <div className={`${card} p-4 text-sm text-gray-400`}>No disk history yet.</div>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {disks.map((t) => (
              <DiskCard key={t.source_id} t={t} />
            ))}
          </div>
        )}
      </div>

      <div className={card}>
        <div className="p-4 border-b border-dark-700">
          <span className={cardTitle}>This week vs last week</span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="text-gray-500 text-left">
              <tr className="border-b border-dark-700">
                <th className="px-4 py-2 font-medium">Source</th>
                <th className="px-3 py-2 font-medium">Measure</th>
                <th className="px-3 py-2 font-medium text-right">Last week</th>
                <th className="px-3 py-2 font-medium text-right">This week</th>
                <th className="px-4 py-2 font-medium text-right">Change</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-dark-700">
              {comparisons.map((c) => {
                const ch = c.change_percent;
                const Icon = ch === null || Math.abs(ch) < 5 ? Minus : ch > 0 ? TrendingUp : TrendingDown;
                return (
                  <tr key={`${c.source_id}|${c.metric}`}>
                    <td className="px-4 py-2 text-gray-200">{c.source_name}</td>
                    <td className="px-3 py-2 text-gray-400">{c.label}</td>
                    <td className="px-3 py-2 text-right text-gray-400 tabular-nums">
                      {fmtNum(c.last_week)} {c.unit}
                    </td>
                    <td className="px-3 py-2 text-right text-gray-200 tabular-nums">
                      {fmtNum(c.this_week)} {c.unit}
                    </td>
                    <td className="px-4 py-2 text-right tabular-nums">
                      <span className={`inline-flex items-center gap-1 ${ch === null || Math.abs(ch) < 5 ? 'text-gray-500' : 'text-gray-200'}`}>
                        <Icon className="w-3.5 h-3.5" />{' '}
                        {ch === null ? '—' : Math.abs(ch) < 0.5 ? '0%' : `${ch > 0 ? '+' : ''}${ch.toFixed(0)}%`}
                      </span>
                    </td>
                  </tr>
                );
              })}
              {comparisons.length === 0 && (
                <tr>
                  <td colSpan={5} className="px-4 py-6 text-center text-gray-500">
                    Comparisons appear once there are two weeks of data.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {allComparisons.length > 12 && (
          <div className="px-4 py-2 border-t border-dark-700">
            <button className="text-[11px] text-gray-400 hover:text-gray-200" onClick={() => setShowAll((v) => !v)}>
              {showAll ? 'Show the biggest changes only' : `Show all ${allComparisons.length}`}
            </button>
          </div>
        )}
      </div>

      {others.length > 0 && (
        <div className={card}>
          <div className="p-4 border-b border-dark-700">
            <span className={cardTitle}>Long-term trends</span>
          </div>
          <div className="divide-y divide-dark-700">
            {others.map((t) => (
              <div key={`${t.source_id}|${t.metric}`} className="px-4 py-3 flex items-center gap-4">
                <div className="min-w-0 flex-1">
                  <div className="text-sm text-gray-200">{t.source_name}</div>
                  <div className="text-[11px] text-gray-500">{t.label}</div>
                </div>
                <MiniLine values={t.points.map((p) => p[1])} color={SERIES[1]} />
                <div className="w-36 text-right text-xs">
                  <div className="text-gray-200">
                    {fmtNum(t.current)} {t.unit}
                  </div>
                  <div className="text-gray-500">
                    {t.slope_per_day === null
                      ? '—'
                      : `${t.slope_per_day >= 0 ? '+' : ''}${fmtNum(t.slope_per_day * 7, 2)} ${t.unit} / week`}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};

const DiskCard: React.FC<{ t: Trend }> = ({ t }) => {
  const pct = t.current !== null && t.limit ? (100 * t.current) / t.limit : null;
  const urgent = t.days_to_limit !== null && t.days_to_limit <= 30;
  const growing = t.days_to_limit !== null && t.days_to_limit <= 365;
  return (
    <div className={`${card} p-4`}>
      <div className="flex items-center justify-between">
        <div className="text-sm font-semibold text-white truncate">{t.source_name}</div>
        <div className="text-xs text-gray-400">{pct === null ? '' : `${pct.toFixed(0)}% used`}</div>
      </div>
      <div className="mt-3 flex items-end justify-between gap-3">
        <div>
          <div className={`text-2xl font-bold ${urgent ? 'text-rose-300' : 'text-gray-100'}`}>
            {t.days_to_limit === null
              ? 'Stable'
              : t.days_to_limit === 0
                ? 'Full'
                : t.days_to_limit > 365
                  ? 'Over a year'
                  : `${Math.round(t.days_to_limit)} days`}
          </div>
          <div className="text-[11px] text-gray-500">
            {t.days_to_limit === null ? 'not growing' : growing ? 'until full at this rate' : 'growing slowly'}
          </div>
        </div>
        <MiniLine values={t.points.map((p) => p[1])} limit={t.limit} color={urgent ? '#e5484d' : SERIES[0]} />
      </div>
      <div className="text-[11px] text-gray-500 mt-2">
        {fmtNum(t.current)} of {fmtNum(t.limit)} GB
        {t.slope_per_day !== null && ` · ${t.slope_per_day >= 0 ? '+' : ''}${fmtNum(t.slope_per_day, 2)} GB/day`}
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Settings
// ---------------------------------------------------------------------------

function defaultsFor(e: HAEntityOption): TrackedSensor {
  const climate = ['°C', '°F', '%'].includes(e.unit);
  return {
    entity_id: e.entity_id,
    label: '',
    unit: e.unit,
    min_value: null,
    max_value: null,
    stale_minutes: climate ? 30 : 120,
    stuck_hours: climate ? 6 : null,
  };
}

const numOrNull = (v: string) => (v.trim() === '' ? null : Number(v));

const SettingsView: React.FC<{ onSaved: () => void }> = ({ onSaved }) => {
  const [cfg, setCfg] = useState<DataHealthSettings | null>(null);
  const [entities, setEntities] = useState<HAEntityOption[] | null>(null);
  const [entityError, setEntityError] = useState<string | null>(null);
  const [endpoints, setEndpoints] = useState<LLMEndpoint[]>([]);
  const [query, setQuery] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    api.getDataHealthSettings().then(setCfg).catch((err) => setMessage({ ok: false, text: err.message }));
    api.getHAEntityOptions().then(setEntities).catch((err) => setEntityError(err.message));
    api.getLLMEndpoints().then(setEndpoints).catch(() => undefined);
  }, []);

  const byId = useMemo(() => new Map((entities ?? []).map((e) => [e.entity_id, e])), [entities]);
  const matches = useMemo(() => {
    if (!entities || !cfg) return [];
    const tracked = new Set(cfg.sensors.map((s) => s.entity_id));
    const q = query.trim().toLowerCase();
    return entities
      .filter((e) => !tracked.has(e.entity_id) && (!q || e.name.toLowerCase().includes(q) || e.entity_id.includes(q)))
      .slice(0, 12);
  }, [entities, cfg, query]);

  if (!cfg) {
    return message ? (
      <div className="text-xs text-rose-300">{message.text}</div>
    ) : (
      <div className="flex items-center justify-center py-16 text-cyan-400">
        <Loader2 className="w-6 h-6 animate-spin" />
      </div>
    );
  }

  const setSensor = (idx: number, patch: Partial<TrackedSensor>) =>
    setCfg({ ...cfg, sensors: cfg.sensors.map((s, i) => (i === idx ? { ...s, ...patch } : s)) });

  const save = async () => {
    setSaving(true);
    setMessage(null);
    try {
      const saved = await api.saveDataHealthSettings({ ...cfg, llm: { ...cfg.llm, api_key: apiKey ? apiKey : null } });
      setCfg(saved);
      setApiKey('');
      setMessage({ ok: true, text: 'Saved. The checks run again now.' });
      onSaved();
    } catch (err: any) {
      setMessage({ ok: false, text: err.message });
    } finally {
      setSaving(false);
    }
  };

  const removeKey = async () => {
    const saved = await api.saveDataHealthSettings({ ...cfg, llm: { ...cfg.llm, api_key: '' } });
    setCfg(saved);
  };

  return (
    <div className="space-y-6">
      <div className={card}>
        <div className="p-4 border-b border-dark-700">
          <span className={cardTitle}>Tracked Home Assistant sensors</span>
          <p className="text-xs text-gray-500 mt-1">
            Sampled every minute and checked for gaps, stale or stuck values, readings out of range, spikes and duplicates.
          </p>
        </div>
        <div className="p-4 space-y-4">
          {cfg.sensors.length === 0 && <div className="text-xs text-gray-500">None yet. Add some below.</div>}
          {cfg.sensors.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="text-gray-500 text-left">
                  <tr>
                    <th className="py-1.5 pr-3 font-medium">Sensor</th>
                    <th className="py-1.5 pr-3 font-medium">Label</th>
                    <th className="py-1.5 pr-3 font-medium">Min</th>
                    <th className="py-1.5 pr-3 font-medium">Max</th>
                    <th className="py-1.5 pr-3 font-medium" title="No report from HA for this long counts as stale">
                      Stale after (min)
                    </th>
                    <th className="py-1.5 pr-3 font-medium" title="Value unchanged for this long counts as stuck; empty = don't check">
                      Stuck after (h)
                    </th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {cfg.sensors.map((s, idx) => {
                    const e = byId.get(s.entity_id);
                    return (
                      <tr key={s.entity_id} className="align-top">
                        <td className="py-1.5 pr-3">
                          <div className="text-gray-200">{e?.name ?? s.entity_id}</div>
                          <div className="text-[11px] text-gray-500">
                            {s.entity_id}
                            {e && ` · ${e.state}${e.unit && !Number.isNaN(Number(e.state)) ? ` ${e.unit}` : ''}`}
                          </div>
                        </td>
                        <td className="py-1.5 pr-3">
                          <input
                            className={`${inputCls} w-36`}
                            value={s.label}
                            placeholder={e?.name ?? ''}
                            onChange={(ev) => setSensor(idx, { label: ev.target.value })}
                          />
                        </td>
                        <td className="py-1.5 pr-3">
                          <input
                            type="number"
                            className={`${inputCls} w-20`}
                            value={s.min_value ?? ''}
                            placeholder={e?.unit === '%' ? '0' : e?.unit === '°C' ? '-30' : ''}
                            onChange={(ev) => setSensor(idx, { min_value: numOrNull(ev.target.value) })}
                          />
                        </td>
                        <td className="py-1.5 pr-3">
                          <input
                            type="number"
                            className={`${inputCls} w-20`}
                            value={s.max_value ?? ''}
                            placeholder={e?.unit === '%' ? '100' : e?.unit === '°C' ? '60' : ''}
                            onChange={(ev) => setSensor(idx, { max_value: numOrNull(ev.target.value) })}
                          />
                        </td>
                        <td className="py-1.5 pr-3">
                          <input
                            type="number"
                            min={1}
                            className={`${inputCls} w-20`}
                            value={s.stale_minutes}
                            onChange={(ev) => setSensor(idx, { stale_minutes: Number(ev.target.value) })}
                          />
                        </td>
                        <td className="py-1.5 pr-3">
                          <input
                            type="number"
                            min={1}
                            className={`${inputCls} w-20`}
                            value={s.stuck_hours ?? ''}
                            onChange={(ev) => setSensor(idx, { stuck_hours: numOrNull(ev.target.value) })}
                          />
                        </td>
                        <td className="py-1.5">
                          <button
                            className="p-1.5 rounded-lg text-gray-500 hover:text-rose-300 hover:bg-rose-500/10"
                            title="Stop tracking"
                            aria-label={`Stop tracking ${s.entity_id}`}
                            onClick={() => setCfg({ ...cfg, sensors: cfg.sensors.filter((_, i) => i !== idx) })}
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          <div className="border-t border-dark-700 pt-4">
            {entityError ? (
              <div className="text-xs text-amber-300">{entityError}</div>
            ) : !entities ? (
              <div className="text-xs text-gray-500 flex items-center gap-2">
                <Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading Home Assistant entities…
              </div>
            ) : (
              <>
                <div className="relative max-w-md">
                  <Search className="w-3.5 h-3.5 text-gray-500 absolute left-2.5 top-1/2 -translate-y-1/2" />
                  <input
                    className={`${inputCls} w-full pl-8`}
                    placeholder="Search sensors to add (temperature, dota, ps5…)"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                  />
                </div>
                <div className="mt-2 grid gap-1 sm:grid-cols-2">
                  {matches.map((e) => (
                    <button
                      key={e.entity_id}
                      onClick={() => setCfg({ ...cfg, sensors: [...cfg.sensors, defaultsFor(e)] })}
                      className="text-left px-3 py-2 rounded-lg border border-dark-700 hover:border-cyan-500/40 hover:bg-dark-700/40 flex items-center gap-2"
                    >
                      <Plus className="w-3.5 h-3.5 text-cyan-400 flex-shrink-0" />
                      <span className="min-w-0">
                        <span className="block text-xs text-gray-200 truncate">{e.name}</span>
                        <span className="block text-[11px] text-gray-500 truncate">
                          {e.entity_id} · {e.state}
                          {e.unit ? ` ${e.unit}` : ''}
                        </span>
                      </span>
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>
      </div>

      <div className={card}>
        <div className="p-4 border-b border-dark-700">
          <span className={cardTitle}>Weekly digest</span>
        </div>
        <div className="p-4 grid gap-4 md:grid-cols-2 text-xs text-gray-300">
          <div className="space-y-3">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={cfg.digest_enabled} onChange={(e) => setCfg({ ...cfg, digest_enabled: e.target.checked })} />
              Build a digest every week
            </label>
            <label className="flex items-center gap-2 flex-wrap">
              On
              <select
                className={inputCls}
                value={cfg.digest_weekday}
                onChange={(e) => setCfg({ ...cfg, digest_weekday: Number(e.target.value) })}
              >
                {WEEKDAYS.map((d, i) => (
                  <option key={d} value={i}>
                    {d}
                  </option>
                ))}
              </select>
              at
              <select className={inputCls} value={cfg.digest_hour} onChange={(e) => setCfg({ ...cfg, digest_hour: Number(e.target.value) })}>
                {Array.from({ length: 24 }, (_, h) => (
                  <option key={h} value={h}>
                    {String(h).padStart(2, '0')}:00
                  </option>
                ))}
              </select>
              <span className="text-gray-500">(HomeOrch's time zone, TZ)</span>
            </label>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={cfg.digest_notify} onChange={(e) => setCfg({ ...cfg, digest_notify: e.target.checked })} />
              Send it to Home Assistant
            </label>
            <label className="block">
              <span className="text-gray-400">Notify service (empty = HA notification bell)</span>
              <input
                className={`${inputCls} w-full mt-1`}
                placeholder="notify.mobile_app_your_phone"
                value={cfg.digest_notify_service}
                onChange={(e) => setCfg({ ...cfg, digest_notify_service: e.target.value.trim() })}
              />
            </label>
          </div>
          <div className="space-y-3">
            <label className="block">
              <span className="text-gray-400">Model that writes the summary</span>
              <select
                className={`${inputCls} w-full mt-1`}
                value={cfg.llm.kind}
                onChange={(e) => setCfg({ ...cfg, llm: { ...cfg.llm, kind: e.target.value as DataHealthSettings['llm']['kind'] } })}
              >
                <option value="none">None (built-in summary)</option>
                <option value="endpoint">A local LLM HomeOrch runs</option>
                <option value="openai_compatible">OpenRouter, OpenAI or another OpenAI-compatible API</option>
              </select>
            </label>
            {cfg.llm.kind === 'endpoint' && (
              <label className="block">
                <span className="text-gray-400">LLM server</span>
                <select
                  className={`${inputCls} w-full mt-1`}
                  value={cfg.llm.service_id ?? ''}
                  onChange={(e) => setCfg({ ...cfg, llm: { ...cfg.llm, service_id: e.target.value || null } })}
                >
                  <option value="">Pick one…</option>
                  {endpoints.map((ep) => (
                    <option key={ep.service_id} value={ep.service_id}>
                      {ep.service_name} on {ep.node_name}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {cfg.llm.kind === 'openai_compatible' && (
              <>
                <label className="block">
                  <span className="text-gray-400">API base URL</span>
                  <input
                    className={`${inputCls} w-full mt-1`}
                    placeholder="https://openrouter.ai/api/v1"
                    value={cfg.llm.base_url}
                    onChange={(e) => setCfg({ ...cfg, llm: { ...cfg.llm, base_url: e.target.value.trim() } })}
                  />
                </label>
                <label className="block">
                  <span className="text-gray-400">API key</span>
                  <div className="flex items-center gap-2 mt-1">
                    <input
                      type="password"
                      autoComplete="off"
                      className={`${inputCls} flex-1`}
                      placeholder={cfg.has_api_key ? 'Saved (leave empty to keep)' : 'sk-…'}
                      value={apiKey}
                      onChange={(e) => setApiKey(e.target.value)}
                    />
                    {cfg.has_api_key && (
                      <button className={btnNeutral} onClick={removeKey}>
                        Remove
                      </button>
                    )}
                  </div>
                </label>
              </>
            )}
            {cfg.llm.kind !== 'none' && (
              <label className="block">
                <span className="text-gray-400">Model</span>
                <input
                  className={`${inputCls} w-full mt-1`}
                  placeholder={cfg.llm.kind === 'endpoint' ? 'llama3.2:3b' : 'openai/gpt-4o-mini'}
                  value={cfg.llm.model}
                  onChange={(e) => setCfg({ ...cfg, llm: { ...cfg.llm, model: e.target.value } })}
                />
              </label>
            )}
            <p className="text-[11px] text-gray-500">
              Only the digest's facts (names, numbers, issue text) are sent to the model. Without a model, or if it fails, the
              built-in summary is used.
            </p>
          </div>
        </div>
      </div>

      <div className="flex items-center gap-3">
        <button className={btnPrimary} onClick={save} disabled={saving}>
          {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />} Save settings
        </button>
        {message && <span className={`text-xs ${message.ok ? 'text-emerald-300' : 'text-rose-300'}`}>{message.text}</span>}
        <span className="text-[11px] text-gray-500 ml-auto">Alert thresholds for Data Health live in Analytics &gt; Alerts &gt; Settings.</span>
      </div>
    </div>
  );
};
