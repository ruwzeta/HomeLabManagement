import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Box,
  Play,
  Square,
  RotateCcw,
  Trash2,
  FileText,
  RefreshCw,
  Server,
  Cpu,
  MemoryStick,
  HardDrive,
  Zap,
  X,
  Radio,
  AlertCircle,
} from 'lucide-react';
import { Node, ContainerInfo, ContainerStats, HostMetrics } from '../types';
import { api, streamText } from '../api';

interface ContainerManagerProps {
  nodes: Node[];
  initialNodeId?: string;
}

const pct = (used?: number | null, total?: number | null) =>
  used != null && total ? Math.min(100, Math.round((used / total) * 100)) : 0;

const Meter: React.FC<{ label: string; value: string; percent: number; icon: React.ReactNode }> = ({
  label,
  value,
  percent,
  icon,
}) => (
  <div className="p-3 rounded-xl bg-dark-900 border border-dark-700">
    <div className="flex items-center justify-between text-[11px] text-gray-400 mb-1.5">
      <span className="flex items-center space-x-1.5">
        {icon}
        <span>{label}</span>
      </span>
      <span className="font-mono text-gray-200">{value}</span>
    </div>
    <div className="w-full h-1.5 rounded-full bg-dark-700 overflow-hidden">
      <div
        className={`h-full ${percent > 90 ? 'bg-rose-500' : percent > 75 ? 'bg-amber-500' : 'bg-cyan-500'}`}
        style={{ width: `${percent}%` }}
      />
    </div>
  </div>
);

export const ContainerManager: React.FC<ContainerManagerProps> = ({ nodes, initialNodeId }) => {
  const [nodeId, setNodeId] = useState<string>(initialNodeId || nodes[0]?.id || '');
  const [containers, setContainers] = useState<ContainerInfo[]>([]);
  const [stats, setStats] = useState<Record<string, ContainerStats>>({});
  const [metrics, setMetrics] = useState<HostMetrics | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [showStopped, setShowStopped] = useState(true);
  const [query, setQuery] = useState('');
  const [logTarget, setLogTarget] = useState<ContainerInfo | null>(null);
  const [logs, setLogs] = useState('');
  const [following, setFollowing] = useState(false);
  const followAbort = useRef<AbortController | null>(null);
  const logRef = useRef<HTMLPreElement>(null);

  const node = nodes.find((n) => n.id === nodeId);

  useEffect(() => {
    if (initialNodeId) setNodeId(initialNodeId);
  }, [initialNodeId]);

  const refresh = useCallback(async () => {
    if (!nodeId) return;
    setLoading(true);
    setError(null);
    const [c, m] = await Promise.allSettled([api.getContainers(nodeId), api.getNodeMetrics(nodeId)]);
    if (c.status === 'fulfilled') setContainers(c.value.containers);
    else {
      setContainers([]);
      setError(c.reason?.message || 'Failed to list containers');
    }
    if (m.status === 'fulfilled') setMetrics(m.value);
    setLoading(false);
    // docker stats takes a couple of seconds; load it without blocking the table.
    api
      .getContainerStats(nodeId)
      .then((s) => setStats(Object.fromEntries(s.map((x) => [x.name, x]))))
      .catch(() => setStats({}));
  }, [nodeId]);

  useEffect(() => {
    setContainers([]);
    setStats({});
    setMetrics(null);
    refresh();
    const timer = setInterval(() => {
      api.getNodeMetrics(nodeId).then(setMetrics).catch(() => undefined);
    }, 10000);
    return () => clearInterval(timer);
  }, [nodeId, refresh]);

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [logs]);

  useEffect(() => () => followAbort.current?.abort(), []);

  const runAction = async (c: ContainerInfo, action: string) => {
    setBusy(`${c.name}:${action}`);
    setError(null);
    try {
      if (action === 'remove') {
        if (!confirm(`Remove container ${c.name}? Its writable layer is lost (volumes are kept).`)) return;
        await api.removeContainer(nodeId, c.name, c.state === 'running');
      } else {
        await api.containerAction(nodeId, c.name, action);
      }
      await refresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  };

  const stopFollowing = () => {
    followAbort.current?.abort();
    followAbort.current = null;
    setFollowing(false);
  };

  const openLogs = async (c: ContainerInfo) => {
    stopFollowing();
    setLogTarget(c);
    setLogs('Loading logs...\n');
    try {
      setLogs(await api.getContainerLogs(nodeId, c.name, 300));
    } catch (err: any) {
      setLogs(`[ERROR] ${err.message}\n`);
    }
  };

  const toggleFollow = async () => {
    if (!logTarget) return;
    if (following) {
      stopFollowing();
      return;
    }
    const controller = new AbortController();
    followAbort.current = controller;
    setFollowing(true);
    setLogs('');
    try {
      await streamText(api.followContainerLogsPath(nodeId, logTarget.name, 100), (chunk) =>
        setLogs((prev) => (prev + chunk).slice(-200000))
      , {}, controller.signal);
    } catch (err: any) {
      if (err.name !== 'AbortError') setLogs((prev) => prev + `\n[ERROR] ${err.message}\n`);
    } finally {
      setFollowing(false);
    }
  };

  const visible = containers.filter(
    (c) =>
      (showStopped || c.state === 'running') &&
      (c.name.toLowerCase().includes(query.toLowerCase()) || c.image.toLowerCase().includes(query.toLowerCase()))
  );
  const runningCount = containers.filter((c) => c.state === 'running').length;

  const stateBadge = (state: string) => {
    const cls =
      state === 'running'
        ? 'bg-emerald-950 text-emerald-400 border-emerald-800'
        : state === 'paused'
        ? 'bg-amber-950 text-amber-400 border-amber-800'
        : state === 'restarting'
        ? 'bg-violet-950 text-violet-400 border-violet-800'
        : 'bg-dark-700 text-gray-400 border-dark-600';
    return <span className={`text-[10px] px-2 py-0.5 rounded-full border font-mono uppercase ${cls}`}>{state}</span>;
  };

  if (!nodes.length) {
    return <div className="p-10 text-center text-sm text-gray-400">Add a node first to manage its containers.</div>;
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center space-x-2">
            <Box className="w-5 h-5 text-cyan-400" />
            <span>Live Containers</span>
          </h1>
          <p className="text-xs text-gray-400 mt-1">
            Every container running on your nodes — including ones not deployed by HomeOrch.
          </p>
        </div>
        <button
          onClick={refresh}
          disabled={loading}
          className="flex items-center space-x-2 px-4 py-2 bg-dark-700 hover:bg-dark-600 text-gray-200 border border-dark-600 rounded-xl text-xs font-semibold transition-all disabled:opacity-50"
        >
          <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          <span>Refresh</span>
        </button>
      </div>

      {/* Node selector */}
      <div className="flex items-center space-x-2 border-b border-dark-700 pb-3 overflow-x-auto">
        {nodes.map((n) => (
          <button
            key={n.id}
            onClick={() => setNodeId(n.id)}
            className={`flex items-center space-x-2 px-3.5 py-2 rounded-xl text-xs font-semibold transition-all whitespace-nowrap ${
              nodeId === n.id
                ? 'bg-cyan-500/20 text-cyan-400 border border-cyan-500/40'
                : 'text-gray-400 hover:text-white hover:bg-dark-700'
            }`}
          >
            <Server className="w-3.5 h-3.5" />
            <span>{n.name}</span>
            <span
              className={`w-1.5 h-1.5 rounded-full ${
                n.status === 'online' ? 'bg-emerald-400' : n.status === 'offline' ? 'bg-rose-500' : 'bg-gray-500'
              }`}
            />
          </button>
        ))}
      </div>

      {/* Host metrics */}
      {metrics && metrics.reachable && (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          <Meter
            label="CPU load (1m)"
            icon={<Cpu className="w-3.5 h-3.5 text-cyan-400" />}
            value={`${metrics.load_1?.toFixed(2) ?? '-'} / ${metrics.cpu_cores ?? '-'} cores`}
            percent={pct(metrics.load_1, metrics.cpu_cores)}
          />
          <Meter
            label="Memory"
            icon={<MemoryStick className="w-3.5 h-3.5 text-cyan-400" />}
            value={`${((metrics.mem_used_mb || 0) / 1024).toFixed(1)} / ${((metrics.mem_total_mb || 0) / 1024).toFixed(1)} GB`}
            percent={pct(metrics.mem_used_mb, metrics.mem_total_mb)}
          />
          <Meter
            label="Disk"
            icon={<HardDrive className="w-3.5 h-3.5 text-cyan-400" />}
            value={`${metrics.disk_used_gb ?? '-'} / ${metrics.disk_total_gb ?? '-'} GB`}
            percent={pct(metrics.disk_used_gb, metrics.disk_total_gb)}
          />
          <div className="p-3 rounded-xl bg-dark-900 border border-dark-700 flex items-center justify-between text-xs">
            <span className="text-gray-400">Containers running</span>
            <span className="text-lg font-bold text-white">
              {runningCount}
              <span className="text-xs text-gray-500 font-normal"> / {containers.length}</span>
            </span>
          </div>
          {metrics.gpus.map((g) => (
            <Meter
              key={g.index}
              label={`GPU ${g.index}: ${g.name}`}
              icon={<Zap className="w-3.5 h-3.5 text-amber-400" />}
              value={`${g.utilization_percent ?? 0}% • ${((g.memory_used_mb || 0) / 1024).toFixed(1)}/${(
                (g.memory_total_mb || 0) / 1024
              ).toFixed(1)} GB • ${g.temperature_c ?? '-'}°C`}
              percent={pct(g.memory_used_mb, g.memory_total_mb)}
            />
          ))}
        </div>
      )}
      {metrics && !metrics.reachable && !error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs">
          Node unreachable: {metrics.error}
        </div>
      )}

      {error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-start space-x-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Filters */}
      <div className="flex flex-col sm:flex-row sm:items-center gap-3">
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Filter by name or image..."
          className="bg-dark-800 border border-dark-700 rounded-xl px-4 py-2 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-cyan-500 w-full sm:w-72"
        />
        <label className="flex items-center space-x-2 text-xs text-gray-300 cursor-pointer">
          <input
            type="checkbox"
            checked={showStopped}
            onChange={(e) => setShowStopped(e.target.checked)}
            className="w-4 h-4 rounded bg-dark-900 border-dark-600"
          />
          <span>Show stopped containers</span>
        </label>
      </div>

      {/* Container table */}
      <div className="rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm text-gray-300">
            <thead className="text-xs uppercase bg-dark-900/80 text-gray-400 border-b border-dark-700 font-mono">
              <tr>
                <th className="px-4 py-3">Container</th>
                <th className="px-4 py-3">State</th>
                <th className="px-4 py-3">CPU / Mem</th>
                <th className="px-4 py-3">Ports</th>
                <th className="px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-dark-700">
              {visible.length === 0 && (
                <tr>
                  <td colSpan={5} className="px-4 py-10 text-center text-xs text-gray-500">
                    {loading ? 'Loading containers...' : 'No containers found on this node.'}
                  </td>
                </tr>
              )}
              {visible.map((c) => {
                const s = stats[c.name];
                const isBusy = busy?.startsWith(`${c.name}:`);
                return (
                  <tr key={c.id} className="hover:bg-dark-700/40">
                    <td className="px-4 py-3">
                      <div className="font-semibold text-white flex items-center space-x-2">
                        <span>{c.name}</span>
                        {c.job_id && (
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-violet-950 text-violet-300 border border-violet-800">
                            job
                          </span>
                        )}
                        {c.compose_project && (
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-dark-900 text-gray-400 border border-dark-700 font-mono">
                            {c.compose_project}
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] text-gray-500 font-mono truncate max-w-xs" title={c.image}>
                        {c.image}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <div>{stateBadge(c.state)}</div>
                      <div className="text-[11px] text-gray-500 mt-1">{c.status}</div>
                    </td>
                    <td className="px-4 py-3 text-xs font-mono">
                      {s ? (
                        <>
                          <div>{s.cpu_percent?.toFixed(1) ?? '-'}% CPU</div>
                          <div className="text-gray-500">{s.mem_usage.split('/')[0]}</div>
                        </>
                      ) : (
                        <span className="text-gray-600">—</span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-[11px] font-mono text-cyan-400 max-w-[220px] truncate" title={c.ports}>
                      {c.ports || '—'}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center justify-end space-x-1">
                        {c.state === 'running' ? (
                          <>
                            <IconButton title="Restart" disabled={isBusy} onClick={() => runAction(c, 'restart')}>
                              <RotateCcw className="w-4 h-4" />
                            </IconButton>
                            <IconButton title="Stop" disabled={isBusy} onClick={() => runAction(c, 'stop')}>
                              <Square className="w-4 h-4" />
                            </IconButton>
                          </>
                        ) : (
                          <IconButton title="Start" disabled={isBusy} onClick={() => runAction(c, 'start')}>
                            <Play className="w-4 h-4" />
                          </IconButton>
                        )}
                        <IconButton title="Logs" onClick={() => openLogs(c)}>
                          <FileText className="w-4 h-4" />
                        </IconButton>
                        <IconButton title="Remove" danger disabled={isBusy} onClick={() => runAction(c, 'remove')}>
                          <Trash2 className="w-4 h-4" />
                        </IconButton>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Logs drawer */}
      {logTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
          <div className="bg-dark-800 border border-dark-700 rounded-2xl max-w-5xl w-full shadow-2xl max-h-[85vh] flex flex-col">
            <div className="flex items-center justify-between p-4 border-b border-dark-700">
              <div>
                <h3 className="text-base font-bold text-white">Logs: {logTarget.name}</h3>
                <span className="text-xs text-gray-400 font-mono">{node?.name}</span>
              </div>
              <div className="flex items-center space-x-2">
                <button
                  onClick={toggleFollow}
                  className={`flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold ${
                    following
                      ? 'bg-emerald-950 text-emerald-400 border border-emerald-800'
                      : 'bg-dark-700 text-gray-200 hover:bg-dark-600'
                  }`}
                >
                  <Radio className={`w-3.5 h-3.5 ${following ? 'animate-pulse' : ''}`} />
                  <span>{following ? 'Following' : 'Follow'}</span>
                </button>
                <button
                  onClick={() => {
                    stopFollowing();
                    setLogTarget(null);
                  }}
                  className="p-1.5 text-gray-400 hover:text-white rounded-lg hover:bg-dark-700"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>
            <pre
              ref={logRef}
              className="flex-1 overflow-auto p-4 bg-dark-900/80 text-[11px] text-gray-200 font-mono whitespace-pre-wrap"
            >
              {logs || '(no output)'}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
};

const IconButton: React.FC<{
  title: string;
  onClick: () => void;
  disabled?: boolean;
  danger?: boolean;
  children: React.ReactNode;
}> = ({ title, onClick, disabled, danger, children }) => (
  <button
    title={title}
    onClick={onClick}
    disabled={disabled}
    className={`p-1.5 rounded-lg transition-colors disabled:opacity-40 ${
      danger ? 'text-rose-400 hover:bg-rose-950/40' : 'text-gray-400 hover:text-white hover:bg-dark-700'
    }`}
  >
    {children}
  </button>
);
