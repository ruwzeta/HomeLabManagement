import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  BarChart3,
  RefreshCw,
  AlertTriangle,
  CheckCircle2,
  BellRing,
  Save,
  Loader2,
  AlertCircle,
  ScrollText,
  ChevronDown,
  ChevronRight,
  WifiOff,
  HardDrive,
  RotateCcw,
  SignalZero,
  TrendingUp,
  Activity,
  Archive,
} from 'lucide-react';
import { api } from '../api';
import type {
  AlertEvent,
  AlertSettings,
  ContainerMetricSeries,
  InsightsSummary,
  MetricRange,
  Node,
  NodeMetricSeries,
} from '../types';
import { LineChart, Legend, StackedBars, Sparkline } from './charts';
import { SERIES, formatBytesRate } from './chartColors';

const REFRESH_MS = 60000;
const RANGES: { id: MetricRange; label: string; days: number }[] = [
  { id: '1h', label: '1 hour', days: 1 },
  { id: '24h', label: '24 hours', days: 1 },
  { id: '7d', label: '7 days', days: 7 },
  { id: '30d', label: '30 days', days: 30 },
];

const card = 'rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden';
const cardTitle = 'text-xs font-semibold tracking-wider uppercase text-gray-400';
const btn =
  'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
const btnPrimary = `${btn} bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20`;
const inputCls =
  'px-3 py-1.5 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200 focus:outline-none focus:border-cyan-500';

const pct = (v: number) => `${Math.round(v)}%`;
const fmtPct = (v: number | null | undefined) => (v === null || v === undefined ? '—' : `${v.toFixed(v < 10 ? 1 : 0)}%`);
const fmtMb = (v: number) => (v >= 1024 ? `${(v / 1024).toFixed(1)} GB` : `${Math.round(v)} MB`);

function ago(iso: string): string {
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  if (mins < 48 * 60) return `${Math.round(mins / 60)} h ago`;
  return `${Math.round(mins / 1440)} days ago`;
}

const ALERT_ICON = {
  offline: WifiOff,
  disk: HardDrive,
  restarts: RotateCcw,
  stale: SignalZero,
  forecast: TrendingUp,
  anomaly: Activity,
  backup: Archive,
  service: Activity,
};

export const Analytics: React.FC<{
  nodes: Node[];
  onOpenLogs?: (nodeId: string, container: string) => void;
  onAlertCount?: (count: number) => void;
}> = ({ nodes, onOpenLogs, onAlertCount }) => {
  const [range, setRange] = useState<MetricRange>('24h');
  const [nodeId, setNodeId] = useState(nodes[0]?.id || '');
  const [summary, setSummary] = useState<InsightsSummary | null>(null);
  const [history, setHistory] = useState<NodeMetricSeries | null>(null);
  const [containers, setContainers] = useState<ContainerMetricSeries[]>([]);
  const [focus, setFocus] = useState<string | null>(null);
  const [alerts, setAlerts] = useState<AlertEvent[]>([]);
  const [settings, setSettings] = useState<AlertSettings | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [showResolved, setShowResolved] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const days = RANGES.find((r) => r.id === range)!.days;
  // Each refresh takes a number; a response that arrives after a newer refresh started
  // (another node or range picked meanwhile) is dropped.
  const generation = useRef(0);

  const refresh = useCallback(async () => {
    const mine = ++generation.current;
    setError(null);
    try {
      const [s, a, h, c] = await Promise.all([
        api.getInsightsSummary(days),
        api.getAlerts(100),
        nodeId ? api.getNodeHistory(nodeId, range) : Promise.resolve(null),
        nodeId ? api.getContainerHistory(nodeId, range, 15) : Promise.resolve([]),
      ]);
      if (mine !== generation.current) return;
      setSummary(s);
      setAlerts(a);
      setHistory(h);
      setContainers(c);
      onAlertCount?.(a.filter((x) => !x.resolved_at).length);
    } catch (err: any) {
      if (mine === generation.current) setError(err.message || 'Failed to load analytics');
    } finally {
      if (mine === generation.current) setLoading(false);
    }
  }, [days, nodeId, range, onAlertCount]);

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, REFRESH_MS);
    return () => clearInterval(timer);
  }, [refresh]);

  useEffect(() => {
    api.getAlertSettings().then(setSettings).catch(() => undefined);
  }, []);

  useEffect(() => {
    // Until the new node's data arrives, show nothing rather than the previous node's.
    setFocus(null);
    setHistory(null);
    setContainers([]);
  }, [nodeId]);

  const saveSettings = async () => {
    if (!settings) return;
    setSaving(true);
    try {
      setSettings(await api.saveAlertSettings(settings));
      setShowSettings(false);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const openAlerts = alerts.filter((a) => !a.resolved_at);
  const resolved = alerts.filter((a) => a.resolved_at);
  const nodeName = (id: string) => nodes.find((n) => n.id === id)?.name || id;

  const points = history?.points || [];
  const ts = points.map((p) => p.ts);
  const bucket = history?.bucket_seconds || 60;
  const hasGpu = points.some((p) => p.gpu_percent !== null);
  const memPct = points.map((p) => (p.mem_used_mb !== null && p.mem_total_mb ? (100 * p.mem_used_mb) / p.mem_total_mb : null));
  const diskPct = points.map((p) => (p.disk_used_gb !== null && p.disk_total_gb ? (100 * p.disk_used_gb) / p.disk_total_gb : null));
  const lastMem = [...points].reverse().find((p) => p.mem_total_mb);
  const lastDisk = [...points].reverse().find((p) => p.disk_total_gb);

  const focused = useMemo(() => containers.find((c) => c.name === focus) || null, [containers, focus]);

  const activity = summary
    ? [
        { label: 'Deploys', s: summary.deploys },
        { label: 'Update installs', s: summary.update_installs },
        { label: 'Update checks', s: summary.update_checks },
        { label: 'ML runs', s: summary.ml_runs },
        { label: 'Jobs', s: summary.jobs },
      ]
    : [];

  const activitySeries = summary
    ? [
        { label: 'Deploys', color: SERIES[0], values: summary.daily.map((d) => d.deploys) },
        { label: 'OS updates', color: SERIES[1], values: summary.daily.map((d) => d.updates) },
        { label: 'ML runs', color: SERIES[2], values: summary.daily.map((d) => d.ml_runs) },
        { label: 'Jobs', color: SERIES[3], values: summary.daily.map((d) => d.jobs) },
      ]
    : [];

  if (loading && !summary) {
    return (
      <div className="flex items-center justify-center py-24 text-cyan-400">
        <Loader2 className="w-8 h-8 animate-spin" />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white flex items-center gap-2">
            <BarChart3 className="w-5 h-5 text-cyan-400" /> Analytics
          </h2>
          <p className="text-sm text-gray-400 mt-1">
            Sampled every minute while HomeOrch runs. Raw samples are kept 7 days, hourly averages 90 days.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex rounded-lg border border-dark-600 overflow-hidden text-xs" role="group" aria-label="Time range">
            {RANGES.map((r) => (
              <button
                key={r.id}
                onClick={() => setRange(r.id)}
                aria-pressed={range === r.id}
                className={`px-3 py-1.5 ${range === r.id ? 'bg-cyan-500/15 text-cyan-300' : 'bg-dark-900 text-gray-400 hover:text-gray-200'}`}
              >
                {r.id}
              </button>
            ))}
          </div>
          <button className={btnNeutral} onClick={refresh} title="Refresh">
            <RefreshCw className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-center gap-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0" /> {error}
        </div>
      )}
      {summary && !summary.sampling && (
        <div className="p-3 rounded-xl bg-amber-950/40 border border-amber-800 text-amber-200 text-xs">
          Metric sampling is off (HOMEORCH_METRICS_SAMPLER=false), so no new history or alerts are collected.
        </div>
      )}

      {/* Alerts */}
      <div className={card}>
        <div className="flex items-center justify-between p-4 border-b border-dark-700">
          <div className="flex items-center gap-2">
            <BellRing className="w-4 h-4 text-gray-400" />
            <span className={cardTitle}>Alerts</span>
            {settings && !settings.enabled && <span className="text-[11px] text-amber-300">(turned off)</span>}
          </div>
          <button className={btnNeutral} onClick={() => setShowSettings((v) => !v)}>
            {showSettings ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />} Settings
          </button>
        </div>

        {showSettings && settings && (
          <div className="p-4 border-b border-dark-700 grid gap-3 sm:grid-cols-2 lg:grid-cols-3 text-xs text-gray-300">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={settings.enabled} onChange={(e) => setSettings({ ...settings, enabled: e.target.checked })} />
              Alerts on
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={settings.notify_home_assistant}
                onChange={(e) => setSettings({ ...settings, notify_home_assistant: e.target.checked })}
              />
              Send to Home Assistant as notifications
            </label>
            <span />
            <label className="flex items-center gap-2">
              Node offline for
              <input
                type="number"
                min={1}
                max={1440}
                className={`${inputCls} w-20`}
                value={settings.offline_minutes}
                onChange={(e) => setSettings({ ...settings, offline_minutes: Number(e.target.value) })}
              />
              min
            </label>
            <label className="flex items-center gap-2">
              Disk at least
              <input
                type="number"
                min={50}
                max={100}
                className={`${inputCls} w-20`}
                value={settings.disk_percent}
                onChange={(e) => setSettings({ ...settings, disk_percent: Number(e.target.value) })}
              />
              % full
            </label>
            <label className="flex items-center gap-2 flex-wrap">
              Container restarts
              <input
                type="number"
                min={1}
                max={100}
                className={`${inputCls} w-16`}
                value={settings.restart_count}
                onChange={(e) => setSettings({ ...settings, restart_count: Number(e.target.value) })}
              />
              times in
              <input
                type="number"
                min={5}
                max={1440}
                className={`${inputCls} w-16`}
                value={settings.restart_window_minutes}
                onChange={(e) => setSettings({ ...settings, restart_window_minutes: Number(e.target.value) })}
              />
              min
            </label>
            <div className="sm:col-span-2 lg:col-span-3 pt-2 mt-1 border-t border-dark-700 text-[11px] uppercase tracking-wider text-gray-500">
              Data Health
            </div>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={settings.stale_sensors}
                onChange={(e) => setSettings({ ...settings, stale_sensors: e.target.checked })}
              />
              Tracked sensor stale or unavailable
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={settings.backup_overdue}
                onChange={(e) => setSettings({ ...settings, backup_overdue: e.target.checked })}
              />
              Backup overdue
            </label>
            <label className="flex items-center gap-2">
              Disk forecast full within
              <input
                type="number"
                min={0}
                max={365}
                className={`${inputCls} w-16`}
                value={settings.disk_forecast_days}
                onChange={(e) => setSettings({ ...settings, disk_forecast_days: Number(e.target.value) })}
              />
              days (0 = off)
            </label>
            <label className="flex items-center gap-2 flex-wrap">
              <input
                type="checkbox"
                checked={settings.anomalies}
                onChange={(e) => setSettings({ ...settings, anomalies: e.target.checked })}
              />
              Anomaly lasting
              <input
                type="number"
                min={5}
                max={1440}
                className={`${inputCls} w-16`}
                value={settings.anomaly_minutes}
                onChange={(e) => setSettings({ ...settings, anomaly_minutes: Number(e.target.value) })}
              />
              min
            </label>
            <div className="sm:col-span-2 lg:col-span-3 pt-2 mt-1 border-t border-dark-700 text-[11px] uppercase tracking-wider text-gray-500">
              Service Hub
            </div>
            <label className="flex items-center gap-2 flex-wrap">
              <input
                type="checkbox"
                checked={settings.service_down ?? true}
                onChange={(e) => setSettings({ ...settings, service_down: e.target.checked })}
              />
              Service check failing for
              <input
                type="number"
                min={1}
                max={1440}
                className={`${inputCls} w-16`}
                value={settings.service_down_minutes ?? 5}
                onChange={(e) => setSettings({ ...settings, service_down_minutes: Number(e.target.value) })}
              />
              min
            </label>
            <div className="sm:col-span-2 lg:col-span-3">
              <button className={btnPrimary} onClick={saveSettings} disabled={saving}>
                {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />} Save
              </button>
            </div>
          </div>
        )}

        <div className="divide-y divide-dark-700">
          {!openAlerts.length && (
            <div className="p-4 flex items-center gap-2 text-xs text-emerald-300">
              <CheckCircle2 className="w-4 h-4" /> No open alerts
            </div>
          )}
          {openAlerts.map((a) => {
            const Icon = ALERT_ICON[a.kind];
            return (
              <div key={a.id} className="p-4 flex items-start gap-3">
                <span className="mt-0.5 p-1.5 rounded-lg bg-rose-500/15 text-rose-300">
                  <Icon className="w-4 h-4" />
                </span>
                <div className="flex-1 min-w-0">
                  <div className="text-sm font-semibold text-white flex items-center gap-2 flex-wrap">
                    <AlertTriangle className="w-3.5 h-3.5 text-rose-300" /> {a.title}
                    <span className="text-[11px] font-normal text-gray-500">since {ago(a.started_at)}</span>
                    {a.notified && <span className="text-[11px] font-normal text-gray-500">· sent to Home Assistant</span>}
                  </div>
                  <p className="text-xs text-gray-400 mt-0.5">{a.message}</p>
                </div>
                {a.kind === 'restarts' && onOpenLogs && (
                  <button className={btnNeutral} onClick={() => onOpenLogs(a.node_id, a.key.split(':').slice(2).join(':'))}>
                    <ScrollText className="w-3.5 h-3.5" /> Logs
                  </button>
                )}
              </div>
            );
          })}
          {resolved.length > 0 && (
            <div className="p-3">
              <button
                className="text-[11px] text-gray-400 hover:text-gray-200 flex items-center gap-1"
                onClick={() => setShowResolved((v) => !v)}
              >
                {showResolved ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
                {resolved.length} resolved
              </button>
              {showResolved && (
                <ul className="mt-2 space-y-1 text-[11px] text-gray-400">
                  {resolved.map((a) => (
                    <li key={a.id} className="flex items-center gap-2">
                      <CheckCircle2 className="w-3 h-3 text-emerald-400 flex-shrink-0" />
                      <span className="text-gray-300">{a.title}</span>
                      <span>
                        {ago(a.started_at)}, resolved {ago(a.resolved_at!)}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Fleet table */}
      {summary && (
        <div className={card}>
          <div className="p-4 border-b border-dark-700">
            <span className={cardTitle}>Fleet, last {days === 1 ? '24 hours' : `${days} days`}</span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-gray-500 text-left">
                <tr>
                  <th className="px-4 py-2 font-medium">Node</th>
                  <th className="px-4 py-2 font-medium">Now</th>
                  <th className="px-4 py-2 font-medium text-right">Uptime</th>
                  <th className="px-4 py-2 font-medium text-right">Avg CPU</th>
                  <th className="px-4 py-2 font-medium text-right">Peak CPU</th>
                  <th className="px-4 py-2 font-medium text-right">Avg memory</th>
                  <th className="px-4 py-2 font-medium text-right">Disk</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-dark-700">
                {summary.nodes.map((n) => (
                  <tr
                    key={n.node_id}
                    onClick={() => setNodeId(n.node_id)}
                    className={`cursor-pointer ${n.node_id === nodeId ? 'bg-cyan-500/5' : 'hover:bg-dark-700/40'}`}
                  >
                    <td className="px-4 py-2 text-gray-200 font-medium">{n.node_name}</td>
                    <td className="px-4 py-2">
                      {n.online === null ? (
                        <span className="text-gray-500">No samples</span>
                      ) : n.online ? (
                        <span className="flex items-center gap-1 text-emerald-300">
                          <CheckCircle2 className="w-3.5 h-3.5" /> Online
                        </span>
                      ) : (
                        <span className="flex items-center gap-1 text-rose-300">
                          <WifiOff className="w-3.5 h-3.5" /> Offline
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-2 text-right text-gray-300">{fmtPct(n.uptime_percent)}</td>
                    <td className="px-4 py-2 text-right text-gray-300">{fmtPct(n.avg_cpu_percent)}</td>
                    <td className="px-4 py-2 text-right text-gray-300">{fmtPct(n.peak_cpu_percent)}</td>
                    <td className="px-4 py-2 text-right text-gray-300">{fmtPct(n.avg_mem_percent)}</td>
                    <td
                      className={`px-4 py-2 text-right ${
                        settings && n.disk_percent !== null && n.disk_percent >= settings.disk_percent ? 'text-rose-300 font-semibold' : 'text-gray-300'
                      }`}
                    >
                      {fmtPct(n.disk_percent)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Node charts */}
      <div className="flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2 text-xs text-gray-400">
          Node
          <select className={inputCls} value={nodeId} onChange={(e) => setNodeId(e.target.value)}>
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {n.name}
              </option>
            ))}
          </select>
        </label>
        <span className="text-[11px] text-gray-500">
          {RANGES.find((r) => r.id === range)!.label}, {bucket >= 3600 ? `${bucket / 3600}-hour` : bucket >= 120 ? `${bucket / 60}-minute` : '1-minute'} averages
        </span>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <ChartCard title="CPU">
          <LineChart ts={ts} bucketSeconds={bucket} yMax={100} format={pct} series={[{ label: 'CPU', color: SERIES[0], values: points.map((p) => p.cpu_percent) }]} />
        </ChartCard>
        <ChartCard title="Memory" note={lastMem ? `of ${fmtMb(lastMem.mem_total_mb!)}` : undefined}>
          <LineChart ts={ts} bucketSeconds={bucket} yMax={100} format={pct} series={[{ label: 'Memory used', color: SERIES[0], values: memPct }]} />
        </ChartCard>
        <ChartCard title="Network" legend={[{ label: 'Received', color: SERIES[0] }, { label: 'Sent', color: SERIES[1] }]}>
          <LineChart
            ts={ts}
            bucketSeconds={bucket}
            format={formatBytesRate}
            series={[
              { label: 'Received', color: SERIES[0], values: points.map((p) => p.net_rx_bps) },
              { label: 'Sent', color: SERIES[1], values: points.map((p) => p.net_tx_bps) },
            ]}
          />
        </ChartCard>
        <ChartCard title="Disk" note={lastDisk ? `of ${lastDisk.disk_total_gb!.toFixed(0)} GB` : undefined}>
          <LineChart ts={ts} bucketSeconds={bucket} yMax={100} format={pct} series={[{ label: 'Disk used', color: SERIES[0], values: diskPct }]} />
        </ChartCard>
        {hasGpu && (
          <>
            <ChartCard title="GPU utilisation">
              <LineChart ts={ts} bucketSeconds={bucket} yMax={100} format={pct} series={[{ label: 'GPU', color: SERIES[0], values: points.map((p) => p.gpu_percent) }]} />
            </ChartCard>
            <ChartCard title="GPU temperature">
              <LineChart
                ts={ts}
                bucketSeconds={bucket}
                format={(v) => `${Math.round(v)}°C`}
                series={[{ label: 'Hottest GPU', color: SERIES[0], values: points.map((p) => p.gpu_temp_c) }]}
              />
            </ChartCard>
          </>
        )}
      </div>

      {/* Containers */}
      <div className={card}>
        <div className="p-4 border-b border-dark-700 flex items-center justify-between">
          <span className={cardTitle}>Busiest containers on {nodeName(nodeId)}</span>
          <span className="text-[11px] text-gray-500">Click a row for its charts</span>
        </div>
        {!containers.length ? (
          <div className="p-4 text-xs text-gray-500">No container samples in this range yet.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-gray-500 text-left">
                <tr>
                  <th className="px-4 py-2 font-medium">Container</th>
                  <th className="px-4 py-2 font-medium">CPU trend</th>
                  <th className="px-4 py-2 font-medium text-right">Avg CPU</th>
                  <th className="px-4 py-2 font-medium text-right">Avg memory</th>
                  <th className="px-4 py-2 font-medium text-right">Restarts</th>
                  <th className="px-4 py-2" />
                </tr>
              </thead>
              <tbody className="divide-y divide-dark-700">
                {containers.map((c) => (
                  <tr
                    key={c.name}
                    onClick={() => setFocus(focus === c.name ? null : c.name)}
                    className={`cursor-pointer ${focus === c.name ? 'bg-cyan-500/5' : 'hover:bg-dark-700/40'}`}
                  >
                    <td className="px-4 py-2 font-mono text-gray-200">{c.name}</td>
                    <td className="px-4 py-1">
                      <Sparkline values={c.points.map((p) => p.cpu_percent)} />
                    </td>
                    <td className="px-4 py-2 text-right text-gray-300">{fmtPct(c.avg_cpu_percent)}</td>
                    <td className="px-4 py-2 text-right text-gray-300">{c.avg_mem_mb === null ? '—' : fmtMb(c.avg_mem_mb)}</td>
                    <td className={`px-4 py-2 text-right ${c.restarts ? 'text-amber-300 font-semibold' : 'text-gray-400'}`}>{c.restarts}</td>
                    <td className="px-4 py-2 text-right">
                      {onOpenLogs && (
                        <button
                          className="text-gray-400 hover:text-white p-1 rounded hover:bg-dark-700"
                          title="Open logs"
                          onClick={(e) => {
                            e.stopPropagation();
                            onOpenLogs(nodeId, c.name);
                          }}
                        >
                          <ScrollText className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {focused && (
          <div className="p-4 border-t border-dark-700 grid gap-4 md:grid-cols-2">
            <div>
              <div className="text-[11px] text-gray-400 mb-1">{focused.name}: CPU (100% = one core)</div>
              <LineChart
                ts={focused.points.map((p) => p.ts)}
                bucketSeconds={bucket}
                format={pct}
                series={[{ label: 'CPU', color: SERIES[0], values: focused.points.map((p) => p.cpu_percent) }]}
              />
            </div>
            <div>
              <div className="text-[11px] text-gray-400 mb-1">{focused.name}: memory</div>
              <LineChart
                ts={focused.points.map((p) => p.ts)}
                bucketSeconds={bucket}
                format={fmtMb}
                series={[{ label: 'Memory', color: SERIES[0], values: focused.points.map((p) => p.mem_mb) }]}
              />
            </div>
          </div>
        )}
      </div>

      {/* Activity */}
      {summary && (
        <div className={card}>
          <div className="p-4 border-b border-dark-700">
            <span className={cardTitle}>Activity, last {days === 1 ? '24 hours' : `${days} days`}</span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-px bg-dark-700">
            {activity.map(({ label, s }) => (
              <div key={label} className="bg-dark-800 p-4">
                <div className="text-[11px] text-gray-400">{label}</div>
                <div className="text-2xl font-bold text-white mt-1">{s.total}</div>
                <div className="text-[11px] mt-1 flex flex-wrap gap-x-2">
                  <span className={s.failed ? 'text-rose-300' : 'text-gray-500'}>{s.failed} failed</span>
                  {s.avg_minutes !== null && <span className="text-gray-500">avg {s.avg_minutes < 1 ? '<1' : Math.round(s.avg_minutes)} min</span>}
                </div>
              </div>
            ))}
          </div>
          {days > 1 && (
            <div className="p-4 border-t border-dark-700 space-y-2">
              <Legend items={activitySeries.map((s) => ({ label: s.label, color: s.color }))} />
              <StackedBars labels={summary.daily.map((d) => d.day)} series={activitySeries} />
            </div>
          )}
        </div>
      )}
    </div>
  );
};

const ChartCard: React.FC<{
  title: string;
  note?: string;
  legend?: { label: string; color: string }[];
  children: React.ReactNode;
}> = ({ title, note, legend, children }) => (
  <div className={`${card} p-4`}>
    <div className="flex items-center justify-between gap-2 mb-2">
      <div className="flex items-baseline gap-2">
        <span className={cardTitle}>{title}</span>
        {note && <span className="text-[11px] text-gray-500">{note}</span>}
      </div>
      {legend && <Legend items={legend} />}
    </div>
    {children}
  </div>
);
