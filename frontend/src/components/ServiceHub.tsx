import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  AlertCircle,
  Archive,
  Check,
  ExternalLink,
  KeyRound,
  Loader2,
  PackageSearch,
  Play,
  RefreshCw,
  RotateCw,
  ScrollText,
  Search,
  Unlink,
  X,
} from 'lucide-react';
import { api } from '../api';
import type {
  BackupTarget,
  ConnectorAction,
  ServiceHealthStatus as HealthStatus,
  ServiceHubItem,
  ServiceHubView,
  UnmanagedContainer,
  WidgetValue,
} from '../types';

const REFRESH_MS = 30000;

const card = 'rounded-2xl bg-dark-800 border border-dark-700';
const btn =
  'flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
const btnPrimary = `${btn} bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20`;
const inputCls =
  'w-full px-3 py-1.5 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200 focus:outline-none focus:border-cyan-500';
const pill = 'text-[10px] px-1.5 py-0.5 rounded-full border';

const STATUS: Record<HealthStatus, { label: string; dot: string; text: string }> = {
  up: { label: 'Up', dot: 'bg-emerald-400', text: 'text-emerald-300' },
  down: { label: 'Down', dot: 'bg-rose-500', text: 'text-rose-300' },
  stopped: { label: 'Stopped', dot: 'bg-rose-500', text: 'text-rose-300' },
  missing: { label: 'Not running', dot: 'bg-gray-500', text: 'text-gray-400' },
  unknown: { label: 'Not checked', dot: 'bg-amber-400', text: 'text-amber-300' },
};

const PROBLEM: HealthStatus[] = ['down', 'stopped'];

const ago = (iso?: string | null) => {
  if (!iso) return '';
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 90) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
};

interface Props {
  onOpenLogs: (nodeId: string, container: string) => void;
  onDataChanged: () => void;
  onProblemCount?: (n: number) => void;
}

export const ServiceHub: React.FC<Props> = ({ onOpenLogs, onDataChanged, onProblemCount }) => {
  const [view, setView] = useState<ServiceHubView | null>(null);
  const [loading, setLoading] = useState(false);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [problemsOnly, setProblemsOnly] = useState(false);
  const [showAdopt, setShowAdopt] = useState(false);
  const [targets, setTargets] = useState<BackupTarget[] | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const v = await api.getServiceHub();
      setView(v);
      onProblemCount?.(v.items.filter((i) => PROBLEM.includes(i.health.status)).length);
    } catch (err: any) {
      setError(err.message || 'Failed to load Service Hub');
    } finally {
      setLoading(false);
    }
  }, [onProblemCount]);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, REFRESH_MS);
    return () => clearInterval(t);
  }, [refresh]);

  useEffect(() => {
    api
      .getBackups()
      .then((o) => setTargets(o.targets))
      .catch(() => setTargets([]));
  }, []);

  const checkNow = async () => {
    setChecking(true);
    setError(null);
    try {
      const v = await api.checkServicesNow();
      setView(v);
      onProblemCount?.(v.items.filter((i) => PROBLEM.includes(i.health.status)).length);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setChecking(false);
    }
  };

  const changed = async (message?: string) => {
    if (message) setNotice(message);
    await refresh();
    onDataChanged();
  };

  const items = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (view?.items || []).filter(
      (i) =>
        (!problemsOnly || PROBLEM.includes(i.health.status)) &&
        (!q || `${i.name} ${i.node_name} ${i.category} ${i.container || ''}`.toLowerCase().includes(q)),
    );
  }, [view, query, problemsOnly]);

  const counts = view?.counts || {};
  const problems = (counts.down || 0) + (counts.stopped || 0);

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-3">
            <Activity className="w-6 h-6 text-cyan-400" />
            Service Hub
          </h1>
          <p className="text-sm text-gray-400 mt-1">
            Every service HomeOrch follows: whether it answers, its key numbers, quick actions, and whether its data is
            backed up.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button onClick={() => setShowAdopt((v) => !v)} className={btnNeutral}>
            <PackageSearch className="w-3.5 h-3.5" /> Find containers
          </button>
          <button onClick={checkNow} disabled={checking} className={btnPrimary}>
            {checking ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />} Check now
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-start gap-2">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span className="flex-1">{error}</span>
          <button onClick={() => setError(null)} aria-label="Dismiss">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}
      {notice && (
        <div className="p-3 rounded-xl bg-emerald-950/30 border border-emerald-800/60 text-emerald-300 text-xs flex items-start gap-2">
          <Check className="w-4 h-4 shrink-0" />
          <span className="flex-1">{notice}</span>
          <button onClick={() => setNotice(null)} aria-label="Dismiss">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {showAdopt && <AdoptPanel onClose={() => setShowAdopt(false)} onAdopted={changed} />}

      <div className="flex flex-col sm:flex-row sm:items-center gap-3">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {(['up', 'down', 'stopped', 'missing', 'unknown'] as HealthStatus[])
            .filter((s) => counts[s])
            .map((s) => (
              <span key={s} className="flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-dark-800 border border-dark-700">
                <span className={`w-2 h-2 rounded-full ${STATUS[s].dot}`} />
                <span className="text-gray-300">
                  {counts[s]} {STATUS[s].label.toLowerCase()}
                </span>
              </span>
            ))}
          {view && !view.checks_enabled && (
            <span className="text-amber-300">Background checks are off (HOMEORCH_CONNECTOR_CHECKS).</span>
          )}
        </div>
        <div className="flex items-center gap-2 sm:ml-auto">
          <label className="flex items-center gap-1.5 text-xs text-gray-400 whitespace-nowrap">
            <input type="checkbox" checked={problemsOnly} onChange={(e) => setProblemsOnly(e.target.checked)} />
            Problems only{problems ? ` (${problems})` : ''}
          </label>
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-gray-500 absolute left-2.5 top-2" />
            <input
              className={`${inputCls} pl-8 w-48`}
              placeholder="Filter services"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
        </div>
      </div>

      {!view && loading && (
        <div className="flex items-center gap-2 text-sm text-gray-400">
          <Loader2 className="w-4 h-4 animate-spin" /> Loading services...
        </div>
      )}

      {view && view.items.length === 0 && (
        <div className={`${card} p-8 text-center text-sm text-gray-400`}>
          No services yet. Place services on nodes in the Smart Planner, adopt containers you already run with{' '}
          <span className="text-gray-200">Find containers</span>, or save a Home Assistant URL and token.
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        {items.map((item) => (
          <ServiceCard
            key={item.id}
            item={item}
            targets={targets}
            onOpenLogs={onOpenLogs}
            onChanged={changed}
            onError={setError}
          />
        ))}
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// One service
// ---------------------------------------------------------------------------

const ServiceCard: React.FC<{
  item: ServiceHubItem;
  targets: BackupTarget[] | null;
  onOpenLogs: (nodeId: string, container: string) => void;
  onChanged: (message?: string) => Promise<void>;
  onError: (message: string) => void;
}> = ({ item, targets, onOpenLogs, onChanged, onError }) => {
  const [widgets, setWidgets] = useState<WidgetValue[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [key, setKey] = useState('');
  const [showBackup, setShowBackup] = useState(false);
  const st = STATUS[item.health.status];
  const up = item.health.status === 'up';
  const canRead = item.credential !== 'missing';

  const loadWidgets = useCallback(() => {
    if (!item.widgets.length || !up || !canRead) return;
    api
      .getServiceWidgets(item.id)
      .then(setWidgets)
      .catch((err) => setWidgets(item.widgets.map((label) => ({ label, text: '', error: err.message }))));
  }, [item.id, item.widgets, up, canRead]);

  useEffect(() => {
    loadWidgets();
  }, [loadWidgets]);

  const run = async (id: string, fn: () => Promise<{ message?: string }>, confirmText?: string) => {
    if (confirmText && !confirm(confirmText)) return;
    setBusy(id);
    try {
      await onChanged((await fn()).message);
      loadWidgets();
    } catch (err: any) {
      onError(`${item.name}: ${err.message}`);
    } finally {
      setBusy(null);
    }
  };

  const action = (a: ConnectorAction) =>
    run(a.id, () => api.runServiceAction(item.id, a.id), a.confirm ? `${a.label} in ${item.name}?` : undefined);

  const widgetError = widgets?.find((w) => w.error)?.error;

  return (
    <div className={`${card} p-4 flex flex-col gap-3`}>
      <div className="flex items-start gap-3">
        <span className={`mt-1.5 w-2.5 h-2.5 rounded-full shrink-0 ${st.dot}`} title={st.label} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="font-semibold text-white truncate">{item.name}</span>
            <span className={`${pill} border-dark-600 text-gray-400`}>{item.category}</span>
            {item.adopted && <span className={`${pill} border-violet-500/40 text-violet-300`}>adopted</span>}
            {item.kind === 'external' && <span className={`${pill} border-sky-500/40 text-sky-300`}>outside HomeOrch</span>}
          </div>
          <div className="text-[11px] text-gray-500 truncate">
            {item.node_name ? `${item.node_name} · ${item.container}` : item.web_url}
          </div>
        </div>
        <div className={`text-xs font-medium ${st.text} text-right`}>
          {st.label}
          {item.health.latency_ms != null && up && (
            <div className="text-[10px] text-gray-500 font-normal">{Math.round(item.health.latency_ms)} ms</div>
          )}
        </div>
      </div>

      <div className="text-[11px] text-gray-400 space-y-0.5">
        <div>
          {item.health.detail || item.check}
          {item.health.since && item.health.status !== 'unknown' && (
            <span className="text-gray-500"> · since {ago(item.health.since)}</span>
          )}
        </div>
        <div className="text-gray-500 flex flex-wrap gap-x-3">
          <span>Check: {item.check}</span>
          {item.uptime_24h != null && <span>Uptime 24 h: {item.uptime_24h.toFixed(item.uptime_24h === 100 ? 0 : 1)}%</span>}
          {item.cpu_percent != null && <span>CPU {item.cpu_percent.toFixed(0)}%</span>}
          {item.mem_mb != null && <span>RAM {item.mem_mb >= 1024 ? `${(item.mem_mb / 1024).toFixed(1)} GB` : `${item.mem_mb.toFixed(0)} MB`}</span>}
        </div>
      </div>

      {item.widgets.length > 0 && up && canRead && (
        <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-2 lg:grid-cols-4 gap-2">
          {(widgets || item.widgets.map((label) => ({ label, text: '' } as WidgetValue))).map((w) => (
            <div key={w.label} className="rounded-lg bg-dark-900 border border-dark-700 px-2 py-1.5" title={w.error || undefined}>
              <div className="text-sm font-semibold text-gray-100 tabular-nums">
                {w.error ? '–' : widgets ? w.text : <Loader2 className="w-3.5 h-3.5 animate-spin text-gray-500" />}
              </div>
              <div className="text-[10px] text-gray-500 truncate">{w.label}</div>
            </div>
          ))}
        </div>
      )}
      {widgetError && <div className="text-[11px] text-amber-300">{widgetError}</div>}

      {item.credential === 'missing' && (
        <div className="rounded-lg bg-amber-500/5 border border-amber-500/20 p-2.5 space-y-2">
          <div className="text-[11px] text-amber-200 flex items-start gap-1.5">
            <KeyRound className="w-3.5 h-3.5 shrink-0 mt-px" />
            <span>{item.credential_help || 'This service needs a key before HomeOrch can read its numbers.'}</span>
          </div>
          {item.credential_kind === 'paste' && (
            <div className="flex gap-2">
              <input
                type="password"
                className={inputCls}
                placeholder="Key"
                value={key}
                onChange={(e) => setKey(e.target.value)}
                autoComplete="off"
              />
              <button
                className={btnPrimary}
                disabled={!key.trim() || busy === 'key'}
                onClick={() =>
                  run('key', async () => {
                    const res = await api.saveServiceCredential(item.id, key.trim());
                    setKey('');
                    return res;
                  })
                }
              >
                Save
              </button>
            </div>
          )}
        </div>
      )}

      {item.backup && (
        <div className="text-[11px] flex items-center gap-2 flex-wrap">
          <Archive className="w-3.5 h-3.5 text-gray-500" />
          {item.backup.covered_by.length ? (
            <span className="text-emerald-300">Backed up by {item.backup.covered_by.join(', ')}</span>
          ) : (
            <>
              <span className="text-amber-300">Not backed up</span>
              <button className="text-cyan-300 hover:underline" onClick={() => setShowBackup((v) => !v)}>
                {showBackup ? 'Cancel' : 'Set up a backup'}
              </button>
            </>
          )}
        </div>
      )}
      {showBackup && item.backup && item.node_id && (
        <BackupForm
          item={item}
          targets={targets}
          onDone={async (message) => {
            setShowBackup(false);
            await onChanged(message);
          }}
          onError={onError}
        />
      )}

      <div className="flex flex-wrap gap-1.5 mt-auto pt-1">
        {item.web_url && (
          <a href={item.web_url} target="_blank" rel="noreferrer" className={btnPrimary}>
            <ExternalLink className="w-3.5 h-3.5" /> Open
          </a>
        )}
        {item.node_id && item.container && (
          <button className={btnNeutral} onClick={() => onOpenLogs(item.node_id!, item.container!)}>
            <ScrollText className="w-3.5 h-3.5" /> Logs
          </button>
        )}
        {item.can_restart && item.health.status !== 'missing' && (
          <button
            className={btnNeutral}
            disabled={busy === 'restart'}
            onClick={() => run('restart', () => api.runServiceAction(item.id, 'restart'), `Restart ${item.name}?`)}
          >
            {busy === 'restart' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RotateCw className="w-3.5 h-3.5" />} Restart
          </button>
        )}
        {up &&
          canRead &&
          item.actions.map((a) => (
            <button key={a.id} className={btnNeutral} disabled={busy === a.id} onClick={() => action(a)}>
              {busy === a.id ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />} {a.label}
            </button>
          ))}
        {item.adopted && (
          <button
            className={btnNeutral}
            disabled={busy === 'release'}
            title="HomeOrch stops following this container. The container keeps running."
            onClick={() =>
              run('release', () => api.releaseService(item.id), `Stop following ${item.container}? The container keeps running.`)
            }
          >
            <Unlink className="w-3.5 h-3.5" /> Stop following
          </button>
        )}
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// A backup job for one service
// ---------------------------------------------------------------------------

const BackupForm: React.FC<{
  item: ServiceHubItem;
  targets: BackupTarget[] | null;
  onDone: (message: string) => Promise<void>;
  onError: (message: string) => void;
}> = ({ item, targets, onDone, onError }) => {
  const [picked, setTargetId] = useState('');
  const [nightly, setNightly] = useState(true);
  const [saving, setSaving] = useState(false);
  const backup = item.backup!;
  const targetId = picked || targets?.[0]?.id || '';

  if (targets && !targets.length) {
    return (
      <div className="text-[11px] text-gray-400 rounded-lg bg-dark-900 border border-dark-700 p-2.5">
        Add a backup repository in the Backups tab first, then come back here.
      </div>
    );
  }

  const save = async () => {
    setSaving(true);
    try {
      await api.createBackupJob({
        name: `${item.name} data`,
        node_id: item.node_id!,
        target_id: targetId,
        sources: [
          ...backup.paths.map((value) => ({ kind: 'path' as const, value })),
          ...backup.volumes.map((value) => ({ kind: 'volume' as const, value })),
        ],
        excludes: [],
        stop_containers: backup.stop && item.container ? [item.container] : [],
        schedule: { enabled: nightly, days: ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'], time: '03:00' },
        retention: { keep_last: 0, keep_daily: 7, keep_weekly: 4, keep_monthly: 6, keep_yearly: 0, prune: true },
      });
      await onDone(`Created the backup job "${item.name} data". Edit it any time in the Backups tab.`);
    } catch (err: any) {
      onError(`${item.name}: ${err.message}`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="rounded-lg bg-dark-900 border border-dark-700 p-2.5 space-y-2 text-[11px] text-gray-300">
      <div>
        Backs up{' '}
        <span className="font-mono text-gray-200">{[...backup.paths, ...backup.volumes.map((v) => `volume ${v}`)].join(', ')}</span>
        {backup.stop && ' with the container stopped while it copies'}.
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <select className={`${inputCls} w-auto`} value={targetId} onChange={(e) => setTargetId(e.target.value)}>
          {(targets || []).map((t) => (
            <option key={t.id} value={t.id}>
              {t.name}
            </option>
          ))}
        </select>
        <label className="flex items-center gap-1.5">
          <input type="checkbox" checked={nightly} onChange={(e) => setNightly(e.target.checked)} />
          Every night at 3 AM
        </label>
        <button className={btnPrimary} disabled={!targetId || saving} onClick={save}>
          {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Archive className="w-3.5 h-3.5" />} Create job
        </button>
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Containers HomeOrch doesn't know yet
// ---------------------------------------------------------------------------

const AdoptPanel: React.FC<{ onClose: () => void; onAdopted: (message?: string) => Promise<void> }> = ({
  onClose,
  onAdopted,
}) => {
  const [containers, setContainers] = useState<UnmanagedContainer[] | null>(null);
  const [unreachable, setUnreachable] = useState<string[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const res = await api.getUnmanagedContainers();
      setContainers(res.containers);
      setUnreachable(res.unreachable);
    } catch (err: any) {
      setError(err.message);
      setContainers([]);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const adopt = async (c: UnmanagedContainer, asService: string | null) => {
    const key = `${c.node_id}/${c.name}`;
    setBusy(key);
    setError(null);
    try {
      const res = await api.adoptContainer({ node_id: c.node_id, container: c.name, service_id: asService });
      await onAdopted(res.message);
      await load();
    } catch (err: any) {
      setError(`${c.name}: ${err.message}`);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className={`${card} overflow-hidden`}>
      <div className="px-5 py-3 border-b border-dark-700 flex items-center justify-between gap-3">
        <div>
          <div className="text-xs font-semibold tracking-wider uppercase text-gray-400">Running outside HomeOrch</div>
          <div className="text-[11px] text-gray-500 mt-0.5">
            Adopted containers are checked and shown here, and the planner counts their ports. HomeOrch never redeploys
            or removes them.
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button className={btnNeutral} onClick={load} aria-label="Look again">
            <RefreshCw className="w-3.5 h-3.5" />
          </button>
          <button className={btnNeutral} onClick={onClose} aria-label="Close">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>
      <div className="p-4 space-y-2">
        {error && <div className="text-xs text-rose-300">{error}</div>}
        {unreachable.length > 0 && <div className="text-[11px] text-amber-300">Couldn't look on {unreachable.join('; ')}.</div>}
        {!containers && (
          <div className="flex items-center gap-2 text-xs text-gray-400">
            <Loader2 className="w-3.5 h-3.5 animate-spin" /> Looking at every node...
          </div>
        )}
        {containers && containers.length === 0 && !error && (
          <div className="text-xs text-gray-400">Every running container on your nodes is already part of HomeOrch.</div>
        )}
        {containers?.map((c) => {
          const key = `${c.node_id}/${c.name}`;
          const canMatch = c.match_id && !c.match_taken;
          return (
            <div key={key} className="flex flex-col sm:flex-row sm:items-center gap-2 p-3 rounded-xl bg-dark-900 border border-dark-700">
              <div className="min-w-0 flex-1">
                <div className="text-sm text-gray-100 font-medium truncate">
                  {c.name} <span className="text-[11px] text-gray-500 font-normal">on {c.node_name}</span>
                </div>
                <div className="text-[11px] text-gray-500 truncate font-mono">{c.image}</div>
                {c.ports && <div className="text-[11px] text-gray-500 truncate">{c.ports}</div>}
                {c.match_taken && <div className="text-[11px] text-amber-300">{c.match_taken}</div>}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {canMatch && (
                  <button className={btnPrimary} disabled={busy === key} onClick={() => adopt(c, c.match_id!)}>
                    {busy === key ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Check className="w-3.5 h-3.5" />} Adopt as{' '}
                    {c.match_name}
                  </button>
                )}
                <button className={canMatch ? btnNeutral : btnPrimary} disabled={busy === key} onClick={() => adopt(c, null)}>
                  {!canMatch && busy === key ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : null}
                  {canMatch ? 'As a custom service' : 'Adopt as a custom service'}
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
