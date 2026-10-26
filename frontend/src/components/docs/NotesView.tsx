import React, { useMemo, useState } from 'react';
import { FileText, Plus, Pencil, Save, Trash2, Loader2, Search, Eye, AlertCircle } from 'lucide-react';
import { api } from '../../api';
import type { DocEntry, DocPage, DocPageInput } from '../../types';
import { Markdown } from '../Markdown';
import { btnDanger, btnNeutral, btnPrimary, card, inputCls, labelCls } from './shared';

const TEMPLATE = `## What it is

## How it's set up
1.

## How to get back in
- Admin page:
- Credentials: in the password manager (not here)

## Gotchas
`;

interface Props {
  pages: DocPage[];
  entries: DocEntry[];
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  /** Start with a new page about this node or device open. */
  draftFor?: string;
  /** The draft passed in draftFor was saved, cancelled or left for another page. */
  onDraftClosed: () => void;
  onChanged: () => Promise<void>;
  onOpenEntry: (e: DocEntry) => void;
}

export const NotesView: React.FC<Props> = ({
  pages,
  entries,
  selectedId,
  onSelect,
  draftFor,
  onDraftClosed,
  onChanged,
  onOpenEntry,
}) => {
  const [query, setQuery] = useState('');
  const [tag, setTag] = useState<string | null>(null);
  const [draft, setDraft] = useState<(DocPageInput & { id?: string }) | null>(() =>
    draftFor ? { title: '', body: TEMPLATE, entry_ids: [draftFor], tags: [] } : null
  );
  const [tagsText, setTagsText] = useState('');
  const [preview, setPreview] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const byId = useMemo(() => Object.fromEntries(entries.map((e) => [e.id, e])), [entries]);
  const tags = useMemo(() => [...new Set(pages.flatMap((p) => p.tags))].sort(), [pages]);
  const selected = pages.find((p) => p.id === selectedId) ?? null;

  const filtered = pages.filter((p) => {
    if (tag && !p.tags.includes(tag)) return false;
    const q = query.trim().toLowerCase();
    return !q || p.title.toLowerCase().includes(q) || p.body.toLowerCase().includes(q);
  });

  const startEdit = (page: DocPage) => {
    setDraft({ id: page.id, title: page.title, body: page.body, entry_ids: page.entry_ids, tags: page.tags });
    setTagsText(page.tags.join(', '));
    setPreview(false);
    setError(null);
  };

  const save = async () => {
    if (!draft) return;
    setSaving(true);
    setError(null);
    try {
      const { id, ...rest } = draft;
      const input = { ...rest, tags: tagsText.split(',').map((t) => t.trim()).filter(Boolean) };
      const saved = id ? await api.updateDocPage(id, input) : await api.createDocPage(input);
      await onChanged();
      closeDraft();
      onSelect(saved.id);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const remove = async (page: DocPage) => {
    if (!window.confirm(`Delete “${page.title}”?`)) return;
    try {
      await api.deleteDocPage(page.id);
      onSelect(null);
      await onChanged();
    } catch (err: any) {
      setError(err.message);
    }
  };

  const closeDraft = () => {
    setDraft(null);
    onDraftClosed();
  };

  const toggleEntry = (id: string) =>
    setDraft((d) => d && { ...d, entry_ids: d.entry_ids.includes(id) ? d.entry_ids.filter((x) => x !== id) : [...d.entry_ids, id] });

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[280px_1fr] gap-4">
      <div className={`${card} p-3 space-y-3 self-start`}>
        <button
          className={`${btnPrimary} w-full justify-center`}
          onClick={() => {
            setDraft({ title: '', body: TEMPLATE, entry_ids: [], tags: [] });
            setTagsText('');
            setPreview(false);
            setError(null);
            onSelect(null);
          }}
        >
          <Plus className="w-3.5 h-3.5" /> New page
        </button>
        <div className="relative">
          <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-gray-500" />
          <input className={`${inputCls} pl-8 text-xs`} placeholder="Search notes" value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
        {tags.length > 0 && (
          <div className="flex flex-wrap gap-1">
            {tags.map((t) => (
              <button
                key={t}
                onClick={() => setTag(tag === t ? null : t)}
                aria-pressed={tag === t}
                className={`px-2 py-0.5 rounded-full text-[11px] border ${
                  tag === t ? 'bg-cyan-500/15 border-cyan-500/40 text-cyan-300' : 'border-dark-600 text-gray-400 hover:text-gray-200'
                }`}
              >
                {t}
              </button>
            ))}
          </div>
        )}
        <div className="space-y-0.5 max-h-[60vh] overflow-y-auto">
          {filtered.map((p) => (
            <button
              key={p.id}
              onClick={() => {
                closeDraft();
                onSelect(p.id);
              }}
              className={`w-full text-left px-2.5 py-2 rounded-lg text-sm ${
                p.id === selectedId && !draft ? 'bg-cyan-500/10 text-cyan-300' : 'text-gray-300 hover:bg-dark-700'
              }`}
            >
              <span className="flex items-center gap-2">
                <FileText className="w-3.5 h-3.5 flex-shrink-0 text-gray-500" />
                <span className="truncate">{p.title}</span>
              </span>
              <span className="block text-[11px] text-gray-500 pl-[22px]">Updated {p.updated_at.slice(0, 10)}</span>
            </button>
          ))}
          {!filtered.length && (
            <p className="text-xs text-gray-500 px-2 py-4 text-center">
              {pages.length ? 'No pages match.' : 'No pages yet. Runbooks, rebuild steps and how-tos go here.'}
            </p>
          )}
        </div>
      </div>

      <div className={`${card} p-5 min-h-[50vh]`}>
        {error && (
          <div className="mb-4 p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-center gap-2">
            <AlertCircle className="w-4 h-4 flex-shrink-0" /> {error}
          </div>
        )}
        {draft ? (
          <div className="space-y-4">
            <input
              className={`${inputCls} text-lg font-semibold`}
              placeholder="Page title, e.g. Rebuilding the media server"
              value={draft.title}
              autoFocus
              onChange={(e) => setDraft({ ...draft, title: e.target.value })}
            />
            <div>
              <div className="flex items-center justify-between mb-1">
                <span className={labelCls}>Body (Markdown)</span>
                <button className="text-[11px] text-cyan-400 hover:underline flex items-center gap-1" onClick={() => setPreview((p) => !p)}>
                  {preview ? <Pencil className="w-3 h-3" /> : <Eye className="w-3 h-3" />} {preview ? 'Edit' : 'Preview'}
                </button>
              </div>
              {preview ? (
                <div className="min-h-[300px] p-3 rounded-lg bg-dark-900 border border-dark-600">
                  <Markdown text={draft.body || '_Nothing yet._'} />
                </div>
              ) : (
                <textarea
                  className={`${inputCls} h-[300px] font-mono text-xs`}
                  value={draft.body}
                  onChange={(e) => setDraft({ ...draft, body: e.target.value })}
                />
              )}
              <p className="text-[11px] text-gray-500 mt-1">Keep passwords and keys in your password manager, not in the docs.</p>
            </div>
            <label className="block">
              <span className={labelCls}>Tags (comma separated)</span>
              <input
                className={inputCls}
                placeholder="runbook, network"
                value={tagsText}
                onChange={(e) => setTagsText(e.target.value)}
              />
            </label>
            <div>
              <span className={labelCls}>About</span>
              <div className="flex flex-wrap gap-1.5">
                {entries.map((e) => (
                  <button
                    key={e.id}
                    onClick={() => toggleEntry(e.id)}
                    aria-pressed={draft.entry_ids.includes(e.id)}
                    className={`px-2 py-1 rounded-md text-xs border ${
                      draft.entry_ids.includes(e.id)
                        ? 'bg-cyan-500/15 border-cyan-500/40 text-cyan-300'
                        : 'border-dark-600 text-gray-400 hover:text-gray-200'
                    }`}
                  >
                    {e.name}
                  </button>
                ))}
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <button className={btnNeutral} onClick={closeDraft} disabled={saving}>
                Cancel
              </button>
              <button className={btnPrimary} onClick={save} disabled={saving || !draft.title.trim()}>
                {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />} Save page
              </button>
            </div>
          </div>
        ) : selected ? (
          <article>
            <div className="flex flex-col sm:flex-row sm:items-start gap-3 mb-2">
              <div className="flex-1 min-w-0">
                <h2 className="text-xl font-bold text-white break-words">{selected.title}</h2>
                <p className="text-xs text-gray-500 mt-1">
                  Updated {selected.updated_at.slice(0, 16).replace('T', ' ')}
                  {selected.tags.length > 0 && ` · ${selected.tags.join(', ')}`}
                </p>
              </div>
              <div className="flex gap-2">
                <button className={btnNeutral} onClick={() => startEdit(selected)}>
                  <Pencil className="w-3.5 h-3.5" /> Edit
                </button>
                <button className={btnDanger} onClick={() => remove(selected)} aria-label="Delete page">
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
            {selected.entry_ids.length > 0 && (
              <div className="flex flex-wrap gap-1.5 mb-3">
                {selected.entry_ids
                  .filter((id) => byId[id])
                  .map((id) => (
                    <button
                      key={id}
                      onClick={() => onOpenEntry(byId[id])}
                      className="px-2 py-0.5 rounded-md bg-dark-900 border border-dark-600 text-xs text-gray-300 hover:border-cyan-500"
                    >
                      {byId[id].name}
                    </button>
                  ))}
              </div>
            )}
            <Markdown text={selected.body} />
          </article>
        ) : (
          <div className="h-full flex flex-col items-center justify-center text-center text-gray-500 py-16">
            <FileText className="w-8 h-8 mb-3" />
            <p className="text-sm">Pick a page, or start a new one.</p>
          </div>
        )}
      </div>
    </div>
  );
};
