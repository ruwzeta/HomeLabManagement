import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  BrainCircuit,
  Bot,
  Download,
  Trash2,
  RefreshCw,
  FlaskConical,
  Play,
  Square,
  FileText,
  X,
  Radio,
  AlertCircle,
  Zap,
  Plus,
} from 'lucide-react';
import {
  Node,
  Job,
  JobCreate,
  QueueWhen,
  LLMApiKind,
  LLMEndpoint,
  LLMModel,
  ExternalLLMEndpointInput,
  VolumeMapping,
} from '../types';
import { api, streamText } from '../api';

interface AILabProps {
  nodes: Node[];
  onNavigateToPlanner: () => void;
}

const SUGGESTED_MODELS: Partial<Record<LLMApiKind, string[]>> = {
  ollama: ['llama3.2:3b', 'qwen2.5:7b', 'gemma3:12b', 'deepseek-r1:8b', 'mistral:7b', 'nomic-embed-text'],
  llamacpp: [
    'ggml-org/gemma-3-4b-it-GGUF:Q4_K_M',
    'unsloth/Qwen3-8B-GGUF:Q4_K_M',
    'bartowski/Llama-3.2-3B-Instruct-GGUF:Q4_K_M',
    'ggml-org/gpt-oss-20b-GGUF',
  ],
};

const PULL_PLACEHOLDER: Partial<Record<LLMApiKind, string>> = {
  ollama: 'Model to pull, e.g. qwen2.5:7b',
  llamacpp: 'Hugging Face GGUF repo[:quant], e.g. unsloth/Qwen3-8B-GGUF:Q4_K_M',
};

// llama.cpp router model states that hold (or are about to hold) memory.
const isUp = (status?: string | null) => status === 'loaded' || status === 'loading' || status === 'sleeping';

const formatBytes = (n?: number | null) => {
  if (!n) return '-';
  const gb = n / 1024 ** 3;
  return gb >= 1 ? `${gb.toFixed(1)} GB` : `${(n / 1024 ** 2).toFixed(0)} MB`;
};

const inputCls =
  'w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-cyan-500';

// ---------------------------------------------------------------------------
// Local LLMs
// ---------------------------------------------------------------------------

const ExternalEndpointForm: React.FC<{ onAdded: (ep: LLMEndpoint) => void }> = ({ onAdded }) => {
  const [form, setForm] = useState<ExternalLLMEndpointInput>({
    name: 'llama-server',
    base_url: 'http://host.docker.internal:8080',
    api_kind: 'llamacpp',
  });
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setError(null);
    try {
      onAdded(await api.registerLLMEndpoint({ ...form, name: form.name.trim(), base_url: form.base_url.trim() }));
    } catch (e: any) {
      setError(e.message);
    }
  };

  return (
    <div className="p-3 rounded-xl bg-dark-900 border border-dark-700 space-y-2">
      <div className="text-xs font-semibold text-white">Register an existing server</div>
      <p className="text-[11px] text-gray-500">
        For a server HomeOrch did not deploy, e.g. a native llama-server on Windows. Start llama-server without{' '}
        <span className="font-mono">-m</span> (router mode) to pull, load and unload its models here.
      </p>
      <div className="grid grid-cols-1 md:grid-cols-[1fr_2fr_auto_auto] gap-2">
        <input
          value={form.name}
          onChange={(e) => setForm({ ...form, name: e.target.value })}
          placeholder="Name"
          aria-label="Server name"
          className={inputCls}
        />
        <input
          value={form.base_url}
          onChange={(e) => setForm({ ...form, base_url: e.target.value })}
          placeholder="http://192.168.1.20:8080"
          aria-label="Server URL"
          className={inputCls}
        />
        <select
          value={form.api_kind}
          onChange={(e) => setForm({ ...form, api_kind: e.target.value as LLMApiKind })}
          aria-label="API type"
          className="bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-xs text-white"
        >
          <option value="llamacpp">llama.cpp</option>
          <option value="ollama">Ollama</option>
          <option value="openai">OpenAI-compatible</option>
        </select>
        <button
          onClick={submit}
          disabled={!form.name.trim() || !form.base_url.trim()}
          className="px-4 py-2 bg-violet-600 hover:bg-violet-500 text-white rounded-lg text-xs font-semibold disabled:opacity-50"
        >
          Add
        </button>
      </div>
      {error && <div className="text-[11px] text-rose-400">{error}</div>}
    </div>
  );
};

const LLMPanel: React.FC<{ onNavigateToPlanner: () => void }> = ({ onNavigateToPlanner }) => {
  const [endpoints, setEndpoints] = useState<LLMEndpoint[]>([]);
  const [selected, setSelected] = useState<string>('');
  const [models, setModels] = useState<LLMModel[]>([]);
  const [loaded, setLoaded] = useState<any[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [pullName, setPullName] = useState('');
  const [pullLog, setPullLog] = useState('');
  const [pulling, setPulling] = useState(false);
  const [showRegister, setShowRegister] = useState(false);

  const endpoint = endpoints.find((e) => e.service_id === selected);
  const kind = endpoint?.api_kind;
  const canPull = kind === 'ollama' || kind === 'llamacpp';

  const loadEndpoints = useCallback(async () => {
    try {
      const eps = await api.getLLMEndpoints();
      setEndpoints(eps);
      setSelected((prev) => (eps.some((e) => e.service_id === prev) ? prev : eps[0]?.service_id || ''));
    } catch (e: any) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    loadEndpoints();
  }, [loadEndpoints]);

  const onEndpointAdded = (ep: LLMEndpoint) => {
    setShowRegister(false);
    setSelected(ep.service_id);
    loadEndpoints();
  };

  const removeEndpoint = async () => {
    if (!endpoint || !confirm(`Forget ${endpoint.service_name} (${endpoint.base_url})? The server itself is not touched.`)) return;
    try {
      await api.removeLLMEndpoint(endpoint.service_id);
      await loadEndpoints();
    } catch (e: any) {
      setError(e.message);
    }
  };

  const lastRequest = useRef(0);
  const loadModels = useCallback(async () => {
    if (!selected) return;
    // Only the latest request may update state: a slow, unreachable endpoint must not
    // overwrite the list of the one selected after it.
    const id = ++lastRequest.current;
    setLoading(true);
    setError(null);
    try {
      const list = await api.getLLMModels(selected);
      const running = await api.getLLMRunning(selected).catch(() => []);
      if (id !== lastRequest.current) return;
      setModels(list);
      setLoaded(running);
    } catch (e: any) {
      if (id !== lastRequest.current) return;
      setModels([]);
      setError(e.message);
    } finally {
      if (id === lastRequest.current) setLoading(false);
    }
  }, [selected]);

  useEffect(() => {
    loadModels();
  }, [loadModels]);

  // Follow llama.cpp models that are still loading or downloading.
  const busy = models.some((m) => m.status === 'loading' || m.status === 'downloading');
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(loadModels, 3000);
    return () => clearInterval(t);
  }, [busy, loadModels]);

  const toggleLoaded = async (m: LLMModel) => {
    try {
      await api.setLLMModelLoaded(selected, m.name, !isUp(m.status));
      await loadModels();
    } catch (e: any) {
      setError(e.message);
    }
  };

  const pull = async (name: string) => {
    if (!name.trim() || !selected) return;
    setPulling(true);
    setPullLog('');
    try {
      await streamText(api.pullModelPath(selected), (chunk) => setPullLog((p) => (p + chunk).split('\n').slice(-12).join('\n')), {
        method: 'POST',
        body: JSON.stringify({ name: name.trim() }),
      });
      setPullName('');
      await loadModels();
    } catch (e: any) {
      setPullLog((p) => p + `\n[ERROR] ${e.message}`);
    } finally {
      setPulling(false);
    }
  };

  const remove = async (name: string) => {
    if (!confirm(`Delete model ${name} from ${endpoint?.node_name}?`)) return;
    try {
      await api.deleteLLMModel(selected, name);
      await loadModels();
    } catch (e: any) {
      setError(e.message);
    }
  };

  if (!endpoints.length) {
    return (
      <div className="p-6 rounded-2xl bg-dark-800 border border-dark-700 text-sm text-gray-300 space-y-3">
        <div className="flex items-center space-x-2 font-semibold text-white">
          <Bot className="w-5 h-5 text-violet-400" />
          <span>No LLM server deployed yet</span>
        </div>
        <p className="text-xs text-gray-400">
          Enable <span className="text-white">Ollama</span> or <span className="text-white">llama.cpp Server</span> (and
          optionally Open WebUI or vLLM) in the planner, assign it to your GPU node and deploy. Its models can then be
          managed here.
        </p>
        <button
          onClick={onNavigateToPlanner}
          className="px-4 py-2 bg-violet-600 hover:bg-violet-500 text-white rounded-lg text-xs font-semibold"
        >
          Open Planner
        </button>
        <ExternalEndpointForm onAdded={onEndpointAdded} />
      </div>
    );
  }

  return (
    <div className="p-5 rounded-2xl bg-dark-800 border border-dark-700 space-y-4">
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-3">
        <div className="flex items-center space-x-2">
          <Bot className="w-5 h-5 text-violet-400" />
          <h2 className="text-base font-bold text-white">Local LLM Models</h2>
        </div>
        <div className="flex items-center space-x-2">
          <select
            value={selected}
            onChange={(e) => setSelected(e.target.value)}
            className="bg-dark-900 border border-dark-600 rounded-lg px-3 py-1.5 text-xs text-white"
          >
            {endpoints.map((e) => (
              <option key={e.service_id} value={e.service_id}>
                {e.service_name} @ {e.node_name}
              </option>
            ))}
          </select>
          <button
            onClick={loadModels}
            className="p-1.5 text-gray-400 hover:text-white rounded-lg hover:bg-dark-700"
            title="Refresh"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
          {endpoint?.external && (
            <button
              onClick={removeEndpoint}
              className="p-1.5 text-gray-400 hover:text-rose-400 rounded-lg hover:bg-dark-700"
              title="Forget this registered server"
            >
              <X className="w-4 h-4" />
            </button>
          )}
          <button
            onClick={() => setShowRegister((v) => !v)}
            className="p-1.5 text-gray-400 hover:text-white rounded-lg hover:bg-dark-700"
            title="Register an existing server"
          >
            <Plus className="w-4 h-4" />
          </button>
        </div>
      </div>

      {showRegister && <ExternalEndpointForm onAdded={onEndpointAdded} />}

      {endpoint && <div className="text-[11px] font-mono text-gray-500">API: {endpoint.base_url}</div>}

      {error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-start space-x-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {canPull && (
        <div className="space-y-2">
          <div className="flex items-center space-x-2">
            <input
              value={pullName}
              onChange={(e) => setPullName(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && pull(pullName)}
              placeholder={PULL_PLACEHOLDER[kind!]}
              aria-label="Model to pull"
              className={inputCls}
            />
            <button
              onClick={() => pull(pullName)}
              disabled={pulling || !pullName.trim()}
              className="flex items-center space-x-1.5 px-4 py-2 bg-violet-600 hover:bg-violet-500 text-white rounded-lg text-xs font-semibold disabled:opacity-50 whitespace-nowrap"
            >
              <Download className={`w-3.5 h-3.5 ${pulling ? 'animate-bounce' : ''}`} />
              <span>{pulling ? 'Pulling...' : 'Pull'}</span>
            </button>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {(SUGGESTED_MODELS[kind!] || []).map((m) => (
              <button
                key={m}
                onClick={() => setPullName(m)}
                className="text-[10px] font-mono px-2 py-0.5 rounded bg-dark-900 border border-dark-700 text-gray-400 hover:text-violet-300 hover:border-violet-800"
              >
                {m}
              </button>
            ))}
          </div>
          {pullLog && (
            <pre className="p-3 rounded-lg bg-dark-900 border border-dark-700 text-[11px] text-gray-300 font-mono whitespace-pre-wrap">
              {pullLog}
            </pre>
          )}
        </div>
      )}

      <div className="rounded-xl border border-dark-700 overflow-hidden">
        <table className="w-full text-left text-xs text-gray-300">
          <thead className="uppercase bg-dark-900/80 text-gray-400 font-mono">
            <tr>
              <th className="px-4 py-2.5">Model</th>
              <th className="px-4 py-2.5">Params</th>
              <th className="px-4 py-2.5">Quant</th>
              <th className="px-4 py-2.5">Size</th>
              <th className="px-4 py-2.5 text-right" />
            </tr>
          </thead>
          <tbody className="divide-y divide-dark-700">
            {models.length === 0 && (
              <tr>
                <td colSpan={5} className="px-4 py-6 text-center text-gray-500">
                  {loading ? 'Loading...' : 'No models yet — pull one above.'}
                </td>
              </tr>
            )}
            {models.map((m) => {
              const status = m.status ?? (loaded.some((l) => l.name === m.name || l.model === m.name) ? 'loaded' : null);
              return (
                <tr key={m.name}>
                  <td className="px-4 py-2.5 font-mono text-white">
                    {m.name}
                    {status && status !== 'unloaded' && (
                      <span
                        className={`ml-2 text-[10px] px-1.5 py-0.5 rounded border ${
                          status === 'loaded'
                            ? 'bg-emerald-950 text-emerald-400 border-emerald-800'
                            : 'bg-dark-700 text-cyan-300 border-dark-600'
                        }`}
                      >
                        {status}
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-2.5">{m.parameter_size || '-'}</td>
                  <td className="px-4 py-2.5 font-mono">{m.quantization || '-'}</td>
                  <td className="px-4 py-2.5 font-mono">{formatBytes(m.size_bytes)}</td>
                  <td className="px-4 py-2.5 text-right whitespace-nowrap">
                    {kind === 'llamacpp' && (
                      <button
                        onClick={() => toggleLoaded(m)}
                        disabled={m.status === 'downloading' || m.status === 'incomplete'}
                        className="p-1 mr-1 text-cyan-400 hover:bg-cyan-950/40 rounded disabled:opacity-40"
                        title={isUp(m.status) ? 'Unload model' : 'Load model'}
                      >
                        {isUp(m.status) ? <Square className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                      </button>
                    )}
                    {canPull && (
                      <button
                        onClick={() => remove(m.name)}
                        className="p-1 text-rose-400 hover:bg-rose-950/40 rounded"
                        title="Delete model"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Jobs
// ---------------------------------------------------------------------------

const parseEnv = (text: string): Record<string, string> =>
  Object.fromEntries(
    text
      .split('\n')
      .map((l) => l.trim())
      .filter((l) => l && !l.startsWith('#') && l.includes('='))
      .map((l) => [l.slice(0, l.indexOf('=')).trim(), l.slice(l.indexOf('=') + 1)])
  );

const parseVolumes = (text: string): VolumeMapping[] =>
  text
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean)
    .map((l) => {
      const [host_path, container_path, mode] = l.split(':');
      return { host_path, container_path: container_path || host_path, mode: mode === 'ro' ? 'ro' : 'rw' };
    });

const statusCls: Record<string, string> = {
  running: 'bg-cyan-950 text-cyan-400 border-cyan-800',
  queued: 'bg-dark-700 text-gray-300 border-dark-600',
  pending: 'bg-dark-700 text-gray-300 border-dark-600',
  succeeded: 'bg-emerald-950 text-emerald-400 border-emerald-800',
  failed: 'bg-rose-950 text-rose-400 border-rose-800',
  cancelled: 'bg-amber-950 text-amber-400 border-amber-800',
  unknown: 'bg-dark-700 text-gray-400 border-dark-600',
};

const JobsPanel: React.FC<{ nodes: Node[] }> = ({ nodes }) => {
  const gpuNodes = nodes.filter((n) => n.has_gpu);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [form, setForm] = useState({
    name: 'train-run',
    node_id: gpuNodes[0]?.id || nodes[0]?.id || '',
    image: 'pytorch/pytorch:latest',
    command: 'python /workspace/train.py',
    gpus: gpuNodes.length ? 'all' : '',
    shm_size: '8g',
    ipc_host: false,
    when: 'now' as QueueWhen,
    env: 'PYTHONUNBUFFERED=1',
    volumes: './workspace:/workspace\n./datasets:/data:ro\n./checkpoints:/checkpoints',
  });
  const [logJob, setLogJob] = useState<Job | null>(null);
  const [logs, setLogs] = useState('');
  const [following, setFollowing] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const load = useCallback(async () => {
    try {
      setJobs(await api.getJobs());
    } catch (e: any) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const hasRunning = jobs.some((j) => ['queued', 'pending', 'running'].includes(j.status));
  useEffect(() => {
    if (!hasRunning) return;
    const t = setInterval(load, 10000);
    return () => clearInterval(t);
  }, [hasRunning, load]);

  useEffect(() => () => abortRef.current?.abort(), []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    const payload: JobCreate = {
      name: form.name,
      node_id: form.node_id,
      image: form.image,
      command: form.command.trim() ? ['sh', '-c', form.command] : [],
      env: parseEnv(form.env),
      volumes: parseVolumes(form.volumes),
      gpus: form.gpus || null,
      shm_size: form.shm_size || null,
      ipc_host: form.ipc_host,
      when: form.when,
    };
    try {
      const job = await api.createJob(payload);
      if (job.status === 'failed') setError(job.error || 'Job failed to start');
      await load();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  };

  const showLogs = async (job: Job) => {
    abortRef.current?.abort();
    setFollowing(false);
    setLogJob(job);
    setLogs('Loading...');
    try {
      setLogs(await api.getJobLogs(job.id));
    } catch (e: any) {
      setLogs(`[ERROR] ${e.message}`);
    }
  };

  const toggleFollow = async () => {
    if (!logJob) return;
    if (following) {
      abortRef.current?.abort();
      setFollowing(false);
      return;
    }
    const controller = new AbortController();
    abortRef.current = controller;
    setFollowing(true);
    setLogs('');
    try {
      await streamText(api.followJobLogsPath(logJob.id, 200), (c) => setLogs((p) => (p + c).slice(-200000)), {}, controller.signal);
    } catch (e: any) {
      if (e.name !== 'AbortError') setLogs((p) => p + `\n[ERROR] ${e.message}`);
    } finally {
      setFollowing(false);
      load();
    }
  };

  const nodeName = (id: string) => nodes.find((n) => n.id === id)?.name || id;
  const usesQueue = !!form.gpus && nodes.find((n) => n.id === form.node_id)?.gpu_vendor === 'nvidia';

  return (
    <div className="p-5 rounded-2xl bg-dark-800 border border-dark-700 space-y-5">
      <div className="flex items-center justify-between">
        <div className="flex items-center space-x-2">
          <FlaskConical className="w-5 h-5 text-amber-400" />
          <h2 className="text-base font-bold text-white">Training & Batch Jobs</h2>
        </div>
        <button onClick={load} className="p-1.5 text-gray-400 hover:text-white rounded-lg hover:bg-dark-700" title="Refresh">
          <RefreshCw className="w-4 h-4" />
        </button>
      </div>
      <p className="text-xs text-gray-400">
        Run a one-off container (fine-tuning, training, batch inference) on any node. Relative volume paths live under the
        node's deploy directory, so datasets and checkpoints persist after the job ends.
      </p>

      {error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-start space-x-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0" />
          <span className="whitespace-pre-wrap">{error}</span>
        </div>
      )}

      <form onSubmit={submit} className="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div>
          <label className="text-[11px] text-gray-400 block mb-1">Job name</label>
          <input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} className={inputCls} />
        </div>
        <div>
          <label className="text-[11px] text-gray-400 block mb-1">Node</label>
          <select value={form.node_id} onChange={(e) => setForm({ ...form, node_id: e.target.value })} className={inputCls}>
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {n.name} {n.has_gpu ? `— ${n.gpu_info}` : '(CPU only)'}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="text-[11px] text-gray-400 block mb-1">Container image</label>
          <input required value={form.image} onChange={(e) => setForm({ ...form, image: e.target.value })} className={inputCls} />
        </div>
        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="text-[11px] text-gray-400 block mb-1">GPUs</label>
            <select value={form.gpus} onChange={(e) => setForm({ ...form, gpus: e.target.value })} className={inputCls}>
              <option value="">None (CPU)</option>
              <option value="all">All GPUs</option>
              <option value="1">1 GPU</option>
              <option value="2">2 GPUs</option>
              <option value="device=0">GPU 0 only</option>
              <option value="device=1">GPU 1 only</option>
            </select>
          </div>
          <div>
            <label className="text-[11px] text-gray-400 block mb-1">Shared memory</label>
            <input value={form.shm_size} onChange={(e) => setForm({ ...form, shm_size: e.target.value })} placeholder="8g" className={inputCls} />
          </div>
        </div>
        {usesQueue && (
          <div className="md:col-span-2">
            <label htmlFor="job-when" className="text-[11px] text-gray-400 block mb-1">Start</label>
            <select id="job-when" value={form.when} onChange={(e) => setForm({ ...form, when: e.target.value as QueueWhen })} className={inputCls}>
              <option value="now">When the GPU is free</option>
              <option value="overnight">Overnight</option>
            </select>
          </div>
        )}
        <div className="md:col-span-2">
          <label className="text-[11px] text-gray-400 block mb-1">Command (run with sh -c)</label>
          <input value={form.command} onChange={(e) => setForm({ ...form, command: e.target.value })} className={inputCls} />
        </div>
        <div>
          <label className="text-[11px] text-gray-400 block mb-1">Environment (KEY=value per line)</label>
          <textarea rows={3} value={form.env} onChange={(e) => setForm({ ...form, env: e.target.value })} className={inputCls} />
        </div>
        <div>
          <label className="text-[11px] text-gray-400 block mb-1">Volumes (host:container[:ro] per line)</label>
          <textarea rows={3} value={form.volumes} onChange={(e) => setForm({ ...form, volumes: e.target.value })} className={inputCls} />
        </div>
        <div className="md:col-span-2 flex items-center justify-between">
          <label className="flex items-center space-x-2 text-xs text-gray-300 cursor-pointer">
            <input
              type="checkbox"
              checked={form.ipc_host}
              onChange={(e) => setForm({ ...form, ipc_host: e.target.checked })}
              className="w-4 h-4 rounded bg-dark-900 border-dark-600"
            />
            <span>Use host IPC (multi-GPU / NCCL training)</span>
          </label>
          <button
            type="submit"
            disabled={submitting || !form.node_id}
            className="flex items-center space-x-1.5 px-5 py-2 bg-gradient-to-r from-amber-600 to-orange-600 hover:from-amber-500 hover:to-orange-500 text-white rounded-lg text-xs font-semibold disabled:opacity-50"
          >
            <Play className="w-3.5 h-3.5" />
            <span>{submitting ? (usesQueue ? 'Adding to the queue...' : 'Starting (pulling image)...') : usesQueue ? 'Add to GPU queue' : 'Launch Job'}</span>
          </button>
        </div>
      </form>

      <div className="rounded-xl border border-dark-700 overflow-hidden">
        <table className="w-full text-left text-xs text-gray-300">
          <thead className="uppercase bg-dark-900/80 text-gray-400 font-mono">
            <tr>
              <th className="px-4 py-2.5">Job</th>
              <th className="px-4 py-2.5">Node</th>
              <th className="px-4 py-2.5">Status</th>
              <th className="px-4 py-2.5">Started</th>
              <th className="px-4 py-2.5 text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-dark-700">
            {jobs.length === 0 && (
              <tr>
                <td colSpan={5} className="px-4 py-6 text-center text-gray-500">
                  No jobs yet.
                </td>
              </tr>
            )}
            {jobs.map((j) => (
              <tr key={j.id}>
                <td className="px-4 py-2.5">
                  <div className="text-white font-semibold flex items-center space-x-1.5">
                    <span>{j.name}</span>
                    {j.gpus && <Zap className="w-3 h-3 text-amber-400" />}
                  </div>
                  <div className="text-[10px] text-gray-500 font-mono truncate max-w-xs" title={j.image}>
                    {j.image}
                  </div>
                </td>
                <td className="px-4 py-2.5">{nodeName(j.node_id)}</td>
                <td className="px-4 py-2.5">
                  <span className={`text-[10px] px-2 py-0.5 rounded-full border font-mono uppercase ${statusCls[j.status]}`}>
                    {j.status}
                    {j.exit_code != null && j.status === 'failed' ? ` (${j.exit_code})` : ''}
                  </span>
                  {j.status === 'queued' && (
                    <div className="text-[10px] text-gray-500 mt-1">{j.when === 'overnight' ? 'runs overnight' : 'waits for the GPU'}</div>
                  )}
                  {j.error && <div className="text-[10px] text-rose-400 mt-1 truncate max-w-[200px]" title={j.error}>{j.error}</div>}
                </td>
                <td className="px-4 py-2.5 font-mono text-[11px] text-gray-400">
                  {j.started_at ? new Date(j.started_at).toLocaleString() : '-'}
                </td>
                <td className="px-4 py-2.5">
                  <div className="flex items-center justify-end space-x-1">
                    <button onClick={() => showLogs(j)} className="p-1.5 text-gray-400 hover:text-white rounded hover:bg-dark-700" title="Logs">
                      <FileText className="w-3.5 h-3.5" />
                    </button>
                    {['queued', 'pending', 'running'].includes(j.status) && (
                      <button
                        onClick={async () => {
                          await api.cancelJob(j.id).catch((e) => setError(e.message));
                          load();
                        }}
                        className="p-1.5 text-amber-400 hover:bg-amber-950/40 rounded"
                        title="Cancel"
                      >
                        <Square className="w-3.5 h-3.5" />
                      </button>
                    )}
                    <button
                      onClick={async () => {
                        if (!confirm(`Delete job ${j.name}? Its container and logs are removed; mounted outputs are kept.`)) return;
                        await api.deleteJob(j.id).catch((e) => setError(e.message));
                        load();
                      }}
                      className="p-1.5 text-rose-400 hover:bg-rose-950/40 rounded"
                      title="Delete"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {logJob && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
          <div className="bg-dark-800 border border-dark-700 rounded-2xl max-w-5xl w-full shadow-2xl max-h-[85vh] flex flex-col">
            <div className="flex items-center justify-between p-4 border-b border-dark-700">
              <h3 className="text-base font-bold text-white">Job logs: {logJob.name}</h3>
              <div className="flex items-center space-x-2">
                <button
                  onClick={toggleFollow}
                  className={`flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold ${
                    following ? 'bg-emerald-950 text-emerald-400 border border-emerald-800' : 'bg-dark-700 text-gray-200'
                  }`}
                >
                  <Radio className={`w-3.5 h-3.5 ${following ? 'animate-pulse' : ''}`} />
                  <span>{following ? 'Following' : 'Follow'}</span>
                </button>
                <button
                  onClick={() => {
                    abortRef.current?.abort();
                    setLogJob(null);
                  }}
                  className="p-1.5 text-gray-400 hover:text-white rounded-lg hover:bg-dark-700"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>
            <pre className="flex-1 overflow-auto p-4 bg-dark-900/80 text-[11px] text-gray-200 font-mono whitespace-pre-wrap">
              {logs || '(no output yet)'}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
};

export const AILab: React.FC<AILabProps> = ({ nodes, onNavigateToPlanner }) => (
  <div className="space-y-6">
    <div>
      <h1 className="text-xl font-bold text-white flex items-center space-x-2">
        <BrainCircuit className="w-5 h-5 text-violet-400" />
        <span>AI Lab</span>
      </h1>
      <p className="text-xs text-gray-400 mt-1">
        Manage models on your local LLM servers and run GPU training / fine-tuning jobs across the fleet.
      </p>
    </div>
    <LLMPanel onNavigateToPlanner={onNavigateToPlanner} />
    <JobsPanel nodes={nodes} />
  </div>
);
