import React, { useEffect, useState } from 'react';
import {
  AlertTriangle, CheckCircle2, ExternalLink, Loader2, Package, Rocket, Trash2, X, Zap,
} from 'lucide-react';
import { api } from '../api';
import type { Node, PackInstallResult, PackView, ServiceAllocation, ServiceTemplate } from '../types';

const btn =
  'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
const btnPrimary = `${btn} bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20`;
const btnDanger = `${btn} bg-dark-900 border-rose-900/60 text-rose-300 hover:bg-rose-950/40`;
const inputCls =
  'w-full px-3 py-2 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200 focus:outline-none focus:border-cyan-500';

const STATE_LABEL: Record<PackView['state'], { text: string; cls: string }> = {
  available: { text: 'Not installed', cls: 'bg-dark-700 text-gray-400 border-dark-600' },
  partial: { text: 'Partly installed', cls: 'bg-amber-950 text-amber-300 border-amber-800' },
  installed: { text: 'Installed', cls: 'bg-emerald-950 text-emerald-400 border-emerald-800' },
  split: { text: 'Split across nodes', cls: 'bg-rose-950 text-rose-300 border-rose-800' },
};

interface Props {
  nodes: Node[];
  catalog: ServiceTemplate[];
  allocations: ServiceAllocation[];
  onDataChanged: () => Promise<void> | void;
  onNavigateDeploy: (nodeId: string) => void;
}

/** Apps made of several containers (Immich and friends), installed together on one node. */
export const ServicePacks: React.FC<Props> = ({ nodes, catalog, allocations, onDataChanged, onNavigateDeploy }) => {
  const [packs, setPacks] = useState<PackView[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [installing, setInstalling] = useState<PackView | null>(null);
  const [result, setResult] = useState<PackInstallResult | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = async () => {
    try {
      setPacks(await api.getPacks());
      setError(null);
    } catch (err: any) {
      setError(err.message);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const nodeById = (id?: string | null) => nodes.find((n) => n.id === id);

  const openUrl = (pack: PackView): string | null => {
    const node = nodeById(pack.node_id);
    const main = catalog.find((s) => s.id === pack.main);
    const port = main?.default_ports[0];
    if (!node || !port) return null;
    const alloc = allocations.find((a) => a.service_id === pack.main);
    const hostPort = alloc?.port_overrides?.[port.container] ?? port.host;
    return `http://${node.hostname}:${hostPort}${main?.connector?.web_path || '/'}`;
  };

  const remove = async (pack: PackView) => {
    if (!confirm(`Remove ${pack.name}? Its containers stop at the next deploy. Photos and data folders stay on the node.`)) return;
    setBusy(pack.id);
    try {
      await api.removePack(pack.id);
      await load();
      await onDataChanged();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-xl font-bold text-white flex items-center gap-2">
          <Package className="w-5 h-5 text-cyan-400" /> Service packs
        </h2>
        <p className="text-sm text-gray-400 mt-1">
          Apps that need several containers, set up together on one node. Install puts them in your plan;
          they start when you deploy that node.
        </p>
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-rose-950/40 border border-rose-900 text-rose-300 text-xs flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" /> {error}
        </div>
      )}

      {!packs && !error && (
        <div className="text-gray-400 text-sm flex items-center gap-2">
          <Loader2 className="w-4 h-4 animate-spin" /> Loading packs…
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {packs?.map((pack) => {
          const state = STATE_LABEL[pack.state];
          const node = nodeById(pack.node_id);
          const url = pack.state === 'installed' ? openUrl(pack) : null;
          return (
            <div key={pack.id} className="p-5 rounded-2xl bg-dark-800 border border-dark-700 flex flex-col gap-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h3 className="text-lg font-bold text-white">{pack.name}</h3>
                  <div className="text-xs text-cyan-400">{pack.tagline}</div>
                </div>
                <span className={`text-[11px] px-2.5 py-1 rounded-full border whitespace-nowrap ${state.cls}`}>
                  {state.text}
                  {node && pack.state !== 'split' ? ` on ${node.name}` : ''}
                </span>
              </div>

              <p className="text-xs text-gray-400">{pack.description}</p>

              <div className="space-y-1.5">
                {pack.member_status.map((m) => (
                  <div key={m.service_id} className="flex items-center justify-between text-xs">
                    <span className="flex items-center gap-2 text-gray-300">
                      <CheckCircle2 className={`w-3.5 h-3.5 ${m.enabled ? 'text-emerald-400' : 'text-dark-600'}`} />
                      {m.name}
                      {m.optional && <span className="text-[10px] text-gray-500">(optional)</span>}
                    </span>
                    <span className="text-gray-500">
                      {m.role}
                      {pack.state === 'split' && m.node_id ? ` · ${nodeById(m.node_id)?.name ?? m.node_id}` : ''}
                    </span>
                  </div>
                ))}
              </div>

              {pack.gpu_note && (
                <div className="text-[11px] text-amber-300/90 flex items-center gap-1.5">
                  <Zap className="w-3 h-3" /> {pack.gpu_note}
                </div>
              )}

              {pack.state === 'split' && (
                <div className="text-[11px] text-rose-300">
                  These containers only find each other on one node. Install the pack again to move them together.
                </div>
              )}

              {pack.state === 'installed' && pack.next_steps.length > 0 && (
                <details className="text-xs text-gray-300 bg-dark-900 border border-dark-700 rounded-lg p-3">
                  <summary className="cursor-pointer text-gray-200 font-medium">After the first deploy</summary>
                  <ol className="list-decimal ml-4 mt-2 space-y-1 text-gray-400">
                    {pack.next_steps.map((s, i) => <li key={i}>{s}</li>)}
                  </ol>
                  {url && <div className="mt-2 text-gray-400">Server address: <span className="font-mono text-cyan-300">{url}</span></div>}
                </details>
              )}

              <div className="mt-auto pt-3 border-t border-dark-700/60 flex flex-wrap items-center gap-2">
                <button className={btnPrimary} onClick={() => { setResult(null); setInstalling(pack); }}>
                  <Package className="w-3.5 h-3.5" />
                  {pack.state === 'available' ? 'Install' : 'Change settings'}
                </button>
                {pack.node_id && pack.state !== 'available' && (
                  <button className={btnNeutral} onClick={() => onNavigateDeploy(pack.node_id!)}>
                    <Rocket className="w-3.5 h-3.5" /> Deploy
                  </button>
                )}
                {url && (
                  <a className={btnNeutral} href={url} target="_blank" rel="noreferrer">
                    <ExternalLink className="w-3.5 h-3.5" /> Open
                  </a>
                )}
                {pack.state !== 'available' && (
                  <button className={btnDanger} disabled={busy === pack.id} onClick={() => remove(pack)}>
                    <Trash2 className="w-3.5 h-3.5" /> Remove
                  </button>
                )}
                {pack.docs_url && (
                  <a href={pack.docs_url} target="_blank" rel="noreferrer"
                     className="ml-auto text-xs text-gray-400 hover:text-cyan-400 flex items-center gap-1">
                    Docs <ExternalLink className="w-3 h-3" />
                  </a>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {installing && (
        <InstallModal
          pack={installing}
          nodes={nodes}
          result={result}
          onClose={() => { setInstalling(null); setResult(null); }}
          onInstalled={async (res) => {
            setResult(res);
            await load();
            await onDataChanged();
          }}
          onNavigateDeploy={onNavigateDeploy}
        />
      )}
    </div>
  );
};

interface ModalProps {
  pack: PackView;
  nodes: Node[];
  result: PackInstallResult | null;
  onClose: () => void;
  onInstalled: (res: PackInstallResult) => Promise<void>;
  onNavigateDeploy: (nodeId: string) => void;
}

const InstallModal: React.FC<ModalProps> = ({ pack, nodes, result, onClose, onInstalled, onNavigateDeploy }) => {
  const suggested = pack.node_id
    || nodes.find((n) => n.has_gpu && n.os_type !== 'windows_wsl')?.id
    || nodes.find((n) => n.os_type !== 'windows_wsl')?.id
    || nodes[0]?.id
    || '';
  const [nodeId, setNodeId] = useState(suggested);
  const [inputs, setInputs] = useState<Record<string, string>>(
    Object.fromEntries(pack.inputs.map((i) => [i.id, pack.values[i.id] ?? i.default])),
  );
  const [skip, setSkip] = useState<string[]>(
    pack.state === 'available' ? [] : pack.member_status.filter((m) => m.optional && !m.enabled).map((m) => m.service_id),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await onInstalled(await api.installPack(pack.id, { node_id: nodeId, inputs, skip }));
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
      <div className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-2xl bg-dark-800 border border-dark-700 p-5 space-y-4">
        <div className="flex items-center justify-between">
          <h3 className="text-base font-bold text-white">Install {pack.name}</h3>
          <button onClick={onClose} className="p-1 text-gray-400 hover:text-white" aria-label="Close">
            <X className="w-4 h-4" />
          </button>
        </div>

        {result ? (
          <div className="space-y-3 text-xs">
            <div className="flex items-center gap-2 text-emerald-400">
              <CheckCircle2 className="w-4 h-4" /> {pack.name} is in your plan. Deploy the node to start it.
            </div>
            {result.warnings.map((w, i) => (
              <div key={i} className="flex gap-2 text-amber-300">
                <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" /> {w}
              </div>
            ))}
            {pack.next_steps.length > 0 && (
              <div className="bg-dark-900 border border-dark-700 rounded-lg p-3">
                <div className="text-gray-200 font-medium">After the first deploy</div>
                <ol className="list-decimal ml-4 mt-2 space-y-1 text-gray-400">
                  {pack.next_steps.map((s, i) => <li key={i}>{s}</li>)}
                </ol>
              </div>
            )}
            <div className="flex justify-end gap-2">
              <button className={btnNeutral} onClick={onClose}>Close</button>
              <button className={btnPrimary} onClick={() => { onClose(); onNavigateDeploy(nodeId); }}>
                <Rocket className="w-3.5 h-3.5" /> Go to Deploy
              </button>
            </div>
          </div>
        ) : (
          <>
            <label className="block space-y-1">
              <span className="text-xs text-gray-300">Node</span>
              <select className={inputCls} value={nodeId} onChange={(e) => setNodeId(e.target.value)}>
                {nodes.length === 0 && <option value="">Add a node first</option>}
                {nodes.map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.name} ({n.hostname}){n.has_gpu ? ` · ${n.gpu_info || n.gpu_vendor}` : ''}
                  </option>
                ))}
              </select>
            </label>

            {pack.inputs.map((i) => (
              <label key={i.id} className="block space-y-1">
                <span className="text-xs text-gray-300">{i.label}</span>
                <input
                  className={`${inputCls} ${i.kind === 'path' ? 'font-mono' : ''}`}
                  value={inputs[i.id] ?? ''}
                  placeholder={i.default}
                  onChange={(e) => setInputs({ ...inputs, [i.id]: e.target.value })}
                />
                {i.help && <span className="block text-[11px] text-gray-500">{i.help}</span>}
              </label>
            ))}

            {pack.member_status.some((m) => m.optional) && (
              <div className="space-y-1">
                <span className="text-xs text-gray-300">Include</span>
                {pack.member_status.filter((m) => m.optional).map((m) => (
                  <label key={m.service_id} className="flex items-center gap-2 text-xs text-gray-400">
                    <input
                      type="checkbox"
                      checked={!skip.includes(m.service_id)}
                      onChange={(e) =>
                        setSkip(e.target.checked ? skip.filter((s) => s !== m.service_id) : [...skip, m.service_id])
                      }
                    />
                    {m.name} <span className="text-gray-500">({m.role})</span>
                  </label>
                ))}
              </div>
            )}

            <p className="text-[11px] text-gray-500">
              Folders starting with ./ are inside the node's HomeOrch stack folder. Nothing starts until you deploy.
            </p>

            {error && (
              <div className="p-2 rounded-lg bg-rose-950/40 border border-rose-900 text-rose-300 text-xs">{error}</div>
            )}

            <div className="flex justify-end gap-2">
              <button className={btnNeutral} onClick={onClose}>Cancel</button>
              <button className={btnPrimary} disabled={busy || !nodeId} onClick={submit}>
                {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Package className="w-3.5 h-3.5" />}
                Install
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
};
