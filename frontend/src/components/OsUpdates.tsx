import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  PackageCheck,
  RefreshCw,
  Download,
  Power,
  ShieldAlert,
  ChevronDown,
  ChevronRight,
  KeyRound,
  Loader2,
  AlertCircle,
  X,
  Save,
  Terminal,
} from 'lucide-react';
import { api, streamText } from '../api';
import type { NodeUpdateOverview, UpdatePolicy, UpdateRun, Weekday } from '../types';

const REFRESH_MS = 15000;
const WEEKDAYS: Weekday[] = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];

const card = 'rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden';
const cardTitle = 'text-xs font-semibold tracking-wider uppercase text-gray-400';
const btn =
  'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
const btnPrimary = `${btn} bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20`;
const btnDanger = `${btn} bg-rose-500/10 text-rose-300 border-rose-500/30 hover:bg-rose-500/20`;
const inputCls =
  'px-3 py-1.5 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200 focus:outline-none focus:border-cyan-500';
const badge = 'px-2 py-0.5 rounded-full text-[10px] font-semibold border whitespace-nowrap';

function ago(iso: string | null): string {
  if (!iso) return 'never';
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  if (mins < 48 * 60) return `${Math.round(mins / 60)} h ago`;
  return `${Math.round(mins / 1440)} days ago`;
}

function policySummary(p: UpdatePolicy): string {
  if (p.mode === 'manual') return 'Manual';
  if (p.mode === 'check') return 'Nightly check';
  const days = p.window_days.length === 7 ? 'daily' : p.window_days.join(', ');
  return `Install ${days} at ${p.window_start}${p.auto_reboot === 'if_required' ? ', auto-reboot' : ''}`;
}

interface LiveRun {
  runId: string;
  nodeName: string;
  log: string;
  done: boolean;
}

export const OsUpdates: React.FC<{ onSecurityCount?: (count: number) => void }> = ({ onSecurityCount }) => {
  const [rows, setRows] = useState<NodeUpdateOverview[]>([]);
  const [history, setHistory] = useState<UpdateRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [live, setLive] = useState<LiveRun | null>(null);
  const [openLog, setOpenLog] = useState<string | null>(null);
  const logRef = useRef<HTMLPreElement>(null);

  const refresh = useCallback(async () => {
    try {
      const [overview, runs] = await Promise.all([api.getUpdatesOverview(), api.getUpdateHistory(undefined, 50)]);
      setRows(overview);
      setHistory(runs);
      onSecurityCount?.(overview.reduce((sum, r) => sum + (r.eligible ? r.state.security_pending : 0), 0));
    } catch (err: any) {
      setError(err.message || 'Failed to load update status');
    } finally {
      setLoading(false);
    }
  }, [onSecurityCount]);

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

  const follow = async (runId: string, nodeName: string) => {
    setLive({ runId, nodeName, log: '', done: false });
    try {
      await streamText(api.updateRunStreamPath(runId), (chunk) =>
        setLive((prev) => (prev && prev.runId === runId ? { ...prev, log: prev.log + chunk } : prev))
      );
    } catch (err: any) {
      setLive((prev) => (prev ? { ...prev, log: prev.log + `\n[ERROR] ${err.message}\n` } : prev));
    }
    setLive((prev) => (prev && prev.runId === runId ? { ...prev, done: true } : prev));
    await refresh();
  };

  const startApply = (row: NodeUpdateOverview) => {
    const st = row.state;
    const held = st.policy.held_packages.length ? `\nHeld back: ${st.policy.held_packages.join(', ')}.` : '';
    const reboot = confirm(
      `Install ${st.updates_pending} update(s) on ${row.node_name}?${held}\n\n` +
        'OK: install, and reboot afterwards if an update needs it.\nCancel: choose whether to install without rebooting.'
    );
    if (!reboot && !confirm(`Install the updates on ${row.node_name} without rebooting?`)) return;
    act(`apply:${row.node_id}`, async () => {
      const started = await api.applyNodeUpdates(row.node_id, reboot);
      follow(started.run_id, row.node_name);
    });
  };

  const startReboot = (row: NodeUpdateOverview) =>
    act(
      `reboot:${row.node_id}`,
      async () => {
        const started = await api.rebootNode(row.node_id);
        follow(started.run_id, row.node_name);
      },
      `Reboot ${row.node_name} now? Its containers stop until it is back up.`
    );

  const eligible = rows.filter((r) => r.eligible);
  const other = rows.filter((r) => !r.eligible);
  const totalPending = eligible.reduce((s, r) => s + r.state.updates_pending, 0);
  const totalSecurity = eligible.reduce((s, r) => s + r.state.security_pending, 0);

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-3">
            <PackageCheck className="w-6 h-6 text-cyan-400" />
            OS Updates
          </h1>
          <p className="text-sm text-gray-400 mt-1">
            {eligible.length
              ? `${totalPending} update(s) pending across ${eligible.length} Linux node(s), ${totalSecurity} of them security.`
              : 'Add your Linux machines as SSH nodes to manage their package updates here.'}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button onClick={() => act('check-all', api.checkAllUpdates)} disabled={!!busy || !eligible.length} className={btnPrimary}>
            {busy === 'check-all' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
            Check all
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-start justify-between gap-3">
          <span className="flex items-start gap-2">
            <AlertCircle className="w-4 h-4 flex-shrink-0" /> {error}
          </span>
          <button onClick={() => setError(null)}>
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {loading ? (
        <div className="flex items-center gap-2 text-gray-400 text-sm">
          <Loader2 className="w-4 h-4 animate-spin" /> Loading...
        </div>
      ) : (
        <div className={card}>
          <div className="divide-y divide-dark-700">
            {eligible.map((row) => (
              <NodeRow
                key={row.node_id}
                row={row}
                history={history.filter((h) => h.node_id === row.node_id).slice(0, 5)}
                expanded={expanded === row.node_id}
                onToggle={() => setExpanded((cur) => (cur === row.node_id ? null : row.node_id))}
                busy={busy}
                runningElsewhere={!!live && !live.done}
                onCheck={() => act(`check:${row.node_id}`, () => api.checkNodeUpdates(row.node_id))}
                onApply={() => startApply(row)}
                onReboot={() => startReboot(row)}
                onSavePolicy={(p) => act(`policy:${row.node_id}`, () => api.setUpdatePolicy(row.node_id, p))}
                onPrepare={(pw) => act(`prepare:${row.node_id}`, () => api.prepareNodeUpdates(row.node_id, pw))}
                openLog={openLog}
                setOpenLog={setOpenLog}
              />
            ))}
            {other.map((row) => (
              <div key={row.node_id} className="px-5 py-3 flex items-center justify-between opacity-50">
                <div>
                  <div className="text-sm text-gray-300">{row.node_name}</div>
                  <div className="text-[11px] text-gray-500">{row.reason}</div>
                </div>
                <span className="text-[11px] text-gray-500 font-mono">{row.hostname}</span>
              </div>
            ))}
            {!rows.length && <div className="px-5 py-6 text-sm text-gray-500">No nodes yet.</div>}
          </div>
        </div>
      )}

      {live && (
        <div className={card}>
          <div className="px-5 py-3 border-b border-dark-700 flex items-center justify-between">
            <span className={`${cardTitle} flex items-center gap-2`}>
              <Terminal className="w-3.5 h-3.5" /> {live.nodeName}
              {!live.done && <span className="w-2 h-2 rounded-full bg-emerald-400 animate-ping" />}
            </span>
            {live.done && (
              <button onClick={() => setLive(null)} className="text-gray-500 hover:text-gray-300">
                <X className="w-4 h-4" />
              </button>
            )}
          </div>
          <pre ref={logRef} className="p-4 text-[11px] font-mono text-gray-300 bg-dark-900 max-h-96 overflow-auto whitespace-pre-wrap">
            {live.log || 'Starting...'}
          </pre>
          {!live.done && (
            <div className="px-5 py-2 text-[11px] text-gray-500 border-t border-dark-700">
              The update keeps running on the server if you leave this page.
            </div>
          )}
        </div>
      )}
    </div>
  );
};

interface NodeRowProps {
  row: NodeUpdateOverview;
  history: UpdateRun[];
  expanded: boolean;
  onToggle: () => void;
  busy: string | null;
  runningElsewhere: boolean;
  onCheck: () => void;
  onApply: () => void;
  onReboot: () => void;
  onSavePolicy: (p: UpdatePolicy) => void;
  onPrepare: (password: string) => void;
  openLog: string | null;
  setOpenLog: (id: string | null) => void;
}

const NodeRow: React.FC<NodeRowProps> = ({
  row,
  history,
  expanded,
  onToggle,
  busy,
  runningElsewhere,
  onCheck,
  onApply,
  onReboot,
  onSavePolicy,
  onPrepare,
  openLog,
  setOpenLog,
}) => {
  const st = row.state;
  const [password, setPassword] = useState('');
  const locked = row.busy || !!busy || runningElsewhere;
  const checking = busy === `check:${row.node_id}`;

  return (
    <div>
      <div className="px-5 py-4 flex flex-col lg:flex-row lg:items-center gap-3">
        <button onClick={onToggle} className="flex items-start gap-2 text-left flex-1 min-w-0">
          {expanded ? <ChevronDown className="w-4 h-4 mt-0.5 text-gray-500" /> : <ChevronRight className="w-4 h-4 mt-0.5 text-gray-500" />}
          <div className="min-w-0">
            <div className="text-sm font-semibold text-white flex flex-wrap items-center gap-2">
              {row.node_name}
              {st.updates_pending > 0 ? (
                <span className={`${badge} bg-amber-950 text-amber-300 border-amber-800`}>{st.updates_pending} pending</span>
              ) : st.last_check && !st.last_check_error ? (
                <span className={`${badge} bg-emerald-950 text-emerald-300 border-emerald-800`}>Up to date</span>
              ) : null}
              {st.security_pending > 0 && (
                <span className={`${badge} bg-rose-950 text-rose-300 border-rose-800 flex items-center gap-1`}>
                  <ShieldAlert className="w-3 h-3" /> {st.security_pending} security
                </span>
              )}
              {st.reboot_required && <span className={`${badge} bg-violet-950 text-violet-300 border-violet-800`}>Reboot needed</span>}
              {row.busy && <span className={`${badge} bg-cyan-950 text-cyan-300 border-cyan-800`}>Running...</span>}
            </div>
            <div className="text-[11px] text-gray-500 mt-0.5 truncate">
              {row.hostname} · {st.os_release || row.os_type}
              {st.pkg_manager ? ` · ${st.pkg_manager}` : ''} · checked {ago(st.last_check)} · {policySummary(st.policy)}
            </div>
            {st.last_check_error && <div className="text-[11px] text-rose-400 mt-0.5">{st.last_check_error}</div>}
            {st.pkg_manager && !st.helper_ready && (
              <div className="text-[11px] text-amber-400 mt-0.5">Not prepared for installing updates yet; open the row to set it up.</div>
            )}
          </div>
        </button>
        <div className="flex items-center gap-2 flex-shrink-0">
          <button onClick={onCheck} disabled={locked} className={btnNeutral}>
            {checking ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />} Check
          </button>
          <button onClick={onApply} disabled={locked || !st.helper_ready || st.updates_pending === 0} className={btnPrimary}>
            <Download className="w-3.5 h-3.5" /> Update
          </button>
          <button onClick={onReboot} disabled={locked || !st.helper_ready} className={st.reboot_required ? btnDanger : btnNeutral}>
            <Power className="w-3.5 h-3.5" /> Reboot
          </button>
        </div>
      </div>

      {expanded && (
        <div className="px-5 pb-5 grid grid-cols-1 xl:grid-cols-2 gap-4">
          <div className="space-y-4">
            <section className="rounded-xl bg-dark-900 border border-dark-700 p-4">
              <div className={`${cardTitle} mb-2`}>Pending packages</div>
              {st.packages.length ? (
                <div className="max-h-64 overflow-auto">
                  <table className="w-full text-[11px] font-mono">
                    <thead className="text-gray-500 text-left">
                      <tr>
                        <th className="py-1 pr-2">Package</th>
                        <th className="py-1 pr-2">Installed</th>
                        <th className="py-1">New</th>
                      </tr>
                    </thead>
                    <tbody className="text-gray-300">
                      {st.packages.map((p) => (
                        <tr key={p.name} className={p.security ? 'text-rose-300' : undefined}>
                          <td className="py-0.5 pr-2">
                            {p.name}
                            {st.policy.held_packages.includes(p.name) && <span className="text-gray-500"> (held)</span>}
                          </td>
                          <td className="py-0.5 pr-2 text-gray-500">{p.current_version || ''}</td>
                          <td className="py-0.5">{p.new_version || ''}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="text-xs text-gray-500">{st.last_check ? 'Nothing to install.' : 'Run a check first.'}</div>
              )}
            </section>

            <section className="rounded-xl bg-dark-900 border border-dark-700 p-4">
              <div className={`${cardTitle} mb-2`}>Recent runs</div>
              {history.length ? (
                <ul className="space-y-1.5">
                  {history.map((h) => (
                    <li key={h.id} className="text-[11px]">
                      <button
                        onClick={() => setOpenLog(openLog === h.id ? null : h.id)}
                        className="w-full text-left flex items-start gap-2"
                      >
                        <span className={`w-1.5 h-1.5 rounded-full mt-1.5 flex-shrink-0 ${h.status === 'success' ? 'bg-emerald-400' : 'bg-rose-400'}`} />
                        <span className="text-gray-400 whitespace-nowrap">{ago(h.started_at)}</span>
                        <span className="text-gray-300 capitalize">{h.kind}</span>
                        {h.trigger === 'schedule' && <span className="text-gray-500">(scheduled)</span>}
                        <span className="text-gray-400 truncate">{h.summary}</span>
                      </button>
                      {openLog === h.id && h.log && (
                        <pre className="mt-1 p-2 rounded bg-dark-800 text-gray-400 max-h-48 overflow-auto whitespace-pre-wrap">{h.log}</pre>
                      )}
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="text-xs text-gray-500">No runs yet.</div>
              )}
            </section>
          </div>

          <div className="space-y-4">
            {!st.helper_ready && (
              <section className="rounded-xl bg-dark-900 border border-amber-800/60 p-4 space-y-2">
                <div className={`${cardTitle} flex items-center gap-2`}>
                  <KeyRound className="w-3.5 h-3.5" /> Prepare for updates
                </div>
                <p className="text-xs text-gray-400">
                  Installs <code className="text-gray-300">/usr/local/sbin/homeorch-update</code> and a sudoers rule that lets the
                  SSH user run only that helper as root. The sudo password is used once for this and never stored. Leave it empty
                  if the SSH user is root or already has passwordless sudo.
                </p>
                <div className="flex items-center gap-2">
                  <input
                    type="password"
                    autoComplete="off"
                    placeholder="sudo password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    className={`${inputCls} flex-1`}
                  />
                  <button
                    onClick={() => {
                      onPrepare(password);
                      setPassword('');
                    }}
                    disabled={locked}
                    className={btnPrimary}
                  >
                    {busy === `prepare:${row.node_id}` ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <KeyRound className="w-3.5 h-3.5" />}
                    Prepare
                  </button>
                </div>
              </section>
            )}

            <PolicyEditor
              key={JSON.stringify(st.policy)}
              saved={st.policy}
              disabled={locked}
              onSave={onSavePolicy}
            />
          </div>
        </div>
      )}
    </div>
  );
};

interface PolicyEditorProps {
  saved: UpdatePolicy;
  disabled: boolean;
  onSave: (p: UpdatePolicy) => void;
}

/** Keyed by the saved policy, so a background refresh never overwrites edits in progress. */
const PolicyEditor: React.FC<PolicyEditorProps> = ({ saved, disabled, onSave }) => {
  const [policy, setPolicy] = useState<UpdatePolicy>(saved);
  const [heldText, setHeldText] = useState(saved.held_packages.join(', '));

  return (
    <section className="rounded-xl bg-dark-900 border border-dark-700 p-4 space-y-3">
      <div className={cardTitle}>Update policy</div>
      <label className="block text-xs text-gray-400">
        Mode
        <select
          value={policy.mode}
          onChange={(e) => setPolicy({ ...policy, mode: e.target.value as UpdatePolicy['mode'] })}
          className={`${inputCls} w-full mt-1`}
        >
          <option value="manual">Manual: only when I click Update</option>
          <option value="check">Check nightly, install manually</option>
          <option value="install">Check nightly and install in the window</option>
        </select>
      </label>
      {policy.mode === 'install' && (
        <>
          <div className="text-xs text-gray-400">
            Window (3 hours, HomeOrch's time zone)
            <div className="flex flex-wrap items-center gap-1.5 mt-1">
              {WEEKDAYS.map((d) => {
                const on = policy.window_days.includes(d);
                return (
                  <button
                    key={d}
                    onClick={() =>
                      setPolicy({
                        ...policy,
                        window_days: on ? policy.window_days.filter((x) => x !== d) : [...policy.window_days, d],
                      })
                    }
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
                value={policy.window_start}
                onChange={(e) => setPolicy({ ...policy, window_start: e.target.value })}
                className={inputCls}
              />
            </div>
          </div>
          <label className="block text-xs text-gray-400">
            Reboot
            <select
              value={policy.auto_reboot}
              onChange={(e) => setPolicy({ ...policy, auto_reboot: e.target.value as UpdatePolicy['auto_reboot'] })}
              className={`${inputCls} w-full mt-1`}
            >
              <option value="never">Never reboot automatically</option>
              <option value="if_required">Reboot in the window when an update needs it</option>
            </select>
          </label>
        </>
      )}
      <label className="block text-xs text-gray-400">
        Held packages (never upgraded by HomeOrch)
        <input
          value={heldText}
          onChange={(e) => setHeldText(e.target.value)}
          placeholder="e.g. nvidia-driver-550, docker-ce"
          className={`${inputCls} w-full mt-1`}
        />
      </label>
      <button
        onClick={() =>
          onSave({
            ...policy,
            held_packages: heldText
              .split(/[\s,]+/)
              .map((s) => s.trim())
              .filter(Boolean),
          })
        }
        disabled={disabled || (policy.mode === 'install' && !policy.window_days.length)}
        className={btnPrimary}
      >
        <Save className="w-3.5 h-3.5" /> Save policy
      </button>
    </section>
  );
};
