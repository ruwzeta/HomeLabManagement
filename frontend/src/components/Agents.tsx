import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Bot,
  Loader2,
  RefreshCw,
  AlertCircle,
  X,
  ExternalLink,
  KeyRound,
  Rocket,
  Send,
  Square,
  MessageSquarePlus,
  Wrench,
  Info,
  Check,
  Copy,
  LogIn,
} from 'lucide-react';
import { api, streamText } from '../api';
import { Markdown } from './Markdown';
import type {
  AgentChatRecord,
  ChatGPTLoginRecord,
  AgentDashboardLogin,
  AgentInfo,
  AgentStatus,
  CloudProvider,
  LLMEndpoint,
  LLMModel,
  Node,
} from '../types';

const STATUS_REFRESH_MS = 15000;

const ABOUT: Record<string, string> = {
  'hermes-agent':
    'Nous Research\'s agent with long-term memory, skills and tools. It runs its own gateway; HomeOrch chats through its API and keeps each conversation as a Hermes session.',
  'pi-agent':
    'The pi coding agent, sandboxed in a container. It reads, writes and runs commands only inside its workspace folder (pi-agent/workspace in the node\'s deploy folder).',
};

type ChatItem =
  | { role: 'user'; text: string }
  | { role: 'assistant'; text: string }
  | { role: 'tool'; name: string; detail: string }
  | { role: 'notice'; text: string }
  | { role: 'error'; text: string };

const newSessionId = () => {
  const rand =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID().replace(/-/g, '').slice(0, 16)
      : Math.random().toString(36).slice(2, 18);
  return `homeorch-${rand}`;
};

const sessionKey = (serviceId: string) => `homeorch:agent-session:${serviceId}`;

const loadSession = (serviceId: string) => {
  try {
    return localStorage.getItem(sessionKey(serviceId)) || '';
  } catch {
    return '';
  }
};

const saveSession = (serviceId: string, id: string) => {
  try {
    localStorage.setItem(sessionKey(serviceId), id);
  } catch {
    // Storage unavailable: the chat still works, it just won't survive a reload.
  }
};

interface AgentsProps {
  nodes: Node[];
  onNavigateToDeploy: () => void;
}

export const Agents: React.FC<AgentsProps> = ({ nodes, onNavigateToDeploy }) => {
  const [agents, setAgents] = useState<AgentInfo[] | null>(null);
  const [statuses, setStatuses] = useState<Record<string, AgentStatus | 'loading' | { error: string }>>({});
  const [endpoints, setEndpoints] = useState<LLMEndpoint[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [chatWith, setChatWith] = useState<string | null>(null);

  const refreshStatuses = useCallback(async (list: AgentInfo[]) => {
    await Promise.all(
      list
        .filter((a) => a.placed)
        .map(async (a) => {
          try {
            const s = await api.getAgentStatus(a.service_id);
            setStatuses((prev) => ({ ...prev, [a.service_id]: s }));
          } catch (err: any) {
            setStatuses((prev) => ({ ...prev, [a.service_id]: { error: err.message } }));
          }
        })
    );
  }, []);

  const refresh = useCallback(async () => {
    try {
      const [list, eps] = await Promise.all([api.getAgents(), api.getLLMEndpoints().catch(() => [])]);
      setAgents(list);
      setEndpoints(eps);
      setError(null);
      setStatuses((prev) => {
        const next = { ...prev };
        list.forEach((a) => {
          if (a.placed && !next[a.service_id]) next[a.service_id] = 'loading';
          if (!a.placed) delete next[a.service_id];
        });
        return next;
      });
      await refreshStatuses(list);
    } catch (err: any) {
      setError(err.message || 'Failed to load agents');
    }
  }, [refreshStatuses]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  useEffect(() => {
    if (!agents) return;
    const t = setInterval(() => refreshStatuses(agents), STATUS_REFRESH_MS);
    return () => clearInterval(t);
  }, [agents, refreshStatuses]);

  const place = async (agent: AgentInfo, nodeId: string) => {
    setError(null);
    try {
      const existing = (await api.getAllocations()).find((a) => a.service_id === agent.service_id);
      await api.saveAllocation({
        service_id: agent.service_id,
        node_id: nodeId,
        enabled: true,
        port_overrides: existing?.port_overrides ?? {},
        env_overrides: existing?.env_overrides ?? {},
        volume_overrides: existing?.volume_overrides ?? {},
      });
      const node = nodes.find((n) => n.id === nodeId);
      setNotice(`${agent.name} is placed on ${node?.name ?? nodeId}. Deploy that node to start it.`);
      await refresh();
    } catch (err: any) {
      setError(err.message);
    }
  };

  const chatAgent = agents?.find((a) => a.service_id === chatWith) ?? null;

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-3">
            <Bot className="w-6 h-6 text-cyan-400" />
            Agents
          </h1>
          <p className="text-sm text-gray-400 mt-1">
            Hermes Agent and the Pi coding agent on your network: place and deploy them, choose the model they use, and
            chat with them.
          </p>
        </div>
        <button
          onClick={refresh}
          className="self-start md:self-auto p-2 rounded-lg bg-dark-800 border border-dark-700 text-gray-300 hover:bg-dark-700"
          title="Refresh"
        >
          <RefreshCw className="w-4 h-4" />
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-start gap-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0 mt-px" />
          <span className="flex-1">{error}</span>
          <button onClick={() => setError(null)} aria-label="Dismiss">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}
      {notice && !error && (
        <div className="p-3 rounded-xl bg-emerald-950/30 border border-emerald-800/60 text-emerald-300 text-xs flex items-center gap-2">
          <span className="flex-1">{notice}</span>
          <button onClick={() => setNotice(null)} aria-label="Dismiss">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {!agents && !error && (
        <div className="flex items-center gap-2 text-gray-400 text-sm py-12 justify-center">
          <Loader2 className="w-4 h-4 animate-spin" /> Loading agents…
        </div>
      )}

      {agents && (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
          {agents.map((agent) => (
            <AgentCard
              key={agent.service_id}
              agent={agent}
              status={statuses[agent.service_id]}
              nodes={nodes}
              endpoints={endpoints}
              chatting={chatWith === agent.service_id}
              onPlace={(nodeId) => place(agent, nodeId)}
              onDeploy={onNavigateToDeploy}
              onChat={() => setChatWith(agent.service_id)}
              onModelSaved={(message) => {
                setNotice(message);
                refreshStatuses([agent]);
              }}
              onError={setError}
            />
          ))}
        </div>
      )}

      {chatAgent && chatAgent.placed && (
        <ChatPanel key={chatAgent.service_id} agent={chatAgent} onClose={() => setChatWith(null)} />
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------

const StatusPill: React.FC<{ agent: AgentInfo; status?: AgentStatus | 'loading' | { error: string } }> = ({
  agent,
  status,
}) => {
  let label = 'Not placed';
  let style = 'bg-dark-700 text-gray-400 border-dark-600';
  if (agent.placed) {
    if (!status || status === 'loading') {
      label = 'Checking…';
    } else if ('error' in status) {
      label = 'Unreachable';
      style = 'bg-rose-500/10 text-rose-300 border-rose-500/30';
    } else if (status.healthy) {
      label = 'Ready';
      style = 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30';
    } else if (status.container === 'running') {
      label = 'Starting';
      style = 'bg-amber-500/10 text-amber-300 border-amber-500/30';
    } else if (status.container) {
      label = status.container[0].toUpperCase() + status.container.slice(1);
      style = 'bg-rose-500/10 text-rose-300 border-rose-500/30';
    } else {
      label = 'Not deployed';
      style = 'bg-amber-500/10 text-amber-300 border-amber-500/30';
    }
  }
  return <span className={`text-[11px] px-2 py-0.5 rounded-full border ${style}`}>{label}</span>;
};

interface AgentCardProps {
  agent: AgentInfo;
  status?: AgentStatus | 'loading' | { error: string };
  nodes: Node[];
  endpoints: LLMEndpoint[];
  chatting: boolean;
  onPlace: (nodeId: string) => void;
  onDeploy: () => void;
  onChat: () => void;
  onModelSaved: (message: string) => void;
  onError: (message: string) => void;
}

const AgentCard: React.FC<AgentCardProps> = ({
  agent,
  status,
  nodes,
  endpoints,
  chatting,
  onPlace,
  onDeploy,
  onChat,
  onModelSaved,
  onError,
}) => {
  const [nodeId, setNodeId] = useState('');
  const [login, setLogin] = useState<AgentDashboardLogin | null>(null);
  const [copied, setCopied] = useState(false);
  const live = status && status !== 'loading' && !('error' in status) ? status : null;
  const statusError = status && status !== 'loading' && 'error' in status ? status.error : null;
  const running = live?.container === 'running';

  const showLogin = async () => {
    if (login) {
      setLogin(null);
      return;
    }
    try {
      setLogin(await api.getAgentDashboardLogin(agent.service_id));
    } catch (err: any) {
      onError(err.message);
    }
  };

  const copyPassword = async () => {
    if (!login) return;
    try {
      await navigator.clipboard.writeText(login.password);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard blocked (plain http on a LAN IP): the password is visible to copy by hand.
    }
  };

  return (
    <section
      className={`rounded-2xl bg-dark-800 border overflow-hidden ${chatting ? 'border-cyan-500/50' : 'border-dark-700'}`}
    >
      <div className="px-5 py-4 border-b border-dark-700 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <h2 className="text-base font-semibold text-white">{agent.name}</h2>
            <StatusPill agent={agent} status={status} />
            {live?.version && <span className="text-[11px] text-gray-500 font-mono">v{live.version}</span>}
          </div>
          <p className="text-xs text-gray-400 mt-1">{ABOUT[agent.service_id]}</p>
        </div>
      </div>

      <div className="px-5 py-4 space-y-4 text-sm">
        {!agent.placed ? (
          <div className="space-y-2">
            <label className="block text-xs text-gray-400" htmlFor={`place-${agent.service_id}`}>
              Choose the machine to run it on
            </label>
            <div className="flex flex-col sm:flex-row gap-2">
              <select
                id={`place-${agent.service_id}`}
                value={nodeId}
                onChange={(e) => setNodeId(e.target.value)}
                className="flex-1 min-w-0 bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-gray-200"
              >
                <option value="">Select a node…</option>
                {nodes.map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.name} ({n.hostname}, {n.ram_gb} GB RAM)
                  </option>
                ))}
              </select>
              <button
                disabled={!nodeId}
                onClick={() => onPlace(nodeId)}
                className="px-3 py-2 rounded-lg text-xs font-medium bg-cyan-500/10 text-cyan-300 border border-cyan-500/30 hover:bg-cyan-500/20 disabled:opacity-40"
              >
                Place here
              </button>
            </div>
          </div>
        ) : (
          <>
            <dl className="grid grid-cols-[auto,1fr] gap-x-4 gap-y-1 text-xs">
              <dt className="text-gray-500">Node</dt>
              <dd className="text-gray-200 flex items-center gap-2 flex-wrap">
                {agent.node_name}
                <select
                  value=""
                  onChange={(e) => {
                    const target = nodes.find((n) => n.id === e.target.value);
                    if (
                      target &&
                      confirm(
                        `Move ${agent.name} to ${target.name}?\n\nDeploy ${target.name} to start it there, then redeploy ${agent.node_name} to remove the old copy. Its data folder doesn't move with it.`
                      )
                    )
                      onPlace(target.id);
                  }}
                  aria-label="Move to another node"
                  className="appearance-none w-auto bg-transparent text-gray-500 hover:text-gray-300 hover:underline text-xs border-0 p-0 cursor-pointer"
                >
                  <option value="">Move…</option>
                  {nodes
                    .filter((n) => n.id !== agent.node_id)
                    .map((n) => (
                      <option key={n.id} value={n.id}>
                        {n.name}
                      </option>
                    ))}
                </select>
              </dd>
              {agent.api_url && (
                <>
                  <dt className="text-gray-500">API</dt>
                  <dd className="text-gray-200 font-mono break-all">{agent.api_url}</dd>
                </>
              )}
              <dt className="text-gray-500">Model</dt>
              <dd className="text-gray-200 break-all">
                {live?.model ? (
                  <>
                    <span className="font-mono">{live.model}</span>
                    {live.base_url && <span className="text-gray-500"> at {live.base_url}</span>}
                  </>
                ) : (
                  <span className="text-gray-500">Not chosen yet</span>
                )}
              </dd>
            </dl>

            {(live?.detail || statusError) && (
              <p className="text-xs text-amber-300 flex items-start gap-1.5">
                <Info className="w-3.5 h-3.5 mt-px flex-shrink-0" />
                {statusError || live?.detail}
              </p>
            )}

            <div className="flex flex-wrap gap-2">
              {live && !live.container && (
                <button
                  onClick={onDeploy}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-emerald-500/10 text-emerald-300 border border-emerald-500/30 hover:bg-emerald-500/20"
                >
                  <Rocket className="w-3.5 h-3.5" /> Deploy {agent.node_name}
                </button>
              )}
              <button
                onClick={onChat}
                disabled={!live?.healthy}
                title={live?.healthy ? undefined : 'Available once the agent is ready'}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-cyan-500/10 text-cyan-300 border border-cyan-500/30 hover:bg-cyan-500/20 disabled:opacity-40"
              >
                <MessageSquarePlus className="w-3.5 h-3.5" /> Chat
              </button>
              {agent.dashboard_url && (
                <>
                  <a
                    href={agent.dashboard_url}
                    target="_blank"
                    rel="noreferrer"
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-dark-700 text-gray-200 border border-dark-600 hover:bg-dark-600"
                  >
                    <ExternalLink className="w-3.5 h-3.5" /> Dashboard
                  </a>
                  <button
                    onClick={showLogin}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-dark-700 text-gray-200 border border-dark-600 hover:bg-dark-600"
                  >
                    <KeyRound className="w-3.5 h-3.5" /> {login ? 'Hide sign-in' : 'Sign-in'}
                  </button>
                </>
              )}
            </div>

            {login && (
              <div className="rounded-lg bg-dark-900 border border-dark-600 px-3 py-2 text-xs space-y-1">
                <div>
                  <span className="text-gray-500">User </span>
                  <span className="font-mono text-gray-200">{login.username}</span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-gray-500">Password </span>
                  <span className="font-mono text-gray-200 break-all">{login.password}</span>
                  <button onClick={copyPassword} className="text-gray-400 hover:text-gray-200" title="Copy">
                    {copied ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                  </button>
                </div>
              </div>
            )}

            {running && (
              <ModelPicker agent={agent} endpoints={endpoints} current={live} onSaved={onModelSaved} onError={onError} />
            )}
          </>
        )}
      </div>
    </section>
  );
};

// ---------------------------------------------------------------------------

const CLOUD: { id: CloudProvider; label: string; example: string; hermesExample?: string }[] = [
  { id: 'anthropic', label: 'Anthropic', example: 'claude-sonnet-4-5' },
  { id: 'openai', label: 'OpenAI', example: 'gpt-5' },
  { id: 'gemini', label: 'Google Gemini', example: 'gemini-2.5-pro' },
  { id: 'openrouter', label: 'OpenRouter', example: 'anthropic/claude-sonnet-4.5' },
];

type ModelSource = 'local' | 'cloud' | 'chatgpt';

/** Renders Hermes' sign-in output with its links clickable. */
const LinkedLine: React.FC<{ text: string }> = ({ text }) => (
  <>
    {text.split(/(https?:\/\/[^\s<>"']+)/g).map((part, i) =>
      /^https?:\/\//.test(part) ? (
        <a key={i} href={part} target="_blank" rel="noreferrer noopener" className="text-cyan-300 underline break-all">
          {part}
        </a>
      ) : (
        <React.Fragment key={i}>{part}</React.Fragment>
      )
    )}
  </>
);

const inputClass = 'min-w-0 bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-xs text-gray-200';

const ModelPicker: React.FC<{
  agent: AgentInfo;
  endpoints: LLMEndpoint[];
  current: AgentStatus | null;
  onSaved: (message: string) => void;
  onError: (message: string) => void;
}> = ({ agent, endpoints, current, onSaved, onError }) => {
  const [source, setSource] = useState<ModelSource>(endpoints.length ? 'local' : 'cloud');
  const [loginLines, setLoginLines] = useState<string[]>([]);
  const [loginResult, setLoginResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [loggingIn, setLoggingIn] = useState(false);
  const loginAbort = useRef<AbortController | null>(null);
  const signedIn = !!current?.chatgpt_signed_in;
  const [endpointId, setEndpointId] = useState('');
  const [models, setModels] = useState<LLMModel[]>([]);
  const [model, setModel] = useState('');
  const [provider, setProvider] = useState<CloudProvider>('anthropic');
  const [apiKey, setApiKey] = useState('');
  const [saving, setSaving] = useState<string | null>(null);
  const listId = `models-${agent.service_id}`;
  const hasKey = !!current?.cloud_keys?.includes(provider);
  const spec = CLOUD.find((c) => c.id === provider)!;

  useEffect(() => {
    if (source !== 'local' || !endpointId) return;
    let cancelled = false;
    api
      .getLLMModels(endpointId)
      .then((m) => !cancelled && setModels(m))
      .catch(() => !cancelled && setModels([]));
    return () => {
      cancelled = true;
    };
  }, [endpointId, source]);

  const redeploy = async (nodeId: string, nodeName: string) => {
    setSaving(`Redeploying ${nodeName}…`);
    let log = '';
    await streamText(api.deployStreamPath(nodeId, false), (chunk) => {
      log += chunk;
    });
    // Only the deployer's final success line counts; errors, exceptions and cut-off streams are failures.
    if (!log.includes('[SUCCESS] Deployment completed')) {
      const last = log.trim().split('\n').pop() || 'the deploy stopped early';
      throw new Error(`Redeploying ${nodeName} failed: ${last.replace(/^\[(ERROR|EXCEPTION)\]\s*/, '')}. Open Deploy for the full log.`);
    }
  };

  useEffect(() => () => loginAbort.current?.abort(), []);

  const signIn = async () => {
    setLoginLines([]);
    setLoginResult(null);
    setLoggingIn(true);
    const controller = new AbortController();
    loginAbort.current = controller;
    let buffer = '';
    let result: { ok: boolean; message: string } | null = null;
    const flush = (final: boolean) => {
      const lines = buffer.split('\n');
      buffer = final ? '' : lines.pop() ?? '';
      for (const line of lines) {
        if (!line.trim()) continue;
        try {
          const record = JSON.parse(line) as ChatGPTLoginRecord;
          if (record.type === 'output') setLoginLines((prev) => [...prev, record.text]);
          else result = { ok: record.type === 'done', message: record.message };
        } catch {
          // Not a record; ignore.
        }
      }
    };
    try {
      await streamText(
        api.chatgptLoginPath(agent.service_id),
        (chunk) => {
          buffer += chunk;
          flush(false);
        },
        { method: 'POST' },
        controller.signal
      );
      flush(true);
      const final: { ok: boolean; message: string } = result ?? {
        ok: false,
        message: 'The sign-in stopped without saying whether it worked.',
      };
      setLoginResult(final);
      if (final.ok) onSaved(`${agent.name} is signed in to ChatGPT.`);
    } catch (err: any) {
      setLoginResult({ ok: false, message: err.name === 'AbortError' ? 'Sign-in cancelled.' : err.message });
    } finally {
      loginAbort.current = null;
      setLoggingIn(false);
    }
  };

  const save = async () => {
    if (
      agent.kind === 'hermes' &&
      !confirm('Hermes restarts to switch models. A chat that is running now will be cut off. Continue?')
    )
      return;
    setSaving('Saving…');
    try {
      if (source === 'local') {
        const res = await api.setAgentModel(agent.service_id, endpointId, model.trim());
        onSaved(res.message);
      } else if (source === 'chatgpt') {
        const res = await api.setAgentChatGPTModel(agent.service_id, model.trim());
        onSaved(res.message);
      } else {
        const res = await api.setAgentCloudModel(agent.service_id, provider, model.trim(), apiKey.trim());
        setApiKey('');
        if (res.redeploy_node_id) {
          await redeploy(res.redeploy_node_id, res.node_name);
          onSaved(`${agent.name} now uses ${spec.label} ${model.trim()}. ${res.node_name} was redeployed with the key.`);
        } else {
          onSaved(res.message);
        }
      }
    } catch (err: any) {
      onError(err.message);
    } finally {
      setSaving(null);
    }
  };

  const sourceReady =
    source === 'local' ? !!endpointId : source === 'chatgpt' ? signedIn : hasKey || !!apiKey.trim();
  const ready = !!model.trim() && sourceReady && !saving && !loggingIn;

  const tab = (value: ModelSource, label: string) => (
    <button
      onClick={() => {
        setSource(value);
        setModel('');
      }}
      aria-pressed={source === value}
      className={`px-3 py-1 rounded-md text-xs font-medium ${
        source === value ? 'bg-dark-600 text-white' : 'text-gray-400 hover:text-gray-200'
      }`}
    >
      {label}
    </button>
  );

  return (
    <div className="space-y-2 pt-3 border-t border-dark-700">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <p className="text-xs text-gray-400">{current?.model ? 'Switch to another model' : 'Choose the model it uses'}</p>
        <div className="flex rounded-lg bg-dark-900 border border-dark-600 p-0.5" role="group" aria-label="Model source">
          {tab('local', 'Local LLM')}
          {tab('cloud', 'Cloud provider')}
          {agent.kind === 'hermes' && tab('chatgpt', 'ChatGPT account')}
        </div>
      </div>

      {source === 'chatgpt' && (
        <div className="rounded-lg bg-dark-900 border border-dark-600 px-3 py-2 text-xs space-y-2">
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <span className={signedIn ? 'text-emerald-300' : 'text-gray-400'}>
              {signedIn
                ? 'Hermes is signed in to a ChatGPT account.'
                : 'Sign in with your ChatGPT account (Plus, Pro or Codex plan) instead of an API key.'}
            </span>
            {loggingIn ? (
              <button
                onClick={() => loginAbort.current?.abort()}
                className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs text-rose-300 bg-rose-500/10 border border-rose-500/30 hover:bg-rose-500/20"
              >
                <Square className="w-3.5 h-3.5" /> Cancel
              </button>
            ) : (
              <button
                onClick={signIn}
                className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs text-gray-200 bg-dark-700 border border-dark-600 hover:bg-dark-600"
              >
                <LogIn className="w-3.5 h-3.5" /> {signedIn ? 'Sign in again' : 'Sign in with ChatGPT'}
              </button>
            )}
          </div>
          {(loggingIn || loginLines.length > 0) && (
            <div className="font-mono text-[11px] text-gray-300 whitespace-pre-wrap break-words space-y-0.5 max-h-48 overflow-y-auto">
              {loginLines.map((line, i) => (
                <div key={i}>
                  <LinkedLine text={line} />
                </div>
              ))}
              {loggingIn && (
                <div className="flex items-center gap-1.5 text-gray-500 font-sans">
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  {loginLines.length
                    ? 'Open the link, enter the code and approve. This updates when you are done.'
                    : 'Starting the sign-in…'}
                </div>
              )}
            </div>
          )}
          {loginResult && (
            <p className={loginResult.ok ? 'text-emerald-300' : 'text-rose-300'}>{loginResult.message}</p>
          )}
        </div>
      )}

      {source === 'local' && endpoints.length === 0 ? (
        <p className="text-xs text-gray-500">
          No local LLM server yet. Deploy Ollama, llama.cpp or vLLM on a node (or register one you run yourself in AI
          Lab), then pick it here.
        </p>
      ) : (
        <div className="flex flex-col sm:flex-row gap-2">
          {source === 'local' ? (
            <select
              value={endpointId}
              onChange={(e) => {
                setModels([]);
                setEndpointId(e.target.value);
              }}
              aria-label="LLM server"
              className={`sm:w-48 ${inputClass}`}
            >
              <option value="">LLM server…</option>
              {endpoints.map((e) => (
                <option key={e.service_id} value={e.service_id}>
                  {e.service_name} on {e.node_name}
                </option>
              ))}
            </select>
          ) : source === 'cloud' ? (
            <select
              value={provider}
              onChange={(e) => setProvider(e.target.value as CloudProvider)}
              aria-label="Cloud provider"
              className={`sm:w-40 ${inputClass}`}
            >
              {CLOUD.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.label}
                </option>
              ))}
            </select>
          ) : null}
          <input
            value={model}
            onChange={(e) => setModel(e.target.value)}
            list={source === 'local' ? listId : undefined}
            placeholder={
              source === 'local'
                ? 'Model, e.g. qwen3:8b'
                : source === 'chatgpt'
                  ? 'Model, e.g. gpt-5-codex'
                  : `Model, e.g. ${spec.example}`
            }
            aria-label="Model"
            className={`flex-1 font-mono ${inputClass}`}
          />
          <datalist id={listId}>
            {models.map((m) => (
              <option key={m.name} value={m.name} />
            ))}
          </datalist>
        </div>
      )}

      {source === 'cloud' && (
        <input
          type="password"
          autoComplete="off"
          value={apiKey}
          onChange={(e) => setApiKey(e.target.value)}
          placeholder={hasKey ? `${spec.label} key saved. Paste a new one to replace it.` : `${spec.label} API key`}
          aria-label={`${spec.label} API key`}
          className={`w-full font-mono ${inputClass}`}
        />
      )}

      <div className="flex items-center justify-between gap-2 flex-wrap">
        <p className="text-[11px] text-gray-500 flex-1 min-w-[12rem]">
          {source === 'local'
            ? 'Tool use works best with models trained for it, such as Qwen3 or Llama 3.1 and newer.'
            : source === 'chatgpt'
              ? 'Hermes keeps the sign-in in its data folder on the node and uses your ChatGPT plan, not API credit.'
              : `HomeOrch keeps the key with its other secrets and gives it to ${agent.name} on ${agent.node_name}. A new key redeploys that node.`}
        </p>
        <button
          onClick={save}
          disabled={!ready}
          className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium bg-cyan-500/10 text-cyan-300 border border-cyan-500/30 hover:bg-cyan-500/20 disabled:opacity-40"
        >
          {saving && <Loader2 className="w-3.5 h-3.5 animate-spin" />} {saving ?? 'Use model'}
        </button>
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------

const ChatPanel: React.FC<{ agent: AgentInfo; onClose: () => void }> = ({ agent, onClose }) => {
  const [sessionId, setSessionId] = useState(() => loadSession(agent.service_id) || newSessionId());
  const [items, setItems] = useState<ChatItem[]>([]);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    saveSession(agent.service_id, sessionId);
  }, [agent.service_id, sessionId]);
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: 'end' });
  }, [items]);
  useEffect(() => () => abortRef.current?.abort(), []);

  const apply = (record: AgentChatRecord) => {
    setItems((prev) => {
      const next = [...prev];
      const last = next[next.length - 1];
      switch (record.type) {
        case 'text':
          if (last && last.role === 'assistant') next[next.length - 1] = { ...last, text: last.text + record.text };
          else next.push({ role: 'assistant', text: record.text });
          break;
        case 'tool':
          next.push({ role: 'tool', name: record.name, detail: record.detail });
          break;
        case 'notice':
          next.push({ role: 'notice', text: record.message });
          break;
        case 'error':
          next.push({ role: 'error', text: record.message });
          break;
      }
      return next;
    });
  };

  const send = async () => {
    const message = draft.trim();
    if (!message || busy) return;
    setDraft('');
    setItems((prev) => [...prev, { role: 'user', text: message }]);
    setBusy(true);
    const controller = new AbortController();
    abortRef.current = controller;
    let buffer = '';
    const flush = (final: boolean) => {
      const lines = buffer.split('\n');
      buffer = final ? '' : lines.pop() ?? '';
      for (const line of lines) {
        if (!line.trim()) continue;
        try {
          apply(JSON.parse(line) as AgentChatRecord);
        } catch {
          // Not a record (should not happen); ignore rather than break the chat.
        }
      }
    };
    try {
      await streamText(
        api.agentChatPath(agent.service_id),
        (chunk) => {
          buffer += chunk;
          flush(false);
        },
        { method: 'POST', body: JSON.stringify({ message, session_id: sessionId }) },
        controller.signal
      );
      flush(true);
    } catch (err: any) {
      if (err.name === 'AbortError') apply({ type: 'notice', message: 'Stopped.' });
      else apply({ type: 'error', message: err.message });
    } finally {
      abortRef.current = null;
      setBusy(false);
    }
  };

  const newChat = () => {
    abortRef.current?.abort();
    setItems([]);
    setSessionId(newSessionId());
  };

  const empty = useMemo(() => items.length === 0, [items]);

  return (
    <section className="rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden flex flex-col">
      <div className="px-5 py-3 border-b border-dark-700 flex items-center justify-between gap-2">
        <h2 className="text-xs font-semibold tracking-wider uppercase text-gray-400 truncate">
          Chat with {agent.name}
        </h2>
        <div className="flex items-center gap-2">
          <button
            onClick={newChat}
            className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs text-gray-300 bg-dark-700 border border-dark-600 hover:bg-dark-600"
            title="Start a new conversation"
          >
            <MessageSquarePlus className="w-3.5 h-3.5" /> New chat
          </button>
          <button onClick={onClose} className="p-1 text-gray-400 hover:text-gray-200" aria-label="Close chat">
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      <div className="px-5 py-4 space-y-3 max-h-[60vh] min-h-[12rem] overflow-y-auto text-sm">
        {empty && (
          <p className="text-gray-500 text-xs">
            {agent.kind === 'pi'
              ? 'Ask Pi to write or change code. It works in its workspace folder and can run commands there.'
              : 'Ask Hermes anything. It remembers this conversation, and what it learns, across visits.'}{' '}
            Earlier messages of this conversation stay with the agent even if this page is reloaded.
          </p>
        )}
        {items.map((item, i) => {
          if (item.role === 'user')
            return (
              <div key={i} className="flex justify-end">
                <div className="max-w-[85%] rounded-xl bg-cyan-500/10 border border-cyan-500/30 px-3 py-2 text-gray-100 whitespace-pre-wrap break-words">
                  {item.text}
                </div>
              </div>
            );
          if (item.role === 'assistant')
            return (
              <div key={i} className="max-w-full text-gray-200 break-words">
                <Markdown text={item.text} />
              </div>
            );
          if (item.role === 'tool')
            return (
              <div key={i} className="flex items-start gap-1.5 text-xs text-gray-400 font-mono break-all">
                <Wrench className="w-3.5 h-3.5 mt-px flex-shrink-0 text-violet-400" />
                <span>
                  <span className="text-violet-300">{item.name}</span>
                  {item.detail && <span className="text-gray-500"> {item.detail}</span>}
                </span>
              </div>
            );
          if (item.role === 'notice')
            return (
              <p key={i} className="text-xs text-amber-300">
                {item.text}
              </p>
            );
          return (
            <p key={i} className="text-xs text-rose-300 flex items-start gap-1.5">
              <AlertCircle className="w-3.5 h-3.5 mt-px flex-shrink-0" />
              {item.text}
            </p>
          );
        })}
        {busy && (
          <div className="flex items-center gap-2 text-xs text-gray-500">
            <Loader2 className="w-3.5 h-3.5 animate-spin" /> Working…
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      <div className="px-5 py-3 border-t border-dark-700 flex gap-2 items-end">
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              send();
            }
          }}
          rows={2}
          maxLength={20000}
          placeholder={`Message ${agent.name} (Enter to send, Shift+Enter for a new line)`}
          className="flex-1 min-w-0 resize-y bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-gray-200"
        />
        {busy ? (
          <button
            onClick={() => abortRef.current?.abort()}
            className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium bg-rose-500/10 text-rose-300 border border-rose-500/30 hover:bg-rose-500/20"
          >
            <Square className="w-3.5 h-3.5" /> Stop
          </button>
        ) : (
          <button
            onClick={send}
            disabled={!draft.trim()}
            className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium bg-cyan-500/10 text-cyan-300 border border-cyan-500/30 hover:bg-cyan-500/20 disabled:opacity-40"
          >
            <Send className="w-3.5 h-3.5" /> Send
          </button>
        )}
      </div>
    </section>
  );
};
