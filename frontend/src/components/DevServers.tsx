import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  SquareTerminal,
  Play,
  Square,
  RotateCcw,
  FileText,
  ExternalLink,
  Plus,
  Pencil,
  Trash2,
  BookmarkPlus,
  Folder,
  Lock,
  Loader2,
  RefreshCw,
  X,
  AlertCircle,
  Unplug,
  Eye,
  EyeOff,
  Clock,
  Cpu,
  MemoryStick,
} from 'lucide-react';
import { api } from '../api';
import type {
  DevServer,
  DevServerProfile,
  DevServerProfileInput,
  DevServersResponse,
  HostAgentStatus,
} from '../types';

const REFRESH_MS = 5000;

const formatUptime = (s: number | null) => {
  if (s == null) return '—';
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
  return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`;
};

/** Same host the dashboard was opened on, so links work from this PC and from the LAN. */
const urlFor = (port: number) => `http://${window.location.hostname}:${port}`;
const viewingLocally = () => ['localhost', '127.0.0.1', '::1', '[::1]'].includes(window.location.hostname);

const KIND_STYLE: Record<string, string> = {
  dev: 'bg-cyan-500/10 text-cyan-300 border-cyan-500/30',
  wsl: 'bg-violet-500/10 text-violet-300 border-violet-500/30',
  other: 'bg-dark-700 text-gray-300 border-dark-600',
  docker: 'bg-blue-500/10 text-blue-300 border-blue-500/30',
  system: 'bg-dark-700 text-gray-500 border-dark-600',
};

type LogTarget = { kind: 'server'; id: number; title: string } | { kind: 'profile'; id: string; title: string };

const emptyForm: DevServerProfileInput = { name: '', cwd: '', command: '', port: null, env: {} };

export const DevServers: React.FC = () => {
  const [data, setData] = useState<DevServersResponse | null>(null);
  const [showAll, setShowAll] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [logTarget, setLogTarget] = useState<LogTarget | null>(null);
  const [form, setForm] = useState<{ id?: string; value: DevServerProfileInput } | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      setData(await api.getDevServers(showAll));
      setError(null);
    } catch (err: any) {
      setError(err.message || 'Failed to load dev servers');
    } finally {
      setLoading(false);
    }
  }, [showAll]);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, REFRESH_MS);
    return () => clearInterval(t);
  }, [refresh]);

  const run = async (key: string, fn: () => Promise<{ message?: string } | void>) => {
    setBusy(key);
    setError(null);
    try {
      const res = await fn();
      if (res && res.message) setNotice(res.message);
      await refresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  };

  const stopServer = (s: DevServer) => {
    const label = `${s.framework}${s.project ? ` (${s.project})` : ''} on :${s.ports.map((p) => p.port).join(', :')}`;
    if (!confirm(`Stop ${label}?\n\nThis ends the whole process tree (e.g. npm and its child), PID ${s.pid}.`)) return;
    run(`stop:${s.pid}`, () => api.devServerAction(s.pid, 'stop'));
  };

  const restartServer = (s: DevServer) => {
    if (
      !s.managed &&
      !confirm(
        'Restart this server?\n\nIt will be stopped and started again from the same folder with the same command. ' +
          "After the restart it runs in the background under HomeOrch: its output shows up in Logs here, not in the terminal you started it from."
      )
    )
      return;
    run(`restart:${s.pid}`, () => api.devServerAction(s.pid, 'restart'));
  };

  const saveFromServer = (s: DevServer) =>
    setForm({
      value: {
        name: s.project ? `${s.project} (${s.framework})` : s.framework,
        cwd: s.cwd || '',
        command: s.command,
        port: s.ports[0]?.port ?? null,
        env: {},
      },
    });

  const agent = data?.agent;
  const servers = data?.servers || [];
  const profiles = data?.profiles || [];
  const devCount = servers.filter((s) => s.kind === 'dev' || s.kind === 'wsl').length;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-3">
            <SquareTerminal className="w-6 h-6 text-cyan-400" />
            Dev Servers
            {agent?.reachable && (
              <span className="text-xs font-mono px-2 py-0.5 rounded-full bg-cyan-950 text-cyan-400 border border-cyan-800">
                {devCount} running
              </span>
            )}
          </h1>
          <p className="text-sm text-gray-400 mt-1">
            Everything listening on a port on {agent?.hostname || 'the host machine'}: open, stop, restart, or save it to
            start with one click next time.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <AgentBadge agent={agent} />
          <button
            onClick={() => setShowAll((v) => !v)}
            className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium bg-dark-800 border border-dark-700 text-gray-300 hover:bg-dark-700"
            title="Also show other apps, Docker Desktop and system services listening on ports"
          >
            {showAll ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
            {showAll ? 'Dev servers only' : 'All listening ports'}
          </button>
          <button
            onClick={refresh}
            className="p-2 rounded-lg bg-dark-800 border border-dark-700 text-gray-300 hover:bg-dark-700"
            title="Refresh"
          >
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

      {!data && !error && (
        <div className="flex items-center gap-2 text-gray-400 text-sm py-12 justify-center">
          <Loader2 className="w-4 h-4 animate-spin" /> Looking for dev servers…
        </div>
      )}

      {agent && !agent.reachable && <AgentOffline agent={agent} />}

      {agent?.reachable && (
        <>
          {/* Running */}
          <section className="rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden">
            <div className="px-5 py-3 border-b border-dark-700 flex items-center justify-between">
              <h2 className="text-xs font-semibold tracking-wider uppercase text-gray-400">Running now</h2>
              <span className="text-[11px] text-gray-500">refreshes every {REFRESH_MS / 1000}s</span>
            </div>
            {servers.length === 0 ? (
              <div className="px-5 py-10 text-center text-sm text-gray-500">
                No dev servers are listening right now. Start one in a terminal (e.g. <code className="text-gray-300">npm run dev</code>)
                or from a saved server below.
              </div>
            ) : (
              <div className="divide-y divide-dark-700">
                {servers.map((s) => (
                  <ServerRow
                    key={s.pid}
                    s={s}
                    busy={busy}
                    onStop={() => stopServer(s)}
                    onRestart={() => restartServer(s)}
                    onLogs={() => setLogTarget({ kind: 'server', id: s.pid, title: `${s.framework} · ${s.project || s.pid}` })}
                    onSave={() => saveFromServer(s)}
                  />
                ))}
              </div>
            )}
          </section>

          {/* Saved */}
          <section className="rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden">
            <div className="px-5 py-3 border-b border-dark-700 flex items-center justify-between">
              <h2 className="text-xs font-semibold tracking-wider uppercase text-gray-400">Saved servers</h2>
              <button
                onClick={() => setForm({ value: { ...emptyForm } })}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-cyan-500/10 text-cyan-300 border border-cyan-500/30 hover:bg-cyan-500/20"
              >
                <Plus className="w-3.5 h-3.5" /> Add server
              </button>
            </div>
            {profiles.length === 0 ? (
              <div className="px-5 py-8 text-center text-sm text-gray-500">
                Save the servers you run often (folder + command) to start and stop them from here. Use{' '}
                <BookmarkPlus className="inline w-3.5 h-3.5 -mt-0.5" /> on a running server to save it.
              </div>
            ) : (
              <div className="divide-y divide-dark-700">
                {profiles.map((p) => (
                  <ProfileRow
                    key={p.id}
                    p={p}
                    busy={busy}
                    onStart={() => run(`pstart:${p.id}`, () => api.devProfileAction(p.id, 'start'))}
                    onStop={() => run(`pstop:${p.id}`, () => api.devProfileAction(p.id, 'stop'))}
                    onLogs={() => setLogTarget({ kind: 'profile', id: p.id, title: p.name })}
                    onEdit={() =>
                      setForm({ id: p.id, value: { name: p.name, cwd: p.cwd, command: p.command, port: p.port, env: p.env || {} } })
                    }
                    onDelete={() => {
                      if (confirm(`Delete saved server "${p.name}"? A running instance keeps running.`))
                        run(`pdel:${p.id}`, () => api.deleteDevProfile(p.id));
                    }}
                  />
                ))}
              </div>
            )}
          </section>
        </>
      )}

      {logTarget && <LogsModal target={logTarget} onClose={() => setLogTarget(null)} />}
      {form && (
        <ProfileModal
          initial={form.value}
          editing={!!form.id}
          onClose={() => setForm(null)}
          onSave={async (value) => {
            if (form.id) await api.updateDevProfile(form.id, value);
            else await api.createDevProfile(value);
            setForm(null);
            setNotice(`Saved "${value.name}"`);
            await refresh();
          }}
        />
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------

const AgentBadge: React.FC<{ agent?: HostAgentStatus }> = ({ agent }) => {
  if (!agent) return null;
  return agent.reachable ? (
    <span
      className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs bg-dark-900 border border-dark-700 text-gray-300"
      title={`Host agent ${agent.version || ''} at ${agent.url}`}
    >
      <span className="w-2 h-2 rounded-full bg-emerald-500" />
      {agent.hostname} · {agent.platform}
    </span>
  ) : (
    <span className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs bg-rose-950/40 border border-rose-800 text-rose-300">
      <span className="w-2 h-2 rounded-full bg-rose-500" />
      Agent offline
    </span>
  );
};

const AgentOffline: React.FC<{ agent: HostAgentStatus }> = ({ agent }) => (
  <div className="rounded-2xl bg-dark-800 border border-amber-800/60 p-6 space-y-3">
    <div className="flex items-center gap-2 text-amber-300 font-semibold">
      <Unplug className="w-5 h-5" /> The host agent isn't reachable
    </div>
    <p className="text-sm text-gray-300">
      HomeOrch runs inside a container, so it needs the small HomeOrch agent running directly on your PC to see dev
      servers. <span className="text-gray-100">start-homeorch.ps1</span> starts it automatically. Run{' '}
      <code className="px-1.5 py-0.5 rounded bg-dark-900 text-cyan-300">.\start-homeorch.ps1</code> (or double-click{' '}
      <span className="text-gray-100">Start-HomeOrch.cmd</span>) again, then refresh.
    </p>
    <p className="text-xs text-gray-500 font-mono break-all">
      {agent.url} — {agent.error}
    </p>
  </div>
);

const IconButton: React.FC<{
  title: string;
  onClick: () => void;
  disabled?: boolean;
  spinning?: boolean;
  tone?: 'default' | 'danger' | 'go';
  children: React.ReactNode;
}> = ({ title, onClick, disabled, spinning, tone = 'default', children }) => {
  const tones = {
    default: 'text-gray-300 hover:bg-dark-700 hover:text-white',
    danger: 'text-rose-300 hover:bg-rose-950/50',
    go: 'text-emerald-300 hover:bg-emerald-950/50',
  };
  return (
    <button
      title={title}
      aria-label={title}
      onClick={onClick}
      disabled={disabled}
      className={`p-2 rounded-lg border border-dark-700 bg-dark-900 disabled:opacity-30 disabled:cursor-not-allowed ${tones[tone]}`}
    >
      {spinning ? <Loader2 className="w-4 h-4 animate-spin" /> : children}
    </button>
  );
};

const ServerRow: React.FC<{
  s: DevServer;
  busy: string | null;
  onStop: () => void;
  onRestart: () => void;
  onLogs: () => void;
  onSave: () => void;
}> = ({ s, busy, onStop, onRestart, onLogs, onSave }) => {
  const remote = !viewingLocally();
  return (
    <div className={`px-5 py-4 flex flex-col lg:flex-row lg:items-center gap-3 ${s.kind === 'system' ? 'opacity-60' : ''}`}>
      {/* Ports */}
      <div className="flex flex-wrap gap-1.5 lg:w-40 flex-shrink-0">
        {s.ports.map((p) => {
          const unreachable = remote && p.local_only;
          return (
            <a
              key={p.port}
              href={unreachable ? undefined : urlFor(p.port)}
              target="_blank"
              rel="noreferrer"
              title={
                p.local_only
                  ? `Listening on ${p.addresses.join(', ')}: only reachable from the host itself`
                  : `Listening on ${p.addresses.join(', ')}`
              }
              className={`inline-flex items-center gap-1 px-2 py-1 rounded-md font-mono text-sm border ${
                unreachable
                  ? 'border-dark-600 text-gray-500 cursor-not-allowed'
                  : 'border-cyan-700/60 text-cyan-300 hover:bg-cyan-500/10'
              }`}
            >
              :{p.port}
              {p.local_only ? <Lock className="w-3 h-3 opacity-60" /> : <ExternalLink className="w-3 h-3 opacity-60" />}
            </a>
          );
        })}
      </div>

      {/* Identity */}
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="font-semibold text-gray-100">{s.framework}</span>
          {s.project && (
            <span className="flex items-center gap-1 text-sm text-gray-300">
              <Folder className="w-3.5 h-3.5 text-gray-500" />
              {s.project}
            </span>
          )}
          {s.kind !== 'dev' && (
            <span className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded border ${KIND_STYLE[s.kind]}`}>
              {s.kind === 'wsl' ? 'WSL' : s.kind}
            </span>
          )}
          {s.managed && (
            <span className="text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded border bg-emerald-500/10 text-emerald-300 border-emerald-500/30">
              managed
            </span>
          )}
        </div>
        <div className="mt-1 text-xs font-mono text-gray-500 truncate" title={`${s.command}\n${s.cwd || ''}`}>
          {s.command || s.process}
        </div>
        {s.cwd && (
          <div className="text-[11px] text-gray-600 truncate" title={s.cwd}>
            {s.cwd}
          </div>
        )}
      </div>

      {/* Stats */}
      <div className="flex items-center gap-4 text-xs text-gray-400 font-mono flex-shrink-0">
        <span className="flex items-center gap-1" title="Uptime">
          <Clock className="w-3.5 h-3.5" />
          {formatUptime(s.uptime_seconds)}
        </span>
        <span className="flex items-center gap-1 w-14" title="CPU (whole process tree)">
          <Cpu className="w-3.5 h-3.5" />
          {s.cpu_percent.toFixed(0)}%
        </span>
        <span className="flex items-center gap-1 w-20" title="Memory (whole process tree)">
          <MemoryStick className="w-3.5 h-3.5" />
          {s.memory_mb >= 1024 ? `${(s.memory_mb / 1024).toFixed(1)}G` : `${Math.round(s.memory_mb)}M`}
        </span>
        <span className="text-gray-600 w-16" title="Process ID">
          {s.pid}
        </span>
      </div>

      {/* Actions */}
      <div className="flex items-center justify-end gap-1.5 flex-shrink-0 lg:w-44">
        <IconButton title={s.has_logs ? 'Logs' : 'Logs are available after a restart from HomeOrch'} onClick={onLogs} disabled={!s.has_logs}>
          <FileText className="w-4 h-4" />
        </IconButton>
        {!s.profile_id && (
          <IconButton title="Save as a saved server" onClick={onSave} disabled={!s.restartable}>
            <BookmarkPlus className="w-4 h-4" />
          </IconButton>
        )}
        <IconButton
          title="Restart"
          onClick={onRestart}
          disabled={!s.restartable || !!busy}
          spinning={busy === `restart:${s.pid}`}
        >
          <RotateCcw className="w-4 h-4" />
        </IconButton>
        <IconButton
          title="Stop"
          tone="danger"
          onClick={onStop}
          disabled={!s.stoppable || !!busy}
          spinning={busy === `stop:${s.pid}`}
        >
          <Square className="w-4 h-4" />
        </IconButton>
      </div>
    </div>
  );
};

const ProfileRow: React.FC<{
  p: DevServerProfile;
  busy: string | null;
  onStart: () => void;
  onStop: () => void;
  onLogs: () => void;
  onEdit: () => void;
  onDelete: () => void;
}> = ({ p, busy, onStart, onStop, onLogs, onEdit, onDelete }) => (
  <div className="px-5 py-4 flex flex-col md:flex-row md:items-center gap-3">
    <div className="flex items-center gap-3 flex-1 min-w-0">
      <span
        className={`w-2.5 h-2.5 rounded-full flex-shrink-0 ${p.running ? 'bg-emerald-500' : 'bg-dark-600'}`}
        title={p.running ? 'Running' : 'Stopped'}
      />
      <div className="min-w-0">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-gray-100">{p.name}</span>
          {p.port && (
            <a
              href={p.running ? urlFor(p.port) : undefined}
              target="_blank"
              rel="noreferrer"
              className={`font-mono text-xs px-1.5 py-0.5 rounded border ${
                p.running ? 'border-cyan-700/60 text-cyan-300 hover:bg-cyan-500/10' : 'border-dark-600 text-gray-500'
              }`}
            >
              :{p.port}
            </a>
          )}
          {p.running && !p.managed && (
            <span className="text-[11px] text-amber-400" title="Something outside HomeOrch is using this port">
              port in use elsewhere
            </span>
          )}
        </div>
        <div className="text-xs font-mono text-gray-500 truncate" title={p.command}>
          {p.command}
        </div>
        <div className="text-[11px] text-gray-600 truncate" title={p.cwd}>
          {p.cwd}
        </div>
      </div>
    </div>
    <div className="flex items-center gap-1.5 flex-shrink-0">
      {p.managed ? (
        <IconButton title="Stop" tone="danger" onClick={onStop} disabled={!!busy} spinning={busy === `pstop:${p.id}`}>
          <Square className="w-4 h-4" />
        </IconButton>
      ) : (
        <IconButton title="Start" tone="go" onClick={onStart} disabled={!!busy || p.running} spinning={busy === `pstart:${p.id}`}>
          <Play className="w-4 h-4" />
        </IconButton>
      )}
      <IconButton title="Logs" onClick={onLogs}>
        <FileText className="w-4 h-4" />
      </IconButton>
      <IconButton title="Edit" onClick={onEdit}>
        <Pencil className="w-4 h-4" />
      </IconButton>
      <IconButton title="Delete" tone="danger" onClick={onDelete} disabled={!!busy}>
        <Trash2 className="w-4 h-4" />
      </IconButton>
    </div>
  </div>
);

const LogsModal: React.FC<{ target: LogTarget; onClose: () => void }> = ({ target, onClose }) => {
  const [text, setText] = useState('Loading…');
  const [follow, setFollow] = useState(true);
  const ref = useRef<HTMLPreElement>(null);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const t =
          target.kind === 'server' ? await api.getDevServerLogs(target.id) : await api.getDevProfileLogs(target.id);
        if (alive) setText(t || '(no output yet)');
      } catch (err: any) {
        if (alive) setText(`Couldn't load logs: ${err.message}`);
      }
    };
    load();
    const t = follow ? setInterval(load, 2000) : undefined;
    return () => {
      alive = false;
      if (t) clearInterval(t);
    };
  }, [target, follow]);

  useEffect(() => {
    if (follow && ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [text, follow]);

  return (
    <div className="fixed inset-0 z-[60] bg-black/70 flex items-center justify-center p-4" onClick={onClose}>
      <div
        className="w-full max-w-5xl max-h-[85vh] flex flex-col rounded-2xl bg-dark-800 border border-dark-700 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-5 py-3 border-b border-dark-700 flex items-center justify-between">
          <div className="font-semibold text-gray-100 flex items-center gap-2">
            <FileText className="w-4 h-4 text-cyan-400" /> {target.title}
          </div>
          <div className="flex items-center gap-2">
            <label className="flex items-center gap-1.5 text-xs text-gray-400 cursor-pointer">
              <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
              Follow
            </label>
            <button onClick={onClose} className="p-1.5 rounded-lg hover:bg-dark-700 text-gray-400" aria-label="Close">
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>
        <pre ref={ref} className="flex-1 overflow-auto p-4 text-xs font-mono text-gray-300 whitespace-pre-wrap bg-dark-900 rounded-b-2xl">
          {text}
        </pre>
      </div>
    </div>
  );
};

const ProfileModal: React.FC<{
  initial: DevServerProfileInput;
  editing: boolean;
  onClose: () => void;
  onSave: (v: DevServerProfileInput) => Promise<void>;
}> = ({ initial, editing, onClose, onSave }) => {
  const [v, setV] = useState(initial);
  const [envText, setEnvText] = useState(
    Object.entries(initial.env || {})
      .map(([k, val]) => `${k}=${val}`)
      .join('\n')
  );
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setErr(null);
    const env: Record<string, string> = {};
    for (const line of envText.split('\n')) {
      const m = line.match(/^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/);
      if (m) env[m[1]] = m[2];
    }
    try {
      await onSave({ ...v, name: v.name.trim(), cwd: v.cwd.trim(), command: v.command.trim(), env });
    } catch (ex: any) {
      setErr(ex.message);
      setSaving(false);
    }
  };

  const input = 'w-full px-3 py-2 rounded-lg bg-dark-900 border border-dark-700 text-sm text-gray-100 focus:outline-none focus:border-cyan-600';

  return (
    <div className="fixed inset-0 z-[60] bg-black/70 flex items-center justify-center p-4" onClick={onClose}>
      <form
        onSubmit={submit}
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-xl rounded-2xl bg-dark-800 border border-dark-700 shadow-2xl"
      >
        <div className="px-5 py-3 border-b border-dark-700 flex items-center justify-between">
          <div className="font-semibold text-gray-100">{editing ? 'Edit saved server' : 'Save a dev server'}</div>
          <button type="button" onClick={onClose} className="p-1.5 rounded-lg hover:bg-dark-700 text-gray-400" aria-label="Close">
            <X className="w-4 h-4" />
          </button>
        </div>
        <div className="p-5 space-y-4">
          <label className="block space-y-1">
            <span className="text-xs text-gray-400">Name</span>
            <input className={input} value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} placeholder="CreateRHlytics web" required />
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-gray-400">Project folder on the host</span>
            <input
              className={`${input} font-mono`}
              value={v.cwd}
              onChange={(e) => setV({ ...v, cwd: e.target.value })}
              placeholder="C:\Users\you\Documents\Code\my-app"
              required
            />
          </label>
          <label className="block space-y-1">
            <span className="text-xs text-gray-400">Command</span>
            <input
              className={`${input} font-mono`}
              value={v.command}
              onChange={(e) => setV({ ...v, command: e.target.value })}
              placeholder="npm run dev"
              required
            />
          </label>
          <div className="grid grid-cols-3 gap-3">
            <label className="block space-y-1">
              <span className="text-xs text-gray-400">Port (optional)</span>
              <input
                className={`${input} font-mono`}
                type="number"
                min={1}
                max={65535}
                value={v.port ?? ''}
                onChange={(e) => setV({ ...v, port: e.target.value ? Number(e.target.value) : null })}
                placeholder="5173"
              />
            </label>
            <label className="block space-y-1 col-span-2">
              <span className="text-xs text-gray-400">Environment (KEY=value per line, optional)</span>
              <textarea className={`${input} font-mono h-[38px] min-h-[38px]`} value={envText} onChange={(e) => setEnvText(e.target.value)} placeholder="PORT=5173" />
            </label>
          </div>
          {err && <div className="text-xs text-rose-300">{err}</div>}
        </div>
        <div className="px-5 py-3 border-t border-dark-700 flex justify-end gap-2">
          <button type="button" onClick={onClose} className="px-4 py-2 rounded-lg text-sm text-gray-300 hover:bg-dark-700">
            Cancel
          </button>
          <button
            type="submit"
            disabled={saving}
            className="px-4 py-2 rounded-lg text-sm font-medium bg-cyan-600 hover:bg-cyan-500 text-white disabled:opacity-50 flex items-center gap-2"
          >
            {saving && <Loader2 className="w-4 h-4 animate-spin" />} Save
          </button>
        </div>
      </form>
    </div>
  );
};
