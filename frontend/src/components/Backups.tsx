import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Archive,
  Plus,
  Play,
  Pencil,
  Trash2,
  Loader2,
  AlertCircle,
  X,
  Save,
  Terminal,
  Database,
  HardDrive,
  Cloud,
  Server,
  KeyRound,
  ShieldCheck,
  History,
  RotateCcw,
  ChevronDown,
  ChevronRight,
  Download,
  Square,
  Copy,
  RefreshCw,
} from 'lucide-react';
import { api, streamText } from '../api';
import type {
  Node,
  BackupJob,
  BackupJobInput,
  BackupOverview,
  BackupRun,
  BackupRunStatus,
  BackupSnapshot,
  BackupSource,
  BackupTarget,
  BackupTargetInput,
  RestoreRequest,
  Weekday,
} from '../types';

const REFRESH_MS = 15000;
const WEEKDAYS: Weekday[] = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];

const card = 'rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden';
const cardTitle = 'text-xs font-semibold tracking-wider uppercase text-gray-400';
const btn =
  'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
const btnPrimary = `${btn} bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20`;
const btnDanger = `${btn} bg-rose-500/10 text-rose-300 border-rose-500/30 hover:bg-rose-500/20`;
const iconBtn = 'p-1.5 rounded-lg text-gray-400 hover:text-white hover:bg-dark-700 disabled:opacity-40';
const inputCls =
  'px-3 py-1.5 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200 focus:outline-none focus:border-cyan-500';
const labelCls = 'block text-xs text-gray-400';
const badge = 'px-2 py-0.5 rounded-full text-[10px] font-semibold border whitespace-nowrap';

const STATUS_BADGE: Record<BackupRunStatus, string> = {
  running: 'bg-cyan-950 text-cyan-300 border-cyan-800',
  success: 'bg-emerald-950 text-emerald-300 border-emerald-800',
  warning: 'bg-amber-950 text-amber-300 border-amber-800',
  error: 'bg-rose-950 text-rose-300 border-rose-800',
  cancelled: 'bg-dark-900 text-gray-400 border-dark-600',
};
const STATUS_DOT: Record<BackupRunStatus, string> = {
  running: 'bg-cyan-400 animate-pulse',
  success: 'bg-emerald-400',
  warning: 'bg-amber-400',
  error: 'bg-rose-400',
  cancelled: 'bg-gray-500',
};
const STATUS_LABEL: Record<BackupRunStatus, string> = {
  running: 'Running',
  success: 'OK',
  warning: 'Warning',
  error: 'Failed',
  cancelled: 'Cancelled',
};

function ago(iso: string | null): string {
  if (!iso) return 'never';
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  if (mins < 48 * 60) return `${Math.round(mins / 60)} h ago`;
  return `${Math.round(mins / 1440)} days ago`;
}

function when(iso: string | null): string {
  if (!iso) return '';
  return new Date(iso).toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit', day: 'numeric', month: 'short' });
}

function bytes(n: number | null | undefined): string {
  let v = n || 0;
  for (const unit of ['B', 'KB', 'MB', 'GB', 'TB']) {
    if (v < 1024 || unit === 'TB') return unit === 'B' ? `${v} B` : `${v.toFixed(1)} ${unit}`;
    v /= 1024;
  }
  return `${v.toFixed(1)} TB`;
}

function scheduleSummary(job: BackupJob): string {
  const s = job.schedule;
  if (!s.enabled || !s.days.length) return 'Manual only';
  const days = s.days.length === 7 ? 'Daily' : s.days.map((d) => d[0].toUpperCase() + d.slice(1)).join(', ');
  return `${days} at ${s.time}`;
}

function retentionSummary(job: BackupJob): string {
  const r = job.retention;
  const parts = [
    r.keep_last && `${r.keep_last} last`,
    r.keep_daily && `${r.keep_daily} daily`,
    r.keep_weekly && `${r.keep_weekly} weekly`,
    r.keep_monthly && `${r.keep_monthly} monthly`,
    r.keep_yearly && `${r.keep_yearly} yearly`,
  ].filter(Boolean);
  return parts.length ? `Keeps ${parts.join(', ')}` : 'Keeps everything';
}

function sourceLabel(s: BackupSource): string {
  if (s.kind === 'homeorch') return "HomeOrch's database";
  if (s.kind === 'volume') return `volume ${s.value}`;
  return s.value;
}

/** Snapshot paths as they read on the host. */
function hostPath(p: string): string {
  if (p === '/hostfs' || p.startsWith('/hostfs/')) return p.slice('/hostfs'.length) || '/';
  if (p.startsWith('/volumes/')) return `volume ${p.slice('/volumes/'.length)}`;
  if (p === '/homeorch') return "HomeOrch's database";
  return p;
}

function targetLocation(t: BackupTarget, nodes: Node[]): string {
  if (t.kind === 'node') return `${nodes.find((n) => n.id === t.node_id)?.name ?? 'removed node'}:${t.path}`;
  return t.url;
}

const TargetIcon: React.FC<{ kind: BackupTarget['kind'] }> = ({ kind }) =>
  kind === 'node' ? <HardDrive className="w-4 h-4 text-cyan-400" /> : kind === 'rest' ? <Server className="w-4 h-4 text-violet-400" /> : <Cloud className="w-4 h-4 text-sky-400" />;

interface LiveRun {
  runId: string;
  title: string;
  log: string;
  done: boolean;
}

export const Backups: React.FC<{ nodes: Node[]; onProblemCount?: (count: number) => void }> = ({ nodes, onProblemCount }) => {
  const [overview, setOverview] = useState<BackupOverview | null>(null);
  const [runs, setRuns] = useState<BackupRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [live, setLive] = useState<LiveRun | null>(null);
  const [editJob, setEditJob] = useState<BackupJob | 'new' | null>(null);
  const [editTarget, setEditTarget] = useState<BackupTarget | 'new' | null>(null);
  const [openTarget, setOpenTarget] = useState<string | null>(null);
  const [openRun, setOpenRun] = useState<BackupRun | null>(null);
  const [password, setPassword] = useState<{ targetId: string; value: string } | null>(null);
  const logRef = useRef<HTMLPreElement>(null);

  const refresh = useCallback(async () => {
    try {
      const [o, r] = await Promise.all([api.getBackups(), api.getBackupRuns(50)]);
      setOverview(o);
      setRuns(r);
      onProblemCount?.(o.jobs.filter((j) => j.last_status === 'error' || j.overdue).length);
    } catch (err: any) {
      setError(err.message || 'Failed to load backups');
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
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [live?.log]);

  const act = async (key: string, fn: () => Promise<unknown>, confirmText?: string) => {
    if (confirmText && !confirm(confirmText)) return;
    setBusy(key);
    setError(null);
    try {
      await fn();
      await refresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  };

  const follow = async (runId: string, title: string) => {
    setLive({ runId, title, log: '', done: false });
    refresh();
    try {
      await streamText(api.backupRunStreamPath(runId), (chunk) =>
        setLive((prev) => (prev && prev.runId === runId ? { ...prev, log: prev.log + chunk } : prev))
      );
    } catch (err: any) {
      setLive((prev) => (prev ? { ...prev, log: prev.log + `\n[ERROR] ${err.message}\n` } : prev));
    }
    setLive((prev) => (prev && prev.runId === runId ? { ...prev, done: true } : prev));
    await refresh();
  };

  const runJob = (job: BackupJob) =>
    act(`run:${job.id}`, async () => {
      const started = await api.runBackupJob(job.id);
      follow(started.run_id, `Backup: ${job.name}`);
    });

  const checkTarget = (t: BackupTarget) => {
    const raw = prompt(
      `Check ${t.name} for errors.\n\nAlso read back a share of the stored data to verify it (0-100 %, slower; 0 checks the structure only):`,
      '0'
    );
    if (raw === null) return;
    const pct = Math.max(0, Math.min(100, parseInt(raw, 10) || 0));
    act(`check:${t.id}`, async () => {
      const started = await api.checkBackupTarget(t.id, pct);
      follow(started.run_id, `Check: ${t.name}`);
    });
  };

  const showPassword = (t: BackupTarget) =>
    act(`pw:${t.id}`, async () => {
      const { password: value } = await api.getBackupTargetPassword(t.id);
      setPassword({ targetId: t.id, value });
    });

  const showRun = async (run: BackupRun) => {
    if (openRun?.id === run.id) {
      setOpenRun(null);
      return;
    }
    try {
      setOpenRun(await api.getBackupRun(run.id));
    } catch (err: any) {
      setError(err.message);
    }
  };

  const jobs = overview?.jobs ?? [];
  const targets = overview?.targets ?? [];
  const failing = jobs.filter((j) => j.last_status === 'error').length;
  const overdue = jobs.filter((j) => j.overdue).length;
  const jobName = (id: string | null) => jobs.find((j) => j.id === id)?.name;
  const targetName = (id: string) => targets.find((t) => t.id === id)?.name ?? 'removed repository';
  const nodeName = (id: string) => nodes.find((n) => n.id === id)?.name ?? id;
  const running = !!live && !live.done;

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-3">
            <Archive className="w-6 h-6 text-cyan-400" />
            Backups
          </h1>
          <p className="text-sm text-gray-400 mt-1">
            {jobs.length
              ? `${jobs.length} job(s) into ${targets.length} repositor${targets.length === 1 ? 'y' : 'ies'}` +
                (failing ? `, ${failing} failing` : '') +
                (overdue ? `, ${overdue} overdue` : '') +
                '.'
              : 'Encrypted, deduplicated backups of folders, Docker volumes and HomeOrch itself, made with restic on each node.'}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <a href={api.homeorchDatabaseUrl()} className={btnNeutral} title="A consistent copy of HomeOrch's database. It holds passwords and keys: keep it safe.">
            <Download className="w-3.5 h-3.5" /> HomeOrch database
          </a>
          <button onClick={() => setEditTarget('new')} className={btnNeutral}>
            <Plus className="w-3.5 h-3.5" /> Repository
          </button>
          <button onClick={() => setEditJob('new')} disabled={!targets.length} className={btnPrimary} title={targets.length ? undefined : 'Add a repository first'}>
            <Plus className="w-3.5 h-3.5" /> Backup job
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-start justify-between gap-3">
          <span className="flex items-start gap-2">
            <AlertCircle className="w-4 h-4 flex-shrink-0" /> {error}
          </span>
          <button onClick={() => setError(null)} aria-label="Dismiss">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}
      {notice && (
        <div className="p-3 rounded-xl bg-cyan-950/40 border border-cyan-800 text-cyan-200 text-xs flex items-start justify-between gap-3">
          <span>{notice}</span>
          <button onClick={() => setNotice(null)} aria-label="Dismiss">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {loading ? (
        <div className="flex items-center gap-2 text-gray-400 text-sm">
          <Loader2 className="w-4 h-4 animate-spin" /> Loading...
        </div>
      ) : (
        <>
          {!targets.length && (
            <div className={`${card} p-5 space-y-2 text-sm text-gray-300`}>
              <div className="font-semibold text-white">Get started</div>
              <ol className="list-decimal list-inside space-y-1 text-xs text-gray-400">
                <li>
                  Add a <span className="text-gray-200">repository</span>: a folder on one of your nodes (a NAS share or USB disk
                  mounted there), a restic REST server, or S3-compatible storage such as Backblaze B2.
                </li>
                <li>
                  Add a <span className="text-gray-200">backup job</span>: what to back up on which node, when, and how many
                  snapshots to keep.
                </li>
                <li>Run it once by hand, then check the snapshot list and copy the repository password somewhere safe.</li>
              </ol>
              <p className="text-[11px] text-gray-500">
                Each node only needs Docker: backups run in a short-lived <code>restic/restic</code> container.
              </p>
            </div>
          )}

          {/* Jobs */}
          {targets.length > 0 && (
            <div className={card}>
              <div className="px-5 py-3 border-b border-dark-700">
                <span className={cardTitle}>Backup jobs</span>
              </div>
              <div className="divide-y divide-dark-700">
                {jobs.map((job) => {
                  const status = job.running_run_id ? 'running' : job.last_status;
                  return (
                    <div key={job.id} className="px-5 py-4 flex flex-col lg:flex-row lg:items-center gap-3">
                      <div className="flex-1 min-w-0">
                        <div className="text-sm font-semibold text-white flex flex-wrap items-center gap-2">
                          {job.name}
                          {status && <span className={`${badge} ${STATUS_BADGE[status]}`}>{STATUS_LABEL[status]}</span>}
                          {job.overdue && <span className={`${badge} bg-rose-950 text-rose-300 border-rose-800`}>Overdue</span>}
                          {!job.last_status && !job.running_run_id && (
                            <span className={`${badge} bg-dark-900 text-gray-400 border-dark-600`}>Never run</span>
                          )}
                        </div>
                        <div className="text-[11px] text-gray-500 mt-0.5 truncate">
                          {job.node_name} → {job.target_name} · {job.sources.map(sourceLabel).join(', ')}
                        </div>
                        <div className="text-[11px] text-gray-500 mt-0.5">
                          {scheduleSummary(job)}
                          {job.next_run && ` · next ${when(job.next_run)}`} · last success {ago(job.last_success_at)} · {retentionSummary(job)}
                        </div>
                        {job.last_summary && job.last_status !== 'success' && (
                          <div className={`text-[11px] mt-0.5 ${job.last_status === 'error' ? 'text-rose-400' : 'text-amber-400'}`}>
                            {job.last_summary}
                          </div>
                        )}
                      </div>
                      <div className="flex items-center gap-2 flex-shrink-0">
                        <button onClick={() => runJob(job)} disabled={!!busy || !!job.running_run_id || running} className={btnPrimary}>
                          {busy === `run:${job.id}` ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                          Back up now
                        </button>
                        {job.running_run_id && (!live || live.runId !== job.running_run_id) && (
                          <button onClick={() => follow(job.running_run_id!, `Backup: ${job.name}`)} className={btnNeutral}>
                            <Terminal className="w-3.5 h-3.5" /> Log
                          </button>
                        )}
                        <button onClick={() => setEditJob(job)} className={iconBtn} title="Edit" aria-label={`Edit ${job.name}`}>
                          <Pencil className="w-4 h-4" />
                        </button>
                        <button
                          onClick={() =>
                            act(`del-job:${job.id}`, () => api.deleteBackupJob(job.id), `Delete the job "${job.name}"? Its snapshots stay in the repository.`)
                          }
                          disabled={!!job.running_run_id}
                          className={iconBtn}
                          title="Delete"
                          aria-label={`Delete ${job.name}`}
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </div>
                    </div>
                  );
                })}
                {!jobs.length && <div className="px-5 py-6 text-sm text-gray-500">No backup jobs yet. Add one to start backing up.</div>}
              </div>
            </div>
          )}

          {live && (
            <div className={card}>
              <div className="px-5 py-3 border-b border-dark-700 flex items-center justify-between gap-3">
                <span className={`${cardTitle} flex items-center gap-2 min-w-0`}>
                  <Terminal className="w-3.5 h-3.5 flex-shrink-0" /> <span className="truncate">{live.title}</span>
                  {!live.done && <span className="w-2 h-2 rounded-full bg-emerald-400 animate-ping flex-shrink-0" />}
                </span>
                {live.done ? (
                  <button onClick={() => setLive(null)} className="text-gray-500 hover:text-gray-300" aria-label="Close log">
                    <X className="w-4 h-4" />
                  </button>
                ) : (
                  <button
                    onClick={() => act(`cancel:${live.runId}`, () => api.cancelBackupRun(live.runId), 'Stop this run? A cancelled backup leaves no snapshot.')}
                    className={btnDanger}
                  >
                    <Square className="w-3.5 h-3.5" /> Cancel
                  </button>
                )}
              </div>
              <pre ref={logRef} className="p-4 text-[11px] font-mono text-gray-300 bg-dark-900 max-h-96 overflow-auto whitespace-pre-wrap">
                {live.log || 'Starting...'}
              </pre>
              {!live.done && (
                <div className="px-5 py-2 text-[11px] text-gray-500 border-t border-dark-700">
                  It keeps running on the server if you leave this page.
                </div>
              )}
            </div>
          )}

          {/* Repositories */}
          {targets.length > 0 && (
            <div className={card}>
              <div className="px-5 py-3 border-b border-dark-700">
                <span className={cardTitle}>Repositories</span>
              </div>
              <div className="divide-y divide-dark-700">
                {targets.map((t) => (
                  <div key={t.id}>
                    <div className="px-5 py-4 flex flex-col lg:flex-row lg:items-center gap-3">
                      <button
                        onClick={() => setOpenTarget((cur) => (cur === t.id ? null : t.id))}
                        className="flex items-start gap-2 text-left flex-1 min-w-0"
                      >
                        {openTarget === t.id ? <ChevronDown className="w-4 h-4 mt-0.5 text-gray-500" /> : <ChevronRight className="w-4 h-4 mt-0.5 text-gray-500" />}
                        <TargetIcon kind={t.kind} />
                        <div className="min-w-0">
                          <div className="text-sm font-semibold text-white flex flex-wrap items-center gap-2">
                            {t.name}
                            {t.snapshot_count !== null && (
                              <span className={`${badge} bg-dark-900 text-gray-300 border-dark-600`}>{t.snapshot_count} snapshot(s)</span>
                            )}
                            {!t.initialized && <span className={`${badge} bg-dark-900 text-gray-400 border-dark-600`}>Created on first backup</span>}
                          </div>
                          <div className="text-[11px] text-gray-500 mt-0.5 font-mono truncate">{targetLocation(t, nodes)}</div>
                          {t.last_error && <div className="text-[11px] text-rose-400 mt-0.5">{t.last_error}</div>}
                        </div>
                      </button>
                      <div className="flex items-center gap-2 flex-shrink-0">
                        <button onClick={() => checkTarget(t)} disabled={!!busy || running || !t.initialized} className={btnNeutral} title="restic check">
                          <ShieldCheck className="w-3.5 h-3.5" /> Verify
                        </button>
                        <button onClick={() => showPassword(t)} disabled={!!busy} className={btnNeutral}>
                          <KeyRound className="w-3.5 h-3.5" /> Password
                        </button>
                        <button onClick={() => setEditTarget(t)} className={iconBtn} title="Edit" aria-label={`Edit ${t.name}`}>
                          <Pencil className="w-4 h-4" />
                        </button>
                        <button
                          onClick={() =>
                            act(
                              `del-target:${t.id}`,
                              async () => setNotice((await api.deleteBackupTarget(t.id)).message),
                              `Remove "${t.name}" from HomeOrch? The repository and its snapshots are not deleted.`
                            )
                          }
                          className={iconBtn}
                          title="Remove"
                          aria-label={`Remove ${t.name}`}
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </div>
                    </div>
                    {password?.targetId === t.id && (
                      <div className="mx-5 mb-4 p-3 rounded-xl bg-amber-950/30 border border-amber-800/60 text-xs space-y-2">
                        <div className="text-amber-200">
                          Without this password nobody can read these backups, not even you. Keep a copy outside HomeOrch, for example in
                          your password manager.
                        </div>
                        <div className="flex items-center gap-2">
                          <code className="flex-1 px-2 py-1 rounded bg-dark-900 text-gray-200 font-mono break-all select-all">{password.value}</code>
                          <button onClick={() => navigator.clipboard?.writeText(password.value)} className={iconBtn} title="Copy" aria-label="Copy password">
                            <Copy className="w-4 h-4" />
                          </button>
                          <button onClick={() => setPassword(null)} className={iconBtn} title="Hide" aria-label="Hide password">
                            <X className="w-4 h-4" />
                          </button>
                        </div>
                      </div>
                    )}
                    {openTarget === t.id && (
                      <SnapshotBrowser
                        target={t}
                        nodes={nodes}
                        jobs={jobs}
                        disabled={!!busy || running}
                        onRestore={(req, title) =>
                          act(`restore:${t.id}`, async () => {
                            const started = await api.restoreBackup(t.id, req);
                            follow(started.run_id, title);
                          })
                        }
                        onError={setError}
                        onLoaded={refresh}
                      />
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* History */}
          {runs.length > 0 && (
            <div className={card}>
              <div className="px-5 py-3 border-b border-dark-700 flex items-center gap-2">
                <History className="w-3.5 h-3.5 text-gray-400" />
                <span className={cardTitle}>History</span>
              </div>
              <ul className="divide-y divide-dark-700">
                {runs.map((r) => (
                  <li key={r.id} className="px-5 py-2 text-[11px]">
                    <button onClick={() => showRun(r)} className="w-full text-left flex flex-wrap md:flex-nowrap items-start gap-x-2 gap-y-0.5">
                      <span className={`w-1.5 h-1.5 rounded-full mt-1.5 flex-shrink-0 ${STATUS_DOT[r.status]}`} />
                      <span className="text-gray-400 whitespace-nowrap w-24" title={r.started_at}>
                        {ago(r.started_at)}
                      </span>
                      <span className="text-gray-300 capitalize whitespace-nowrap">{r.kind}</span>
                      <span className="text-gray-400 whitespace-nowrap">
                        {r.kind === 'backup' ? jobName(r.job_id) ?? 'deleted job' : targetName(r.target_id)}
                        {r.trigger === 'schedule' && ' (scheduled)'}
                      </span>
                      <span className="text-gray-500 truncate flex-1 min-w-0">
                        {r.summary}
                        {r.stats && r.kind === 'backup' && ` (${bytes(r.stats.total_bytes_processed)} scanned on ${nodeName(r.node_id)})`}
                      </span>
                    </button>
                    {openRun?.id === r.id && (
                      <pre className="mt-1 p-2 rounded bg-dark-900 text-gray-400 max-h-64 overflow-auto whitespace-pre-wrap font-mono">
                        {openRun.log || 'No log.'}
                      </pre>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}

      {editTarget && (
        <TargetEditor
          target={editTarget === 'new' ? null : editTarget}
          nodes={nodes}
          onClose={() => setEditTarget(null)}
          onSave={async (input) => {
            if (editTarget === 'new') await api.createBackupTarget(input);
            else await api.updateBackupTarget(editTarget.id, input);
            setEditTarget(null);
            await refresh();
          }}
        />
      )}
      {editJob && (
        <JobEditor
          job={editJob === 'new' ? null : editJob}
          nodes={nodes}
          targets={targets}
          onClose={() => setEditJob(null)}
          onSave={async (input) => {
            if (editJob === 'new') await api.createBackupJob(input);
            else await api.updateBackupJob(editJob.id, input);
            setEditJob(null);
            await refresh();
          }}
        />
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Snapshots and restore
// ---------------------------------------------------------------------------

interface SnapshotBrowserProps {
  target: BackupTarget;
  nodes: Node[];
  jobs: BackupJob[];
  disabled: boolean;
  onRestore: (req: RestoreRequest, title: string) => void;
  onError: (msg: string) => void;
  onLoaded: () => void;
}

const SnapshotBrowser: React.FC<SnapshotBrowserProps> = ({ target, nodes, jobs, disabled, onRestore, onError, onLoaded }) => {
  const [snapshots, setSnapshots] = useState<BackupSnapshot[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [restoring, setRestoring] = useState<BackupSnapshot | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setSnapshots(await api.getBackupSnapshots(target.id));
      onLoaded();
    } catch (err: any) {
      onError(err.message);
    } finally {
      setLoading(false);
    }
  }, [target.id, onError, onLoaded]);

  // Loads when the repository is opened (load only changes with the repository).
  useEffect(() => {
    load();
  }, [load]);

  const jobName = (id: string | null) => jobs.find((j) => j.id === id)?.name ?? (id ? 'deleted job' : 'not from HomeOrch');
  const nodeName = (s: BackupSnapshot) => nodes.find((n) => n.id === s.node_id)?.name ?? s.hostname;

  return (
    <div className="px-5 pb-5">
      <div className="rounded-xl bg-dark-900 border border-dark-700">
        <div className="px-4 py-2 border-b border-dark-700 flex items-center justify-between">
          <span className={cardTitle}>Snapshots</span>
          <button onClick={load} disabled={loading} className={iconBtn} title="Reload" aria-label="Reload snapshots">
            {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />}
          </button>
        </div>
        {snapshots === null ? (
          <div className="px-4 py-3 text-xs text-gray-500 flex items-center gap-2">
            {loading && <Loader2 className="w-3.5 h-3.5 animate-spin" />} Reading the repository...
          </div>
        ) : snapshots.length ? (
          <div className="max-h-96 overflow-auto">
            <table className="w-full text-[11px]">
              <thead className="text-gray-500 text-left sticky top-0 bg-dark-900">
                <tr>
                  <th className="px-4 py-1.5 font-medium">When</th>
                  <th className="px-2 py-1.5 font-medium">Job</th>
                  <th className="px-2 py-1.5 font-medium hidden md:table-cell">Contents</th>
                  <th className="px-2 py-1.5 font-medium text-right">Size</th>
                  <th className="px-4 py-1.5" />
                </tr>
              </thead>
              <tbody className="text-gray-300">
                {snapshots.map((s) => (
                  <tr key={s.id} className="border-t border-dark-800">
                    <td className="px-4 py-1.5 whitespace-nowrap">
                      {when(s.time)} <span className="text-gray-600 font-mono">{s.short_id}</span>
                    </td>
                    <td className="px-2 py-1.5">
                      {jobName(s.job_id)} <span className="text-gray-500">on {nodeName(s)}</span>
                    </td>
                    <td className="px-2 py-1.5 text-gray-400 hidden md:table-cell">{s.paths.map(hostPath).join(', ')}</td>
                    <td className="px-2 py-1.5 text-right whitespace-nowrap">{s.size != null ? bytes(s.size) : ''}</td>
                    <td className="px-4 py-1.5 text-right">
                      <button onClick={() => setRestoring(s)} disabled={disabled} className={`${btnNeutral} ml-auto`}>
                        <RotateCcw className="w-3.5 h-3.5" /> Restore
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="px-4 py-3 text-xs text-gray-500">No snapshots yet.</div>
        )}
      </div>
      {restoring && (
        <RestoreDialog
          snapshot={restoring}
          nodes={nodes}
          onClose={() => setRestoring(null)}
          onRestore={(req) => {
            onRestore(req, `Restore ${restoring.short_id} from ${target.name}`);
            setRestoring(null);
          }}
        />
      )}
    </div>
  );
};

const Modal: React.FC<{ title: string; onClose: () => void; children: React.ReactNode; footer: React.ReactNode }> = ({
  title,
  onClose,
  children,
  footer,
}) => (
  <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
    <div className="bg-dark-800 border border-dark-700 rounded-2xl max-w-2xl w-full shadow-2xl max-h-[90vh] flex flex-col">
      <div className="flex items-center justify-between p-4 border-b border-dark-700">
        <h3 className="text-base font-bold text-white">{title}</h3>
        <button onClick={onClose} className="p-1.5 text-gray-400 hover:text-white rounded-lg hover:bg-dark-700" aria-label="Close">
          <X className="w-4 h-4" />
        </button>
      </div>
      <div className="flex-1 overflow-auto p-4 space-y-4">{children}</div>
      <div className="p-4 border-t border-dark-700 flex justify-end gap-2">{footer}</div>
    </div>
  </div>
);

const RestoreDialog: React.FC<{
  snapshot: BackupSnapshot;
  nodes: Node[];
  onClose: () => void;
  onRestore: (req: RestoreRequest) => void;
}> = ({ snapshot, nodes, onClose, onRestore }) => {
  const origin = nodes.find((n) => n.id === snapshot.node_id);
  const [mode, setMode] = useState<RestoreRequest['mode']>('folder');
  const [nodeId, setNodeId] = useState(origin?.id ?? nodes[0]?.id ?? '');
  const [targetPath, setTargetPath] = useState('');
  const [include, setInclude] = useState('');
  const node = nodes.find((n) => n.id === nodeId);
  const inPlaceOk = !!origin && nodeId === origin.id;
  const paths = snapshot.paths.filter((p) => mode === 'folder' || p !== '/homeorch');

  const submit = () => {
    if (mode === 'in_place' && !confirm(`Overwrite files on ${origin?.name} with the versions from ${when(snapshot.time)}? Newer files that aren't in the snapshot are kept.`))
      return;
    onRestore({ snapshot_id: snapshot.id, node_id: nodeId, mode, target_path: mode === 'folder' ? targetPath.trim() : '', include });
  };

  return (
    <Modal
      title={`Restore ${snapshot.short_id}`}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btnNeutral}>
            Cancel
          </button>
          <button onClick={submit} disabled={!nodeId || (mode === 'in_place' && !inPlaceOk)} className={mode === 'in_place' ? btnDanger : btnPrimary}>
            <RotateCcw className="w-3.5 h-3.5" /> Restore
          </button>
        </>
      }
    >
      <div className="text-xs text-gray-400">
        Taken {when(snapshot.time)} on {origin?.name ?? snapshot.hostname}: {snapshot.paths.map(hostPath).join(', ')}
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        {(['folder', 'in_place'] as const).map((m) => (
          <button
            key={m}
            onClick={() => {
              setMode(m);
              if (m === 'in_place' && origin) setNodeId(origin.id);
            }}
            disabled={m === 'in_place' && !origin}
            className={`p-3 rounded-xl border text-left text-xs disabled:opacity-40 ${
              mode === m ? 'border-cyan-500/50 bg-cyan-500/10 text-cyan-200' : 'border-dark-600 bg-dark-900 text-gray-300'
            }`}
          >
            <div className="font-semibold">{m === 'folder' ? 'Into a new folder' : 'Back in place'}</div>
            <div className="text-[11px] text-gray-400 mt-1">
              {m === 'folder'
                ? 'Safe: nothing existing is touched. Copy back what you need afterwards.'
                : "Overwrites the original files and volumes. The job's containers are stopped meanwhile."}
            </div>
          </button>
        ))}
      </div>
      <label className={labelCls}>
        What to restore
        <select value={include} onChange={(e) => setInclude(e.target.value)} className={`${inputCls} w-full mt-1`}>
          <option value="">Everything in the snapshot</option>
          {paths.map((p) => (
            <option key={p} value={p}>
              Only {hostPath(p)}
            </option>
          ))}
        </select>
      </label>
      {mode === 'folder' && (
        <>
          <label className={labelCls}>
            Node
            <select value={nodeId} onChange={(e) => setNodeId(e.target.value)} className={`${inputCls} w-full mt-1`}>
              {nodes.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.name}
                </option>
              ))}
            </select>
          </label>
          <label className={labelCls}>
            Folder on the node
            <input
              value={targetPath}
              onChange={(e) => setTargetPath(e.target.value)}
              placeholder={`${node?.deploy_dir ?? '/opt/homelab'}/backups/restore/${snapshot.short_id}-<time>`}
              className={`${inputCls} w-full mt-1 font-mono`}
            />
          </label>
        </>
      )}
      {mode === 'in_place' && !origin && <div className="text-xs text-amber-400">The node this snapshot came from is no longer in HomeOrch.</div>}
    </Modal>
  );
};

// ---------------------------------------------------------------------------
// Editors
// ---------------------------------------------------------------------------

const TargetEditor: React.FC<{
  target: BackupTarget | null;
  nodes: Node[];
  onClose: () => void;
  onSave: (input: BackupTargetInput) => Promise<void>;
}> = ({ target, nodes, onClose, onSave }) => {
  const [form, setForm] = useState<BackupTargetInput>(
    target
      ? { ...target, password: '', secret_access_key: '' }
      : { name: '', kind: 'node', node_id: nodes.find((n) => n.connection_type === 'ssh')?.id ?? nodes[0]?.id ?? '', path: '/srv/backups/restic', url: '', access_key_id: '', secret_access_key: '', password: '' }
  );
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const set = (patch: Partial<BackupTargetInput>) => setForm((f) => ({ ...f, ...patch }));
  const node = nodes.find((n) => n.id === form.node_id);

  const save = async () => {
    setSaving(true);
    setErr(null);
    try {
      await onSave({
        ...form,
        password: form.password || null,
        access_key_id: form.access_key_id || null,
        secret_access_key: form.secret_access_key || null,
      });
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      title={target ? `Edit ${target.name}` : 'New repository'}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btnNeutral}>
            Cancel
          </button>
          <button onClick={save} disabled={saving || !form.name.trim() || !form.node_id} className={btnPrimary}>
            {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />} Save
          </button>
        </>
      }
    >
      {err && <div className="p-2 rounded-lg bg-rose-950/40 border border-rose-800 text-rose-300 text-xs">{err}</div>}
      <label className={labelCls}>
        Name
        <input value={form.name} onChange={(e) => set({ name: e.target.value })} placeholder="e.g. NAS" className={`${inputCls} w-full mt-1`} />
      </label>
      <div className="grid grid-cols-3 gap-2">
        {(
          [
            ['node', 'Folder on a node', HardDrive],
            ['rest', 'REST server', Server],
            ['s3', 'S3 / B2', Cloud],
          ] as const
        ).map(([kind, label, Icon]) => (
          <button
            key={kind}
            onClick={() => set({ kind })}
            className={`p-2.5 rounded-xl border text-xs flex flex-col items-center gap-1 ${
              form.kind === kind ? 'border-cyan-500/50 bg-cyan-500/10 text-cyan-200' : 'border-dark-600 bg-dark-900 text-gray-300'
            }`}
          >
            <Icon className="w-4 h-4" /> {label}
          </button>
        ))}
      </div>
      <label className={labelCls}>
        {form.kind === 'node' ? 'Node holding the repository' : 'Node that browses, verifies and restores'}
        <select value={form.node_id} onChange={(e) => set({ node_id: e.target.value })} className={`${inputCls} w-full mt-1`}>
          {nodes.map((n) => (
            <option key={n.id} value={n.id}>
              {n.name} ({n.hostname})
            </option>
          ))}
        </select>
      </label>
      {form.kind === 'node' ? (
        <>
          <label className={labelCls}>
            Repository folder on {node?.name ?? 'the node'}
            <input value={form.path} onChange={(e) => set({ path: e.target.value })} className={`${inputCls} w-full mt-1 font-mono`} />
          </label>
          <p className="text-[11px] text-gray-500">
            Use a disk other than the one you back up: a NAS share or USB disk mounted on that node.{' '}
            {node?.connection_type === 'local'
              ? 'On the machine running HomeOrch, only jobs on that machine can use it.'
              : `Backups reach it over SFTP as ${node?.ssh_user ?? 'the SSH user'}, with a key HomeOrch adds to that user's authorized_keys, so ${node?.ssh_user ?? 'that user'} needs write access to the folder (or its parent, to create it).`}
          </p>
        </>
      ) : (
        <label className={labelCls}>
          Repository URL
          <input
            value={form.url}
            onChange={(e) => set({ url: e.target.value })}
            placeholder={form.kind === 'rest' ? 'rest:http://10.0.0.30:8000/homelab' : 's3:https://s3.us-west-004.backblazeb2.com/my-bucket/homelab'}
            className={`${inputCls} w-full mt-1 font-mono`}
          />
        </label>
      )}
      {form.kind === 's3' && (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          <label className={labelCls}>
            Access key ID
            <input
              value={form.access_key_id ?? ''}
              onChange={(e) => set({ access_key_id: e.target.value })}
              placeholder={target?.access_key_id ?? ''}
              className={`${inputCls} w-full mt-1 font-mono`}
            />
          </label>
          <label className={labelCls}>
            Secret access key
            <input
              type="password"
              autoComplete="off"
              value={form.secret_access_key ?? ''}
              onChange={(e) => set({ secret_access_key: e.target.value })}
              placeholder={target?.has_secret_access_key ? 'Saved; leave empty to keep' : ''}
              className={`${inputCls} w-full mt-1`}
            />
          </label>
        </div>
      )}
      {(!target || !target.initialized) && (
        <label className={labelCls}>
          Repository password
          <input
            type="password"
            autoComplete="new-password"
            value={form.password ?? ''}
            onChange={(e) => set({ password: e.target.value })}
            placeholder={target ? 'Saved; leave empty to keep' : 'Leave empty to generate a strong one'}
            className={`${inputCls} w-full mt-1`}
          />
          <span className="block text-[11px] text-gray-500 mt-1">
            Fill it in only to use an existing restic repository. It can't be changed once the repository exists.
          </span>
        </label>
      )}
    </Modal>
  );
};

const DEFAULT_JOB = (nodeId: string, targetId: string): BackupJobInput => ({
  name: '',
  node_id: nodeId,
  target_id: targetId,
  sources: [{ kind: 'path', value: '' }],
  excludes: [],
  stop_containers: [],
  schedule: { enabled: true, days: [...WEEKDAYS], time: '02:00' },
  retention: { keep_last: 0, keep_daily: 7, keep_weekly: 4, keep_monthly: 6, keep_yearly: 0, prune: true },
});

const JobEditor: React.FC<{
  job: BackupJob | null;
  nodes: Node[];
  targets: BackupTarget[];
  onClose: () => void;
  onSave: (input: BackupJobInput) => Promise<void>;
}> = ({ job, nodes, targets, onClose, onSave }) => {
  const [form, setForm] = useState<BackupJobInput>(() => {
    if (!job) return DEFAULT_JOB(nodes[0]?.id ?? '', targets[0]?.id ?? '');
    const { name, node_id, target_id, sources, excludes, stop_containers, schedule, retention } = job;
    return { name, node_id, target_id, sources, excludes, stop_containers, schedule, retention };
  });
  const [excludes, setExcludes] = useState(form.excludes.join('\n'));
  const [stopText, setStopText] = useState(form.stop_containers.join(', '));
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const set = (patch: Partial<BackupJobInput>) => setForm((f) => ({ ...f, ...patch }));
  const setSource = (i: number, s: BackupSource) => set({ sources: form.sources.map((x, j) => (j === i ? s : x)) });
  const target = targets.find((t) => t.id === form.target_id);
  const targetNode = nodes.find((n) => n.id === target?.node_id);
  const unreachable =
    target?.kind === 'node' && targetNode && targetNode.id !== form.node_id && targetNode.connection_type !== 'ssh';
  const hasHomeOrch = form.sources.some((s) => s.kind === 'homeorch');

  const save = async () => {
    setSaving(true);
    setErr(null);
    try {
      await onSave({
        ...form,
        sources: form.sources.filter((s) => s.kind === 'homeorch' || s.value.trim()).map((s) => ({ ...s, value: s.value.trim() })),
        excludes: excludes.split('\n').map((s) => s.trim()).filter(Boolean),
        stop_containers: stopText.split(/[\s,]+/).map((s) => s.trim()).filter(Boolean),
      });
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setSaving(false);
    }
  };

  const num = (key: keyof BackupJobInput['retention'], label: string) => (
    <label className={labelCls}>
      {label}
      <input
        type="number"
        min={0}
        value={form.retention[key] as number}
        onChange={(e) => set({ retention: { ...form.retention, [key]: Math.max(0, parseInt(e.target.value, 10) || 0) } })}
        className={`${inputCls} w-full mt-1`}
      />
    </label>
  );

  return (
    <Modal
      title={job ? `Edit ${job.name}` : 'New backup job'}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btnNeutral}>
            Cancel
          </button>
          <button
            onClick={save}
            disabled={saving || !form.name.trim() || !form.node_id || !form.target_id || !!unreachable || (form.schedule.enabled && !form.schedule.days.length)}
            className={btnPrimary}
          >
            {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />} Save
          </button>
        </>
      }
    >
      {err && <div className="p-2 rounded-lg bg-rose-950/40 border border-rose-800 text-rose-300 text-xs">{err}</div>}
      <label className={labelCls}>
        Name
        <input value={form.name} onChange={(e) => set({ name: e.target.value })} placeholder="e.g. Home Assistant config" className={`${inputCls} w-full mt-1`} />
      </label>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        <label className={labelCls}>
          Back up from
          <select value={form.node_id} onChange={(e) => set({ node_id: e.target.value })} className={`${inputCls} w-full mt-1`}>
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {n.name}
              </option>
            ))}
          </select>
        </label>
        <label className={labelCls}>
          Into repository
          <select value={form.target_id} onChange={(e) => set({ target_id: e.target.value })} className={`${inputCls} w-full mt-1`}>
            {targets.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      {unreachable && (
        <div className="text-[11px] text-amber-400">
          {target?.name} is on {targetNode?.name}, the machine running HomeOrch, which other nodes can't reach over SSH.
        </div>
      )}

      <div className="space-y-2">
        <div className={labelCls}>What to back up</div>
        {form.sources.map((s, i) => (
          <div key={i} className="flex items-center gap-2">
            <select
              value={s.kind}
              onChange={(e) => setSource(i, { kind: e.target.value as BackupSource['kind'], value: '' })}
              className={`${inputCls} w-40`}
            >
              <option value="path">Folder</option>
              <option value="volume">Docker volume</option>
              <option value="homeorch" disabled={hasHomeOrch && s.kind !== 'homeorch'}>
                HomeOrch database
              </option>
            </select>
            {s.kind === 'homeorch' ? (
              <span className="flex-1 text-[11px] text-gray-500 flex items-center gap-1.5">
                <Database className="w-3.5 h-3.5" /> Nodes, settings, keys and history (a consistent copy)
              </span>
            ) : (
              <input
                value={s.value}
                onChange={(e) => setSource(i, { ...s, value: e.target.value })}
                placeholder={s.kind === 'path' ? '/srv/homeassistant/config' : 'postgres_data'}
                className={`${inputCls} flex-1 font-mono`}
              />
            )}
            <button
              onClick={() => set({ sources: form.sources.filter((_, j) => j !== i) })}
              disabled={form.sources.length === 1}
              className={iconBtn}
              aria-label="Remove"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        ))}
        <button onClick={() => set({ sources: [...form.sources, { kind: 'path', value: '' }] })} className={btnNeutral}>
          <Plus className="w-3.5 h-3.5" /> Add
        </button>
      </div>

      <label className={labelCls}>
        Exclude (one pattern per line; absolute paths are paths on the node)
        <textarea
          value={excludes}
          onChange={(e) => setExcludes(e.target.value)}
          rows={2}
          placeholder={'/srv/nextcloud/data/cache\n*.tmp'}
          className={`${inputCls} w-full mt-1 font-mono`}
        />
      </label>
      <label className={labelCls}>
        Stop these containers during the backup (e.g. databases)
        <input value={stopText} onChange={(e) => setStopText(e.target.value)} placeholder="postgres, mariadb" className={`${inputCls} w-full mt-1 font-mono`} />
      </label>

      <div className="space-y-2">
        <label className="flex items-center gap-2 text-xs text-gray-300">
          <input
            type="checkbox"
            checked={form.schedule.enabled}
            onChange={(e) => set({ schedule: { ...form.schedule, enabled: e.target.checked } })}
          />
          Run on a schedule (HomeOrch's time zone; runs while HomeOrch is on)
        </label>
        {form.schedule.enabled && (
          <div className="flex flex-wrap items-center gap-1.5">
            {WEEKDAYS.map((d) => {
              const on = form.schedule.days.includes(d);
              return (
                <button
                  key={d}
                  onClick={() => set({ schedule: { ...form.schedule, days: on ? form.schedule.days.filter((x) => x !== d) : [...form.schedule.days, d] } })}
                  className={`px-2 py-1 rounded-md text-[11px] capitalize border ${
                    on ? 'bg-cyan-500/10 text-cyan-300 border-cyan-500/30' : 'bg-dark-800 text-gray-500 border-dark-600'
                  }`}
                >
                  {d}
                </button>
              );
            })}
            <input
              type="time"
              value={form.schedule.time}
              onChange={(e) => set({ schedule: { ...form.schedule, time: e.target.value } })}
              className={inputCls}
            />
          </div>
        )}
      </div>

      <div className="space-y-2">
        <div className={labelCls}>Keep snapshots (0 = don't keep by that rule; all 0 keeps everything)</div>
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
          {num('keep_last', 'Last')}
          {num('keep_daily', 'Daily')}
          {num('keep_weekly', 'Weekly')}
          {num('keep_monthly', 'Monthly')}
          {num('keep_yearly', 'Yearly')}
        </div>
        <label className="flex items-center gap-2 text-xs text-gray-300">
          <input
            type="checkbox"
            checked={form.retention.prune}
            onChange={(e) => set({ retention: { ...form.retention, prune: e.target.checked } })}
          />
          Free the space of removed snapshots right away (prune)
        </label>
      </div>
    </Modal>
  );
};
