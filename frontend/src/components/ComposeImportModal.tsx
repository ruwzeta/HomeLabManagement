import React, { useState } from 'react';
import { AlertTriangle, FileCode2, Loader2, X } from 'lucide-react';
import { api } from '../api';
import type { ComposeImportResult, ServiceTemplate } from '../types';

const btn =
  'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
const btnPrimary = `${btn} bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20`;
const inputCls =
  'w-full px-3 py-2 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200 focus:outline-none focus:border-cyan-500';
const ID_RE = /^[a-z0-9][a-z0-9_-]{0,62}$/;

interface Props {
  existingIds: Set<string>;
  onClose: () => void;
  onSave: (svc: Partial<ServiceTemplate>) => Promise<void>;
}

interface Draft {
  template: ServiceTemplate;
  id: string;
  keep: boolean;
}

/** Paste or link a docker-compose file, review the services it holds, and add them to the catalog. */
export const ComposeImportModal: React.FC<Props> = ({ existingIds, onClose, onSave }) => {
  const [yaml, setYaml] = useState('');
  const [url, setUrl] = useState('');
  const [result, setResult] = useState<ComposeImportResult | null>(null);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string[]>([]);

  const read = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await api.importCompose(yaml.trim() ? { yaml } : { url: url.trim() });
      setResult(res);
      setDrafts(res.templates.map((t) => ({ template: t, id: t.id, keep: !existingIds.has(t.id) })));
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const problem = (d: Draft): string | null => {
    if (!ID_RE.test(d.id)) return 'Lowercase letters, digits, - and _ only';
    if (existingIds.has(d.id)) return 'Already in the catalog';
    if (drafts.filter((o) => o.keep && o.id === d.id).length > 1) return 'Used twice';
    return null;
  };

  const save = async () => {
    setBusy(true);
    setError(null);
    const renamed = Object.fromEntries(drafts.map((d) => [d.template.id, d.id]));
    const done: string[] = [];
    try {
      for (const d of drafts.filter((x) => x.keep)) {
        const t = d.template;
        await onSave({
          ...t,
          id: d.id,
          dependencies: t.dependencies.map((dep) => renamed[dep] || dep),
          network_via: t.network_via ? renamed[t.network_via] || t.network_via : t.network_via,
        });
        done.push(d.id);
      }
      setSaved(done);
    } catch (err: any) {
      setSaved(done);
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const keepCount = drafts.filter((d) => d.keep).length;
  const blocked = drafts.some((d) => d.keep && problem(d));

  return (
    <div className="fixed inset-0 z-50 bg-black/70 flex items-start sm:items-center justify-center p-4 overflow-y-auto">
      <div className="w-full max-w-2xl rounded-2xl bg-dark-800 border border-dark-700 shadow-xl">
        <div className="px-5 py-3 border-b border-dark-700 flex items-center justify-between">
          <h2 className="text-sm font-semibold text-white flex items-center gap-2">
            <FileCode2 className="w-4 h-4 text-cyan-400" /> Import a docker-compose file
          </h2>
          <button onClick={onClose} className="text-gray-400 hover:text-white" aria-label="Close">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 space-y-4">
          {saved.length > 0 && !error ? (
            <div className="space-y-3">
              <p className="text-sm text-emerald-300">
                Added {saved.join(', ')} to the catalog. Place them on a node in the Smart Planner, then deploy.
              </p>
              <button className={btnPrimary} onClick={onClose}>
                Done
              </button>
            </div>
          ) : !result ? (
            <>
              <textarea
                className={`${inputCls} font-mono h-56`}
                placeholder={'services:\n  app:\n    image: ...\n    ports: ["8080:80"]'}
                value={yaml}
                onChange={(e) => setYaml(e.target.value)}
                spellCheck={false}
              />
              <div className="flex items-center gap-2 text-xs text-gray-500">
                <span className="whitespace-nowrap">or a link</span>
                <input
                  className={inputCls}
                  placeholder="https://github.com/owner/repo/blob/main/docker-compose.yml"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  disabled={!!yaml.trim()}
                />
              </div>
              {error && <div className="text-xs text-rose-300">{error}</div>}
              <div className="flex justify-end gap-2">
                <button className={btnNeutral} onClick={onClose}>
                  Cancel
                </button>
                <button className={btnPrimary} disabled={busy || (!yaml.trim() && !url.trim())} onClick={read}>
                  {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />} Read services
                </button>
              </div>
            </>
          ) : (
            <>
              <p className="text-xs text-gray-400">
                Tick the services to add. They become custom services you can edit, place and deploy like any other.
              </p>
              <div className="space-y-2">
                {drafts.map((d, i) => {
                  const p = d.keep ? problem(d) : null;
                  return (
                    <div key={d.template.id} className="p-3 rounded-xl bg-dark-900 border border-dark-700 space-y-1.5">
                      <div className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={d.keep}
                          onChange={(e) => setDrafts(drafts.map((x, j) => (j === i ? { ...x, keep: e.target.checked } : x)))}
                        />
                        <span className="text-sm text-gray-100 font-medium">{d.template.name}</span>
                        <span className="text-[11px] text-gray-500 font-mono truncate">{d.template.image}</span>
                      </div>
                      <div className="flex items-center gap-2 pl-6">
                        <span className="text-[11px] text-gray-500">id</span>
                        <input
                          className={`${inputCls} py-1 w-48 ${p ? 'border-rose-500' : ''}`}
                          value={d.id}
                          onChange={(e) => setDrafts(drafts.map((x, j) => (j === i ? { ...x, id: e.target.value } : x)))}
                        />
                        {p && <span className="text-[11px] text-rose-300">{p}</span>}
                      </div>
                      <div className="pl-6 text-[11px] text-gray-500 flex flex-wrap gap-x-3">
                        {d.template.default_ports.length > 0 && (
                          <span>Ports {d.template.default_ports.map((x) => `${x.host}:${x.container}${x.protocol === 'udp' ? '/udp' : ''}`).join(', ')}</span>
                        )}
                        {d.template.storage_requirements.length > 0 && <span>{d.template.storage_requirements.length} folder(s)</span>}
                        {Object.keys(d.template.env_variables).length > 0 && (
                          <span>{Object.keys(d.template.env_variables).length} variable(s)</span>
                        )}
                        {d.template.requires_gpu && <span className="text-emerald-300">NVIDIA GPU</span>}
                        {d.template.dependencies.length > 0 && <span>Needs {d.template.dependencies.join(', ')}</span>}
                      </div>
                    </div>
                  );
                })}
              </div>
              {result.warnings.length > 0 && (
                <div className="rounded-lg bg-amber-500/5 border border-amber-500/20 p-3 space-y-1">
                  {result.warnings.map((w) => (
                    <div key={w} className="text-[11px] text-amber-200 flex gap-1.5">
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-px" />
                      {w}
                    </div>
                  ))}
                </div>
              )}
              {error && <div className="text-xs text-rose-300">{error}</div>}
              <div className="flex justify-between gap-2">
                <button className={btnNeutral} onClick={() => setResult(null)}>
                  Back
                </button>
                <button className={btnPrimary} disabled={busy || !keepCount || blocked} onClick={save}>
                  {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />} Add {keepCount} service{keepCount === 1 ? '' : 's'}
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
