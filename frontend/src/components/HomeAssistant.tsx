import React, { useCallback, useEffect, useState } from 'react';
import {
  House,
  Play,
  Power,
  PowerOff,
  RotateCw,
  RefreshCw,
  ExternalLink,
  Settings2,
  DatabaseBackup,
  CloudDownload,
  Loader2,
  AlertCircle,
  X,
  Cpu,
  MemoryStick,
  Usb,
  Download,
  Trash2,
  Calendar,
} from 'lucide-react';
import { api } from '../api';
import { HomeAssistantDashboard } from './HomeAssistantDashboard';
import type {
  HomeAssistantBackup,
  HomeAssistantBackupSchedule,
  HomeAssistantConfig,
  HomeAssistantStatus,
  HomeAssistantUsbDevice,
  HomeAssistantVmAction,
  Node,
  Weekday,
} from '../types';

const WEEKDAYS: Weekday[] = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
const DEFAULT_SCHEDULE: HomeAssistantBackupSchedule = {
  enabled: false,
  days: ['sun'],
  time: '03:30',
  keep_last: 5,
};

const REFRESH_MS = 15000;

const card = 'rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden';
const cardHeader = 'px-5 py-3 border-b border-dark-700 flex items-center justify-between';
const cardTitle = 'text-xs font-semibold tracking-wider uppercase text-gray-400';
const btn =
  'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
const btnPrimary = `${btn} bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20`;
const btnDanger = `${btn} bg-rose-500/10 text-rose-300 border-rose-500/30 hover:bg-rose-500/20`;
const inputCls =
  'w-full px-3 py-2 rounded-lg bg-dark-900 border border-dark-600 text-sm text-gray-200 focus:outline-none focus:border-cyan-500';

const VM_CONFIRM: Partial<Record<HomeAssistantVmAction, string>> = {
  shutdown: 'Shut down Home Assistant? Your automations stop until you start it again.',
  reboot: 'Reboot the Home Assistant VM?',
  destroy: 'Force off the VM? This cuts the power immediately, like pulling the plug. Use Shut down unless it is stuck.',
};

export const HomeAssistant: React.FC<{ nodes: Node[] }> = ({ nodes }) => {
  const [cfg, setCfg] = useState<HomeAssistantConfig | null>(null);
  const [status, setStatus] = useState<HomeAssistantStatus | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      setStatus(await api.getHomeAssistantStatus());
    } catch (err: any) {
      setError(err.message || 'Failed to load Home Assistant status');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    api
      .getHomeAssistantConfig()
      .then((c) => {
        setCfg(c);
        if (!c.node_id || !c.has_token) setShowSettings(true);
      })
      .catch((err) => setError(err.message));
    refresh();
    const t = setInterval(refresh, REFRESH_MS);
    return () => clearInterval(t);
  }, [refresh]);

  const run = async (key: string, fn: () => Promise<{ message?: string }>, confirmText?: string) => {
    if (confirmText && !confirm(confirmText)) return;
    setBusy(key);
    setError(null);
    try {
      setNotice((await fn()).message || null);
      await refresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  };

  const vm = status?.vm;
  const ha = status?.ha;
  const running = vm?.state === 'running';
  const updates = ha?.updates || [];

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-3">
            <House className="w-6 h-6 text-cyan-400" />
            Home Assistant
            {ha?.reachable && (
              <span className="text-xs font-mono px-2 py-0.5 rounded-full bg-cyan-950 text-cyan-400 border border-cyan-800">
                {ha.version}
              </span>
            )}
          </h1>
          <p className="text-sm text-gray-400 mt-1">
            The Home Assistant OS VM{vm?.node_name ? ` on ${vm.node_name}` : ''}: your devices and Chromecasts, power, updates and backups.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {cfg?.url && (
            <a href={cfg.url} target="_blank" rel="noreferrer" className={btnPrimary}>
              <ExternalLink className="w-3.5 h-3.5" /> Open Home Assistant
            </a>
          )}
          <button onClick={() => setShowSettings((v) => !v)} className={btnNeutral}>
            <Settings2 className="w-3.5 h-3.5" /> Settings
          </button>
          <button onClick={refresh} className="p-2 rounded-lg bg-dark-800 border border-dark-700 text-gray-300 hover:bg-dark-700" title="Refresh">
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-start gap-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0 mt-px" />
          <span className="flex-1">{error}</span>
          <button onClick={() => setError(null)}>
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}
      {notice && !error && (
        <div className="p-3 rounded-xl bg-emerald-950/30 border border-emerald-800/60 text-emerald-300 text-xs flex items-center gap-2">
          <span className="flex-1">{notice}</span>
          <button onClick={() => setNotice(null)}>
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {showSettings && cfg && (
        <SettingsCard
          nodes={nodes}
          initial={cfg}
          onSave={async (value) => {
            const saved = await api.saveHomeAssistantConfig(value);
            setCfg(saved);
            setShowSettings(false);
            setNotice('Saved Home Assistant settings');
            await refresh();
          }}
        />
      )}

      {!status && !error && (
        <div className="flex items-center gap-2 text-gray-400 text-sm py-12 justify-center">
          <Loader2 className="w-4 h-4 animate-spin" /> Checking Home Assistant…
        </div>
      )}

      {status && (
        <div className="grid gap-6 lg:grid-cols-2">
          <section className={card}>
            <div className={cardHeader}>
              <h2 className={cardTitle}>Virtual machine · {cfg?.vm_name}</h2>
              {vm?.state && <StatePill state={vm.state} />}
            </div>
            <div className="p-5 space-y-4">
              {vm?.error ? (
                <p className="text-sm text-amber-300">{vm.error}</p>
              ) : (
                <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm text-gray-300">
                  <span className="flex items-center gap-1.5">
                    <Cpu className="w-4 h-4 text-gray-500" /> {vm?.vcpus ?? '—'} vCPU
                  </span>
                  <span className="flex items-center gap-1.5">
                    <MemoryStick className="w-4 h-4 text-gray-500" /> {vm?.memory_mb ? `${vm.memory_mb / 1024} GB` : '—'}
                  </span>
                  <span className="text-gray-400">{vm?.autostart ? 'Starts on boot' : 'Does not start on boot'}</span>
                </div>
              )}
              <div className="flex flex-wrap gap-2">
                {!running && (
                  <button disabled={!!busy} onClick={() => run('vm:start', () => api.homeAssistantVmAction('start'))} className={btnPrimary}>
                    {busy === 'vm:start' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />} Start
                  </button>
                )}
                {running &&
                  (
                    [
                      ['shutdown', 'Shut down', Power, btnNeutral],
                      ['reboot', 'Reboot', RotateCw, btnNeutral],
                      ['destroy', 'Force off', PowerOff, btnDanger],
                    ] as const
                  ).map(([action, label, Icon, cls]) => (
                    <button
                      key={action}
                      disabled={!!busy}
                      onClick={() => run(`vm:${action}`, () => api.homeAssistantVmAction(action), VM_CONFIRM[action])}
                      className={cls}
                    >
                      {busy === `vm:${action}` ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Icon className="w-3.5 h-3.5" />} {label}
                    </button>
                  ))}
              </div>
            </div>
          </section>

          <section className={card}>
            <div className={cardHeader}>
              <h2 className={cardTitle}>Home Assistant{ha?.location_name ? ` · ${ha.location_name}` : ''}</h2>
              {ha?.reachable && (
                <button
                  disabled={!!busy}
                  onClick={() =>
                    run('backup', api.createHomeAssistantBackup, 'Create a full backup now? It can take a few minutes.')
                  }
                  className={btnNeutral}
                >
                  {busy === 'backup' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <DatabaseBackup className="w-3.5 h-3.5" />}{' '}
                  Create backup
                </button>
              )}
            </div>
            <div className="p-5 space-y-3">
              {!ha?.reachable ? (
                <p className="text-sm text-amber-300">{ha?.error}</p>
              ) : updates.length === 0 ? (
                <p className="text-sm text-emerald-300">
                  Everything is up to date{ha.safe_mode ? ' (running in safe mode)' : ''}.
                </p>
              ) : (
                updates.map((u) => (
                  <div key={u.entity_id} className="flex items-center gap-3 p-3 rounded-xl bg-dark-900 border border-dark-700">
                    <CloudDownload className="w-4 h-4 text-cyan-400 flex-shrink-0" />
                    <div className="flex-1 min-w-0">
                      <div className="text-sm text-gray-200 truncate">{u.title}</div>
                      <div className="text-xs text-gray-500 font-mono">
                        {u.installed_version} → {u.latest_version}
                        {u.release_url && (
                          <a href={u.release_url} target="_blank" rel="noreferrer" className="ml-2 text-cyan-400 hover:underline font-sans">
                            Release notes
                          </a>
                        )}
                      </div>
                    </div>
                    <button
                      disabled={!!busy || u.in_progress}
                      onClick={() =>
                        run(
                          `update:${u.entity_id}`,
                          () => api.installHomeAssistantUpdate(u.entity_id),
                          `Install ${u.title} ${u.latest_version}? Home Assistant may restart.`
                        )
                      }
                      className={btnPrimary}
                    >
                      {busy === `update:${u.entity_id}` || u.in_progress ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : null}
                      {u.in_progress ? 'Installing…' : 'Install'}
                    </button>
                  </div>
                ))
              )}
            </div>
          </section>

          {ha?.reachable && cfg && (
            <BackupsCard
              cfg={cfg}
              onConfigChange={setCfg}
              onError={setError}
              onNotice={setNotice}
            />
          )}

          {ha?.reachable && cfg?.url && <HomeAssistantDashboard haUrl={cfg.url} onError={setError} onNotice={setNotice} />}

          <UsbCard busy={busy} run={run} />
        </div>
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------

const BackupsCard: React.FC<{
  cfg: HomeAssistantConfig;
  onConfigChange: (cfg: HomeAssistantConfig) => void;
  onError: (msg: string | null) => void;
  onNotice: (msg: string | null) => void;
}> = ({ cfg, onConfigChange, onError, onNotice }) => {
  const [backups, setBackups] = useState<HomeAssistantBackup[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [newName, setNewName] = useState('');
  const [showSchedule, setShowSchedule] = useState(false);
  const [sched, setSched] = useState<HomeAssistantBackupSchedule>(cfg.backup_schedule || DEFAULT_SCHEDULE);

  useEffect(() => {
    setSched(cfg.backup_schedule || DEFAULT_SCHEDULE);
  }, [cfg.backup_schedule]);

  const load = useCallback(async () => {
    setLoading(true);
    setListError(null);
    try {
      setBackups((await api.getHomeAssistantBackups()).backups);
    } catch (err: any) {
      setListError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const totalSize = (backups || []).reduce((acc, b) => acc + (b.size_mb || 0), 0);

  const toggleDay = (d: Weekday) => {
    const next = sched.days.includes(d) ? sched.days.filter((x) => x !== d) : [...sched.days, d];
    setSched({ ...sched, days: WEEKDAYS.filter((w) => next.includes(w)) });
  };

  const createBackup = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setBusy('create');
    onError(null);
    try {
      const res = await api.createHomeAssistantBackup(newName.trim());
      onNotice(res.message);
      setNewName('');
      await load();
    } catch (err: any) {
      onError(err.message);
    } finally {
      setBusy(null);
    }
  };

  const deleteBackup = async (b: HomeAssistantBackup) => {
    if (!confirm(`Delete backup "${b.name}" (${b.slug}) from Home Assistant?`)) return;
    setBusy(`del:${b.slug}`);
    onError(null);
    try {
      const res = await api.deleteHomeAssistantBackup(b.slug);
      onNotice(res.message);
      await load();
    } catch (err: any) {
      onError(err.message);
    } finally {
      setBusy(null);
    }
  };

  const pruneBackups = async () => {
    const keep = Math.max(1, sched.keep_last || 5);
    if (!confirm(`Keep the ${keep} newest Home Assistant backups and delete older ones?`)) return;
    setBusy('prune');
    onError(null);
    try {
      const res = await api.pruneHomeAssistantBackups(keep);
      onNotice(res.message);
      await load();
    } catch (err: any) {
      onError(err.message);
    } finally {
      setBusy(null);
    }
  };

  const saveSchedule = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setBusy('schedule');
    onError(null);
    try {
      const saved = await api.saveHomeAssistantBackupSchedule(sched);
      onConfigChange(saved);
      onNotice('Saved Home Assistant backup schedule.');
      setShowSchedule(false);
    } catch (err: any) {
      onError(err.message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className={`${card} lg:col-span-2`}>
      <div className={cardHeader}>
        <div className="flex items-center gap-3">
          <h2 className={cardTitle}>Home Assistant Backups</h2>
          {backups && (
            <span className="text-xs text-gray-400 font-mono">
              {backups.length} snapshot{backups.length === 1 ? '' : 's'} · {totalSize.toFixed(1)} MB
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <button onClick={() => setShowSchedule((v) => !v)} className={btnNeutral}>
            <Calendar className="w-3.5 h-3.5" />
            {sched.enabled ? `Scheduled (${sched.time})` : 'Schedule & retention'}
          </button>
          {backups && backups.length > Math.max(1, sched.keep_last || 5) && (
            <button onClick={pruneBackups} disabled={!!busy} className={btnNeutral}>
              {busy === 'prune' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Trash2 className="w-3.5 h-3.5" />}
              Keep last {Math.max(1, sched.keep_last || 5)}
            </button>
          )}
          <button onClick={load} disabled={loading} className={btnNeutral}>
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
          </button>
        </div>
      </div>

      <div className="p-5 space-y-4">
        <form onSubmit={createBackup} className="flex flex-wrap items-center gap-2">
          <input
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="Optional backup label (e.g. Pre-upgrade snapshot)"
            aria-label="Backup name"
            className="flex-1 min-w-[220px] px-3 py-1.5 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200 focus:outline-none focus:border-cyan-500"
          />
          <button type="submit" disabled={!!busy} className={btnPrimary}>
            {busy === 'create' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <DatabaseBackup className="w-3.5 h-3.5" />}
            Create full backup
          </button>
        </form>

        {showSchedule && (
          <form onSubmit={saveSchedule} className="p-4 rounded-xl bg-dark-900 border border-dark-700 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <label className="flex items-center gap-2 text-xs text-gray-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={sched.enabled}
                  onChange={(e) => setSched({ ...sched, enabled: e.target.checked })}
                  className="accent-cyan-400"
                />
                Enable automatic scheduled backups
              </label>
              <div className="flex items-center gap-3">
                <label className="flex items-center gap-1.5 text-xs text-gray-400">
                  Time
                  <input
                    type="time"
                    value={sched.time}
                    onChange={(e) => setSched({ ...sched, time: e.target.value })}
                    className="px-2 py-1 rounded bg-dark-800 border border-dark-600 text-xs text-gray-200"
                  />
                </label>
                <label className="flex items-center gap-1.5 text-xs text-gray-400">
                  Keep last
                  <input
                    type="number"
                    min={0}
                    max={100}
                    value={sched.keep_last}
                    onChange={(e) => setSched({ ...sched, keep_last: Math.max(0, parseInt(e.target.value, 10) || 0) })}
                    className="w-16 px-2 py-1 rounded bg-dark-800 border border-dark-600 text-xs text-gray-200"
                  />
                </label>
              </div>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap gap-1.5">
                {WEEKDAYS.map((d) => {
                  const active = sched.days.includes(d);
                  return (
                    <button
                      type="button"
                      key={d}
                      onClick={() => toggleDay(d)}
                      className={`px-2.5 py-1 rounded-lg text-xs border uppercase ${
                        active
                          ? 'bg-cyan-500/15 text-cyan-300 border-cyan-500/40'
                          : 'bg-dark-800 text-gray-400 border-dark-600'
                      }`}
                    >
                      {d}
                    </button>
                  );
                })}
              </div>
              <button type="submit" disabled={busy === 'schedule'} className={btnPrimary}>
                {busy === 'schedule' && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                Save schedule
              </button>
            </div>
          </form>
        )}

        {listError && <p className="text-xs text-amber-300">{listError}</p>}
        {backups?.length === 0 && <p className="text-sm text-gray-400">No backups stored on Home Assistant yet.</p>}
        {backups && backups.length > 0 && (
          <div className="grid gap-2 sm:grid-cols-2">
            {backups.map((b) => (
              <div key={b.slug} className="flex items-center gap-3 p-3 rounded-xl bg-dark-900 border border-dark-700">
                <DatabaseBackup className="w-4 h-4 text-cyan-400 flex-shrink-0" />
                <div className="flex-1 min-w-0">
                  <div className="text-sm text-gray-200 truncate">{b.name}</div>
                  <div className="text-xs text-gray-500 font-mono truncate">
                    {b.date ? b.date.slice(0, 16).replace('T', ' ') : b.slug} · {b.type} · {b.size_mb.toFixed(1)} MB
                    {b.protected ? ' · encrypted' : ''}
                  </div>
                </div>
                <a
                  href={api.homeAssistantBackupDownloadUrl(b.slug)}
                  className={btnNeutral}
                  title={`Download ${b.name}`}
                >
                  <Download className="w-3.5 h-3.5" />
                </a>
                <button
                  disabled={!!busy}
                  onClick={() => deleteBackup(b)}
                  className={btnDanger}
                  title={`Delete ${b.name}`}
                >
                  {busy === `del:${b.slug}` ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Trash2 className="w-3.5 h-3.5" />}
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
};

// ---------------------------------------------------------------------------

const UsbCard: React.FC<{
  busy: string | null;
  run: (key: string, fn: () => Promise<{ message?: string }>, confirmText?: string) => Promise<void>;
}> = ({ busy, run }) => {
  const [devices, setDevices] = useState<HomeAssistantUsbDevice[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  // Loaded on demand rather than on the 15 s refresh: it is two SSH commands.
  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setDevices((await api.getHomeAssistantUsb()).devices);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const toggle = (d: HomeAssistantUsbDevice) => {
    const action = d.attached ? 'detach' : 'attach';
    run(
      `usb:${d.id}`,
      async () => {
        const res = await api.homeAssistantUsbAction(d.id, action);
        await load();
        return res;
      },
      d.attached
        ? `Detach ${d.name || d.id} from the VM? Home Assistant loses access to it.`
        : `Pass ${d.name || d.id} through to the VM? The node itself can no longer use it.`
    );
  };

  return (
    <section className={`${card} lg:col-span-2`}>
      <div className={cardHeader}>
        <h2 className={cardTitle}>USB passthrough</h2>
        <button onClick={load} disabled={loading} className={btnNeutral}>
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> Rescan
        </button>
      </div>
      <div className="p-5 space-y-3">
        <p className="text-xs text-gray-500">
          Pass a Bluetooth dongle through to Home Assistant. If govee2mqtt is running and already provides a Govee sensor like the
          H5179, disable the duplicate entities the Govee Bluetooth integration creates for it. Devices stay attached across VM restarts.
        </p>
        {error && <p className="text-sm text-amber-300">{error}</p>}
        {devices?.length === 0 && <p className="text-sm text-gray-400">No USB devices found on the node.</p>}
        {devices?.map((d) => (
          <div key={d.id} className="flex items-center gap-3 p-3 rounded-xl bg-dark-900 border border-dark-700">
            <Usb className={`w-4 h-4 flex-shrink-0 ${d.attached ? 'text-cyan-400' : 'text-gray-500'}`} />
            <div className="flex-1 min-w-0">
              <div className="text-sm text-gray-200 truncate">{d.name || 'Unknown device'}</div>
              <div className="text-xs text-gray-500 font-mono">{d.id}</div>
            </div>
            <button disabled={!!busy} onClick={() => toggle(d)} className={d.attached ? btnNeutral : btnPrimary}>
              {busy === `usb:${d.id}` && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              {d.attached ? 'Detach' : 'Attach to VM'}
            </button>
          </div>
        ))}
      </div>
    </section>
  );
};

// ---------------------------------------------------------------------------

const StatePill: React.FC<{ state: string }> = ({ state }) => {
  const style =
    state === 'running'
      ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30'
      : state === 'shut off'
        ? 'bg-dark-700 text-gray-400 border-dark-600'
        : 'bg-amber-500/10 text-amber-300 border-amber-500/30';
  return <span className={`text-[11px] px-2 py-0.5 rounded-full border ${style}`}>{state}</span>;
};

const SettingsCard: React.FC<{
  nodes: Node[];
  initial: HomeAssistantConfig;
  onSave: (cfg: HomeAssistantConfig) => Promise<void>;
}> = ({ nodes, initial, onSave }) => {
  const [form, setForm] = useState<HomeAssistantConfig>({ ...initial, token: '' });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const node = nodes.find((n) => n.id === form.node_id);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await onSave({ ...form, url: form.url || (node ? `http://${node.hostname}` : '') });
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={submit} className={card}>
      <div className={cardHeader}>
        <h2 className={cardTitle}>Connection</h2>
      </div>
      <div className="p-5 grid gap-4 md:grid-cols-2">
        <label className="space-y-1">
          <span className="text-xs text-gray-400">Node running the VM</span>
          <select value={form.node_id || ''} onChange={(e) => setForm({ ...form, node_id: e.target.value || null })} className={inputCls}>
            <option value="">Choose a node…</option>
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {n.name} ({n.hostname})
              </option>
            ))}
          </select>
        </label>
        <label className="space-y-1">
          <span className="text-xs text-gray-400">VM name (virsh)</span>
          <input value={form.vm_name} onChange={(e) => setForm({ ...form, vm_name: e.target.value })} className={inputCls} />
        </label>
        <label className="space-y-1">
          <span className="text-xs text-gray-400">Home Assistant URL</span>
          <input
            value={form.url}
            onChange={(e) => setForm({ ...form, url: e.target.value })}
            placeholder={node ? `http://${node.hostname}` : 'http://10.0.0.178'}
            className={inputCls}
          />
        </label>
        <label className="space-y-1">
          <span className="text-xs text-gray-400">Long-lived access token</span>
          <input
            type="password"
            value={form.token || ''}
            onChange={(e) => setForm({ ...form, token: e.target.value })}
            placeholder={initial.has_token ? 'Saved. Leave empty to keep it' : 'Paste a token from Home Assistant'}
            autoComplete="off"
            className={inputCls}
          />
        </label>
        <p className="md:col-span-2 text-xs text-gray-500">
          Create the token in Home Assistant: click your name (bottom left) → Security → Long-lived access tokens → Create
          token. The node's SSH user must be in the <code className="text-gray-300">libvirt</code> group to control the VM.
        </p>
        {error && <p className="md:col-span-2 text-xs text-rose-300">{error}</p>}
        <div className="md:col-span-2 flex justify-end">
          <button type="submit" disabled={saving} className={btnPrimary}>
            {saving && <Loader2 className="w-3.5 h-3.5 animate-spin" />} Save
          </button>
        </div>
      </div>
    </form>
  );
};
