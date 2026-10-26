import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { BookOpen, Plus, Download, RefreshCw, Loader2, AlertCircle, TriangleAlert, Search } from 'lucide-react';
import { api } from '../api';
import type { DocEntry, DocPage, DocsOverview } from '../types';
import { EntryModal } from './docs/EntryModal';
import { NetworkMap } from './docs/NetworkMap';
import { NotesView } from './docs/NotesView';
import { STATUS_DOT, assignmentLabel, btnNeutral, btnPrimary, card, inputCls, ipKey, kindOf, makeModel, subnetOf } from './docs/shared';

type View = 'inventory' | 'ips' | 'map' | 'notes';

const VIEWS: { id: View; label: string }[] = [
  { id: 'inventory', label: 'Inventory' },
  { id: 'ips', label: 'IP plan' },
  { id: 'map', label: 'Network map' },
  { id: 'notes', label: 'Notes' },
];

const VIEW_KEY = 'homeorch:docs-view';

const readView = (): View => {
  try {
    const v = localStorage.getItem(VIEW_KEY);
    return VIEWS.some((x) => x.id === v) ? (v as View) : 'inventory';
  } catch {
    return 'inventory';
  }
};

const ASSIGNMENT_TONE: Record<string, string> = {
  static: 'text-emerald-300 bg-emerald-500/10 border-emerald-500/30',
  reserved: 'text-cyan-300 bg-cyan-500/10 border-cyan-500/30',
  dhcp: 'text-amber-200 bg-amber-500/10 border-amber-500/30',
  unknown: 'text-gray-400 bg-dark-900 border-dark-600',
};

export const Docs: React.FC = () => {
  const [view, setView] = useState<View>(readView);
  const [overview, setOverview] = useState<DocsOverview | null>(null);
  const [pages, setPages] = useState<DocPage[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  // undefined = closed, null = adding a device
  const [open, setOpen] = useState<DocEntry | null | undefined>(undefined);
  const [pageId, setPageId] = useState<string | null>(null);
  // A new page about an entry to open in the notes view; bumping the key remounts it with that draft.
  const [draftFor, setDraftFor] = useState<string | undefined>();
  const [notesKey, setNotesKey] = useState(0);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [o, p] = await Promise.all([api.getDocs(), api.getDocPages()]);
      setOverview(o);
      setPages(p);
    } catch (err: any) {
      setError(err.message || 'Could not load the docs');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    try {
      localStorage.setItem(VIEW_KEY, view);
    } catch {
      // Storage can be unavailable; the view still switches for this visit.
    }
  }, [view]);

  const entries = useMemo(() => overview?.entries ?? [], [overview]);
  const issues = useMemo(() => overview?.issues ?? [], [overview]);
  const byId = useMemo(() => Object.fromEntries(entries.map((e) => [e.id, e])), [entries]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return entries;
    return entries.filter((e) =>
      [e.name, e.ip, e.mac, e.location, e.manufacturer, e.model, e.serial, e.vlan, kindOf(e.kind).label, e.node?.hostname ?? '']
        .join(' ')
        .toLowerCase()
        .includes(q)
    );
  }, [entries, query]);

  const subnets = useMemo(() => {
    const groups = new Map<string, DocEntry[]>();
    for (const e of filtered) {
      const key = e.ip ? subnetOf(e.ip) : 'No IP recorded';
      groups.set(key, [...(groups.get(key) ?? []), e]);
    }
    for (const list of groups.values()) list.sort((a, b) => ipKey(a.ip) - ipKey(b.ip) || a.name.localeCompare(b.name));
    return [...groups.entries()].sort(([a], [b]) => (a === 'No IP recorded' ? 1 : b === 'No IP recorded' ? -1 : a.localeCompare(b)));
  }, [filtered]);

  const openPage = (id: string) => {
    setOpen(undefined);
    setDraftFor(undefined);
    setNotesKey((k) => k + 1);
    setPageId(id);
    setView('notes');
  };

  const newPageFor = (entryId: string) => {
    setOpen(undefined);
    setPageId(null);
    setDraftFor(entryId);
    setNotesKey((k) => k + 1);
    setView('notes');
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-24 text-cyan-400">
        <Loader2 className="w-8 h-8 animate-spin" />
      </div>
    );
  }

  const nodesCount = entries.filter((e) => e.source === 'node').length;
  const devicesCount = entries.length - nodesCount;

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white flex items-center gap-2">
            <BookOpen className="w-5 h-5 text-cyan-400" /> Docs
          </h2>
          <p className="text-sm text-gray-400 mt-1">
            Hardware, IP assignments, how it’s wired and how it’s set up, in one place. {nodesCount} node
            {nodesCount === 1 ? '' : 's'} from HomeOrch, {devicesCount} other device{devicesCount === 1 ? '' : 's'}, {pages.length} page
            {pages.length === 1 ? '' : 's'}.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button className={btnPrimary} onClick={() => setOpen(null)}>
            <Plus className="w-3.5 h-3.5" /> Add device
          </button>
          <a className={btnNeutral} href={api.docsExportUrl()} download title="Everything as one Markdown file">
            <Download className="w-3.5 h-3.5" /> Export
          </a>
          <button className={btnNeutral} onClick={load} title="Refresh" aria-label="Refresh">
            <RefreshCw className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-center gap-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0" /> {error}
        </div>
      )}

      {issues.length > 0 && (
        <div className="p-3 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-200 text-xs space-y-1">
          <div className="flex items-center gap-2 font-semibold">
            <TriangleAlert className="w-4 h-4" /> Worth checking
          </div>
          <ul className="pl-6 list-disc space-y-0.5">
            {issues.map((i) => (
              <li key={i.message}>
                <button className="text-left hover:underline" onClick={() => byId[i.entry_ids[0]] && setOpen(byId[i.entry_ids[0]])}>
                  {i.message}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="flex flex-col sm:flex-row sm:items-center gap-3">
        <div className="flex rounded-lg border border-dark-600 overflow-x-auto text-xs" role="tablist" aria-label="Docs view">
          {VIEWS.map((v) => (
            <button
              key={v.id}
              role="tab"
              aria-selected={view === v.id}
              onClick={() => setView(v.id)}
              className={`px-3 py-1.5 whitespace-nowrap ${view === v.id ? 'bg-cyan-500/15 text-cyan-300' : 'bg-dark-900 text-gray-400 hover:text-gray-200'}`}
            >
              {v.label}
              {v.id === 'notes' && pages.length > 0 && <span className="ml-1 text-gray-500">{pages.length}</span>}
            </button>
          ))}
        </div>
        {(view === 'inventory' || view === 'ips') && (
          <div className="relative sm:ml-auto sm:w-64">
            <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-gray-500" />
            <input
              className={`${inputCls} pl-8 text-xs`}
              placeholder="Search name, IP, MAC, model…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
        )}
      </div>

      {view === 'inventory' && (
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-3">
          {filtered.map((e) => {
            const Icon = kindOf(e.kind).icon;
            return (
              <button
                key={e.id}
                onClick={() => setOpen(e)}
                className={`${card} p-4 text-left hover:border-cyan-500/50 transition-colors`}
              >
                <div className="flex items-start gap-3">
                  <span className="relative p-2 rounded-lg bg-cyan-500/10 text-cyan-400 flex-shrink-0">
                    <Icon className="w-5 h-5" />
                    {e.node && (
                      <span
                        className={`absolute -top-0.5 -right-0.5 w-2.5 h-2.5 rounded-full ring-2 ring-dark-800 ${STATUS_DOT[e.node.status] ?? 'bg-gray-500'}`}
                      />
                    )}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="text-sm font-semibold text-white truncate">{e.name}</div>
                    <div className="text-xs text-gray-500 truncate">
                      {[kindOf(e.kind).label, makeModel(e), e.location].filter(Boolean).join(' · ')}
                    </div>
                  </div>
                  {e.source === 'node' && (
                    <span className="px-1.5 py-0.5 rounded text-[10px] font-semibold uppercase tracking-wider bg-dark-900 border border-dark-600 text-gray-400">
                      Node
                    </span>
                  )}
                </div>
                <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                  <span className="font-mono text-gray-200">{e.ip || <span className="text-gray-500 font-sans">No IP</span>}</span>
                  {e.mac && <span className="font-mono text-gray-500">{e.mac}</span>}
                  {e.connected_to && byId[e.connected_to] && <span className="text-gray-500">via {byId[e.connected_to].name}</span>}
                </div>
                {e.node && (
                  <div className="mt-2 text-xs text-gray-400">
                    {e.node.cpu_cores} cores · {e.node.ram_gb} GB RAM · {e.node.disk_gb} GB disk
                    {e.node.gpu !== 'None' && ` · ${e.node.gpu}`}
                    {e.node.services.length > 0 && ` · ${e.node.services.length} service${e.node.services.length === 1 ? '' : 's'}`}
                  </div>
                )}
              </button>
            );
          })}
          {!filtered.length && (
            <p className="text-sm text-gray-500 col-span-full text-center py-10">
              {entries.length ? 'Nothing matches that search.' : 'Add a node in Fleet or a device here to get started.'}
            </p>
          )}
        </div>
      )}

      {view === 'ips' && (
        <div className="space-y-4">
          {subnets.map(([subnet, list]) => (
            <div key={subnet} className={`${card} overflow-hidden`}>
              <div className="px-4 py-2.5 border-b border-dark-700 flex items-center justify-between">
                <h3 className="text-sm font-semibold text-gray-200 font-mono">{subnet}</h3>
                <span className="text-xs text-gray-500">{list.length} in use</span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="text-left text-gray-500 border-b border-dark-700">
                      <th className="px-4 py-2 font-medium">IP</th>
                      <th className="px-4 py-2 font-medium">Name</th>
                      <th className="px-4 py-2 font-medium">Assignment</th>
                      <th className="px-4 py-2 font-medium">MAC</th>
                      <th className="px-4 py-2 font-medium">VLAN</th>
                      <th className="px-4 py-2 font-medium">Uplink</th>
                    </tr>
                  </thead>
                  <tbody>
                    {list.map((e) => {
                      const dup = issues.some((i) => i.kind === 'duplicate_ip' && i.entry_ids.includes(e.id));
                      return (
                        <tr
                          key={e.id}
                          onClick={() => setOpen(e)}
                          className="border-b border-dark-700/60 last:border-0 hover:bg-dark-700/40 cursor-pointer"
                        >
                          <td className={`px-4 py-2 font-mono whitespace-nowrap ${dup ? 'text-amber-300' : 'text-gray-200'}`}>{e.ip || '–'}</td>
                          <td className="px-4 py-2 text-gray-200 whitespace-nowrap">{e.name}</td>
                          <td className="px-4 py-2 whitespace-nowrap">
                            {e.ip && (
                              <span className={`px-1.5 py-0.5 rounded border ${ASSIGNMENT_TONE[e.ip_source === 'node' ? 'unknown' : e.ip_assignment]}`}>
                                {e.ip_source === 'node' ? 'From SSH host' : assignmentLabel(e.ip_assignment)}
                              </span>
                            )}
                          </td>
                          <td className="px-4 py-2 font-mono text-gray-400 whitespace-nowrap">{e.mac || '–'}</td>
                          <td className="px-4 py-2 text-gray-400">{e.vlan || '–'}</td>
                          <td className="px-4 py-2 text-gray-400 whitespace-nowrap">
                            {e.connected_to && byId[e.connected_to] ? byId[e.connected_to].name : '–'}
                            {e.port && <span className="text-gray-500"> ({e.port})</span>}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
          {!subnets.length && <p className="text-sm text-gray-500 text-center py-10">Nothing to show yet.</p>}
        </div>
      )}

      {view === 'map' && <NetworkMap entries={entries} onOpen={setOpen} />}

      {view === 'notes' && (
        <NotesView
          key={notesKey}
          pages={pages}
          entries={entries}
          selectedId={pageId}
          onSelect={setPageId}
          draftFor={draftFor}
          onDraftClosed={() => setDraftFor(undefined)}
          onChanged={load}
          onOpenEntry={setOpen}
        />
      )}

      {open !== undefined && (
        <EntryModal
          key={open?.id ?? 'new'}
          entry={open}
          entries={entries}
          pages={pages}
          issues={issues}
          onClose={() => setOpen(undefined)}
          onSaved={() => {
            setOpen(undefined);
            load();
          }}
          onOpenPage={openPage}
          onNewPage={newPageFor}
        />
      )}
    </div>
  );
};
