import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertCircle, BrainCircuit, Container, Gauge, Loader2, Network, RefreshCw } from 'lucide-react';
import { api } from '../api';
import type { GpuMetrics, GpuNode, LoadedModel, QueueView } from '../types';
import { GamingButton } from './GamingBar';
import { GpuQueue } from './GpuQueue';
import { jobProgress, type Gaming } from './useGaming';

const REFRESH_MS = 5000;
const gb = (mb?: number | null) => (mb == null ? '-' : (mb / 1024).toFixed(1));

const Meter: React.FC<{ label: string; value: string; percent: number | null; warnAt?: number }> = ({
  label,
  value,
  percent,
  warnAt = Infinity,
}) => (
  <div>
    <div className="flex justify-between text-xs mb-1.5">
      <span className="text-gray-400">{label}</span>
      <span className="text-gray-100 font-medium tabular-nums">{value}</span>
    </div>
    <div className="h-2 rounded-full bg-dark-900 overflow-hidden">
      <div
        className={`h-full rounded-full transition-[width] duration-500 ${(percent ?? 0) > warnAt ? 'bg-amber-500' : 'bg-cyan-500'}`}
        style={{ width: `${Math.min(100, percent ?? 0)}%` }}
      />
    </div>
  </div>
);

const Card: React.FC<{ gpu: GpuMetrics }> = ({ gpu }) => {
  const { memory_used_mb: used, memory_total_mb: total } = gpu;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <span className="text-sm font-semibold text-white">{gpu.name}</span>
        <span className="text-xs text-gray-400 tabular-nums">
          {gpu.temperature_c != null && `${Math.round(gpu.temperature_c)} °C`}
          {gpu.temperature_c != null && gpu.power_w != null && ' · '}
          {gpu.power_w != null && `${Math.round(gpu.power_w)} W`}
        </span>
      </div>
      <Meter
        label="Memory"
        value={`${gb(used)} of ${gb(total)} GB used`}
        percent={used != null && total ? (100 * used) / total : null}
        warnAt={90}
      />
      <Meter
        label="Load"
        value={gpu.utilization_percent != null ? `${Math.round(gpu.utilization_percent)}%` : 'not reported'}
        percent={gpu.utilization_percent ?? null}
      />
    </div>
  );
};

const Row: React.FC<{ icon: React.ReactNode; name: string; kind: string; right?: React.ReactNode }> = ({
  icon,
  name,
  kind,
  right,
}) => (
  <li className="flex items-center gap-3 py-2.5">
    <span className="text-gray-400 flex-shrink-0">{icon}</span>
    <div className="min-w-0 flex-1">
      <div className="text-sm text-gray-100 truncate" title={name}>
        {name}
      </div>
      <div className="text-xs text-gray-500 truncate">{kind}</div>
    </div>
    {right && <div className="text-xs text-gray-300 whitespace-nowrap">{right}</div>}
  </li>
);

export const Gpu: React.FC<{ gaming: Gaming }> = ({ gaming }) => {
  const [nodes, setNodes] = useState<GpuNode[] | null>(null);
  const [queue, setQueue] = useState<QueueView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [unloading, setUnloading] = useState<string | null>(null);
  const inFlight = useRef(false);

  const refresh = useCallback(async (retry = false) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setLoading(true);
    try {
      const [gpus, view] = await Promise.all([api.getGpus(retry), api.getGpuQueue()]);
      setNodes(gpus);
      setQueue(view);
      setError(null);
    } catch (err: any) {
      setError(err.message || 'Failed to read the GPUs');
    } finally {
      inFlight.current = false;
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    const timer = setInterval(() => refresh(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [refresh, gaming.nodes]);

  const unload = async (model: LoadedModel) => {
    setUnloading(`${model.service_id}/${model.name}`);
    try {
      await api.setLLMModelLoaded(model.service_id, model.name, false);
      await refresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setUnloading(null);
    }
  };

  /** Whether the queue may stop a service to make room for a job. */
  const setLowPriority = async (nodeId: string, name: string, low: boolean) => {
    if (!queue) return;
    const names = (queue.settings.low_priority[nodeId] ?? []).filter((n) => n !== name);
    const low_priority = { ...queue.settings.low_priority, [nodeId]: low ? [...names, name] : names };
    const settings = { ...queue.settings, low_priority };
    setQueue({ ...queue, settings });
    try {
      await api.setGpuQueueSettings(settings);
    } catch (err: any) {
      setQueue(queue);
      setError(err.message);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-2">
            <Gauge className="w-6 h-6 text-cyan-400" />
            GPU
          </h1>
          <p className="text-sm text-gray-400 mt-1">NVIDIA cards in your fleet and what is running on them.</p>
        </div>
        <button
          onClick={() => refresh(true)}
          disabled={loading}
          className="p-2 rounded-lg bg-dark-800 border border-dark-600 text-gray-300 hover:bg-dark-700"
          aria-label="Refresh"
          title="Refresh"
        >
          <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-start gap-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {!nodes && !error && (
        <div className="py-16 flex justify-center text-cyan-400">
          <Loader2 className="w-6 h-6 animate-spin" />
        </div>
      )}

      {nodes?.length === 0 && (
        <div className="p-8 rounded-2xl bg-dark-800 border border-dark-700 text-center space-y-2">
          <p className="text-sm text-gray-200">No NVIDIA GPU found yet.</p>
          <p className="text-xs text-gray-400 max-w-lg mx-auto">
            For the PC HomeOrch runs on, run <code className="text-gray-300">start-homeorch.ps1 -Rebuild</code> once so the
            host agent can read the card, then press refresh. For another machine, open Nodes and choose Discover hardware.
          </p>
        </div>
      )}

      {nodes?.map((node) => {
        const state = gaming.nodes.find((n) => n.node_id === node.node_id) ?? node;
        const empty = !node.jobs.length && !node.containers.length && !node.models.length;
        return (
          <section key={node.node_id} className="rounded-2xl bg-dark-800 border border-dark-700">
            <header className="flex items-center justify-between gap-3 px-5 py-4 border-b border-dark-700">
              <h2 className="text-base font-bold text-white truncate">{node.node_name}</h2>
              {/* With one machine, the button at the top of the page is enough. */}
              {nodes.length > 1 && <GamingButton node={state} gaming={gaming} />}
            </header>
            <div className="grid lg:grid-cols-2 gap-x-8 gap-y-6 p-5">
              <div className="space-y-6">
                {node.gpus.map((g) => (
                  <Card key={g.index} gpu={g} />
                ))}
                {!node.gpus.length && (
                  <p className="text-xs text-amber-300">
                    {node.reachable
                      ? node.gpu_error || 'nvidia-smi reported nothing. Check the NVIDIA driver on this machine.'
                      : `This machine can't be reached: ${node.error}`}
                  </p>
                )}
              </div>
              <div>
                <h3 className="text-xs font-semibold text-gray-400">Running on the GPU</h3>
                {node.reachable && node.error && <p className="mt-2 text-xs text-amber-300">{node.error}</p>}
                {empty && !node.error && (
                  <p className="mt-2 text-sm text-gray-500">Nothing from HomeOrch. Games and other apps aren't listed.</p>
                )}
                <ul className="divide-y divide-dark-700">
                  {node.jobs.map((j) => (
                    <Row
                      key={j.id}
                      icon={<Network className="w-4 h-4" />}
                      name={j.name}
                      kind={j.training ? 'Training' : 'Job'}
                      right={jobProgress(j)}
                    />
                  ))}
                  {node.containers.map((c) => (
                    <Row
                      key={c.name}
                      icon={<Container className="w-4 h-4" />}
                      name={c.name}
                      kind={`Service · ${c.image}`}
                      right={
                        queue && (
                          <label className="flex items-center gap-2 cursor-pointer" title="It starts again when no job needs the GPU">
                            <input
                              type="checkbox"
                              checked={!!queue.settings.low_priority[node.node_id]?.includes(c.name)}
                              onChange={(e) => setLowPriority(node.node_id, c.name, e.target.checked)}
                              className="w-4 h-4 rounded bg-dark-900 border-dark-600"
                            />
                            Stop for queued jobs
                          </label>
                        )
                      }
                    />
                  ))}
                  {node.models.map((m) => {
                    const key = `${m.service_id}/${m.name}`;
                    return (
                      <Row
                        key={key}
                        icon={<BrainCircuit className="w-4 h-4" />}
                        name={m.name}
                        kind={`Model in ${m.service_name}`}
                        right={
                          <span className="flex items-center gap-3">
                            {m.vram_mb != null && <span className="tabular-nums">{gb(m.vram_mb)} GB</span>}
                            {m.can_unload && (
                              <button
                                onClick={() => unload(m)}
                                disabled={unloading === key}
                                className="px-2.5 py-1 rounded-lg bg-dark-900 border border-dark-600 hover:bg-dark-700 disabled:opacity-50"
                              >
                                Unload
                              </button>
                            )}
                          </span>
                        }
                      />
                    );
                  })}
                </ul>
                {queue?.stopped_services[node.node_id] && (
                  <p className="mt-2 text-xs text-gray-400">
                    Stopped to make room for a job: {queue.stopped_services[node.node_id].join(', ')}. Starts again when no
                    job needs the GPU.
                  </p>
                )}
              </div>
            </div>
          </section>
        );
      })}

      {!!nodes?.length && queue && <GpuQueue queue={queue} onChange={setQueue} reload={refresh} onError={setError} />}
    </div>
  );
};
