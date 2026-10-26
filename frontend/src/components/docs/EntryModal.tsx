import React, { useEffect, useMemo, useState } from 'react';
import { X, Pencil, Save, Trash2, Loader2, ExternalLink, FileText, Plus, AlertCircle } from 'lucide-react';
import { api } from '../../api';
import type { DocEntry, DocFields, DocIssue, DocPage } from '../../types';
import { Markdown } from '../Markdown';
import {
  ASSIGNMENTS, EMPTY_FIELDS, KINDS, LINKS, STATUS_DOT, assignmentLabel, btnDanger, btnNeutral, btnPrimary, fieldsOf,
  inputCls, kindOf, labelCls, makeModel,
} from './shared';

interface Props {
  /** null = adding a new device */
  entry: DocEntry | null;
  entries: DocEntry[];
  pages: DocPage[];
  issues: DocIssue[];
  onClose: () => void;
  onSaved: () => void;
  onOpenPage: (pageId: string) => void;
  onNewPage: (entryId: string) => void;
}

const Fact: React.FC<{ label: string; value?: React.ReactNode }> = ({ label, value }) =>
  value ? (
    <div className="min-w-0">
      <div className={labelCls}>{label}</div>
      <div className="text-sm text-gray-200 break-words">{value}</div>
    </div>
  ) : null;

export const EntryModal: React.FC<Props> = ({ entry, entries, pages, issues, onClose, onSaved, onOpenPage, onNewPage }) => {
  const [editing, setEditing] = useState(!entry);
  const [name, setName] = useState(entry?.name ?? '');
  const [fields, setFields] = useState<DocFields>(entry ? fieldsOf(entry) : { ...EMPTY_FIELDS });
  const [notesPreview, setNotesPreview] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const set = <K extends keyof DocFields>(key: K, value: DocFields[K]) => setFields((f) => ({ ...f, [key]: value }));

  // Anything downstream of this entry can't be its uplink (that would make a loop).
  const uplinkOptions = useMemo(() => {
    if (!entry) return entries;
    const below = new Set([entry.id]);
    let grew = true;
    while (grew) {
      grew = false;
      for (const e of entries) {
        if (e.connected_to && below.has(e.connected_to) && !below.has(e.id)) {
          below.add(e.id);
          grew = true;
        }
      }
    }
    return entries.filter((e) => !below.has(e.id));
  }, [entry, entries]);

  const byId = useMemo(() => Object.fromEntries(entries.map((e) => [e.id, e])), [entries]);
  const related = entry ? pages.filter((p) => p.entry_ids.includes(entry.id)) : [];
  const myIssues = entry ? issues.filter((i) => i.entry_ids.includes(entry.id)) : [];
  const downstream = entry ? entries.filter((e) => e.connected_to === entry.id) : [];

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      if (!entry) await api.createDocDevice({ name: name.trim(), ...fields });
      else if (entry.source === 'node') await api.saveNodeDocs(entry.id, fields);
      else await api.updateDocDevice(entry.id, { name: name.trim(), ...fields });
      onSaved();
    } catch (err: any) {
      setError(err.message);
      setSaving(false);
    }
  };

  const remove = async () => {
    if (!entry || !window.confirm(`Remove ${entry.name} from the docs?`)) return;
    setSaving(true);
    try {
      await api.deleteDocDevice(entry.id);
      onSaved();
    } catch (err: any) {
      setError(err.message);
      setSaving(false);
    }
  };

  const Kind = kindOf(editing ? fields.kind : entry?.kind ?? 'other').icon;
  const node = entry?.node;

  const text = (key: keyof DocFields, label: string, placeholder = '', type = 'text') => (
    <label className="block">
      <span className={labelCls}>{label}</span>
      <input
        type={type}
        className={inputCls}
        value={(fields[key] as string) ?? ''}
        placeholder={placeholder}
        onChange={(e) => set(key, e.target.value as never)}
      />
    </label>
  );

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm" onClick={onClose}>
      <div
        className="bg-dark-800 border border-dark-700 rounded-2xl max-w-3xl w-full shadow-2xl max-h-[90vh] flex flex-col"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label={entry ? entry.name : 'Add a device'}
      >
        <div className="flex items-center gap-3 px-5 py-4 border-b border-dark-700">
          <div className="p-2 rounded-lg bg-cyan-500/10 text-cyan-400">
            <Kind className="w-5 h-5" />
          </div>
          <div className="min-w-0 flex-1">
            {editing && entry?.source !== 'node' ? (
              <input
                className={`${inputCls} text-base font-semibold`}
                value={name}
                autoFocus={!entry}
                placeholder="Device name, e.g. Living room switch"
                onChange={(e) => setName(e.target.value)}
              />
            ) : (
              <h3 className="text-lg font-bold text-white truncate">{entry?.name}</h3>
            )}
            <p className="text-xs text-gray-500 mt-0.5">
              {entry?.source === 'node'
                ? 'Managed by HomeOrch. Hardware and services are detected; the rest is yours to fill in.'
                : entry
                  ? 'Documented device'
                  : 'For anything HomeOrch doesn’t manage: router, switches, printers, consoles, smart home.'}
            </p>
          </div>
          <button onClick={onClose} className="p-2 rounded-lg text-gray-400 hover:bg-dark-700" aria-label="Close">
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-5 py-4 space-y-5">
          {error && (
            <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-center gap-2">
              <AlertCircle className="w-4 h-4 flex-shrink-0" /> {error}
            </div>
          )}
          {myIssues.map((i) => (
            <div key={i.message} className="p-2.5 rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-200 text-xs">
              {i.message}
            </div>
          ))}

          {node && (
            <section>
              <h4 className="text-xs font-semibold text-gray-400 mb-2 flex items-center gap-2">
                <span className={`w-2 h-2 rounded-full ${STATUS_DOT[node.status] ?? 'bg-gray-500'}`} />
                Detected by HomeOrch ({node.status})
              </h4>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 p-3 rounded-xl bg-dark-900 border border-dark-700">
                <Fact label="Hostname" value={node.hostname} />
                <Fact label="OS" value={node.os_type} />
                <Fact label="CPU" value={`${node.cpu_cores} cores`} />
                <Fact label="RAM" value={`${node.ram_gb} GB`} />
                <Fact label="Disk" value={`${node.disk_gb} GB`} />
                <Fact label="GPU" value={node.gpu} />
                <Fact label="Docker" value={node.docker_version} />
                <Fact label="Last checked" value={node.last_checked?.slice(0, 16).replace('T', ' ')} />
              </div>
              {node.services.length > 0 && (
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {node.services.map((s) =>
                    s.url ? (
                      <a
                        key={s.id}
                        href={s.url}
                        target="_blank"
                        rel="noreferrer"
                        className="flex items-center gap-1 px-2 py-1 rounded-md bg-dark-900 border border-dark-600 text-xs text-gray-300 hover:border-cyan-500 hover:text-cyan-300"
                      >
                        {s.name} <span className="text-gray-500">{s.ports.join(', ')}</span>
                        <ExternalLink className="w-3 h-3" />
                      </a>
                    ) : (
                      <span key={s.id} className="px-2 py-1 rounded-md bg-dark-900 border border-dark-600 text-xs text-gray-300">
                        {s.name} <span className="text-gray-500">{s.ports.join(', ') || 'no ports'}</span>
                      </span>
                    )
                  )}
                </div>
              )}
            </section>
          )}

          {editing ? (
            <>
              <section className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <label className="block">
                  <span className={labelCls}>Type</span>
                  <select className={inputCls} value={fields.kind} onChange={(e) => set('kind', e.target.value as DocFields['kind'])}>
                    {KINDS.map((k) => (
                      <option key={k.id} value={k.id}>
                        {k.label}
                      </option>
                    ))}
                  </select>
                </label>
                {text('ip', 'IP address', entry?.ip_source === 'node' ? `${entry.ip} (from SSH hostname)` : '192.168.1.20')}
                <label className="block">
                  <span className={labelCls}>Assignment</span>
                  <select
                    className={inputCls}
                    value={fields.ip_assignment}
                    onChange={(e) => set('ip_assignment', e.target.value as DocFields['ip_assignment'])}
                  >
                    {ASSIGNMENTS.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.label}
                      </option>
                    ))}
                  </select>
                </label>
                {text('mac', 'MAC address', 'aa:bb:cc:dd:ee:ff')}
                {text('vlan', 'VLAN / network', 'e.g. 10 or IoT')}
                {text('location', 'Location', 'e.g. Office rack, shelf 2')}
              </section>

              <section className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <label className="block">
                  <span className={labelCls}>Plugged into</span>
                  <select
                    className={inputCls}
                    value={fields.connected_to ?? ''}
                    onChange={(e) => set('connected_to', e.target.value || null)}
                  >
                    <option value="">Nothing (top of the map)</option>
                    {uplinkOptions.map((e) => (
                      <option key={e.id} value={e.id}>
                        {e.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="block">
                  <span className={labelCls}>Connection</span>
                  <select className={inputCls} value={fields.link} onChange={(e) => set('link', e.target.value as DocFields['link'])}>
                    {LINKS.map((l) => (
                      <option key={l.id} value={l.id}>
                        {l.label}
                      </option>
                    ))}
                  </select>
                </label>
                {text('port', 'Port on uplink', 'e.g. Port 4')}
              </section>

              <section className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                {text('manufacturer', 'Manufacturer', 'e.g. Ubiquiti')}
                {text('model', 'Model', 'e.g. USW-Lite-8-PoE')}
                {text('serial', 'Serial number')}
                {text('purchase_date', 'Bought', '', 'date')}
                {text('warranty_until', 'Warranty until', '', 'date')}
              </section>

              <label className="block">
                <span className={labelCls}>Specs</span>
                <textarea
                  className={`${inputCls} h-20 font-mono text-xs`}
                  value={fields.specs}
                  placeholder={node ? 'Anything HomeOrch can’t detect: disks, NICs, PSU, rack units…' : 'CPU, RAM, storage, ports, firmware…'}
                  onChange={(e) => set('specs', e.target.value)}
                />
              </label>

              <div>
                <div className="flex items-center justify-between mb-1">
                  <span className={labelCls}>Notes (Markdown)</span>
                  <button className="text-[11px] text-cyan-400 hover:underline" onClick={() => setNotesPreview((p) => !p)}>
                    {notesPreview ? 'Edit' : 'Preview'}
                  </button>
                </div>
                {notesPreview ? (
                  <div className="min-h-32 p-3 rounded-lg bg-dark-900 border border-dark-600">
                    <Markdown text={fields.notes || '_Nothing yet._'} />
                  </div>
                ) : (
                  <textarea
                    className={`${inputCls} h-40 font-mono text-xs`}
                    value={fields.notes}
                    placeholder="Setup steps, quirks, where the admin page lives… Keep passwords in your password manager, not here."
                    onChange={(e) => set('notes', e.target.value)}
                  />
                )}
              </div>
            </>
          ) : (
            entry && (
              <>
                <section className="grid grid-cols-2 sm:grid-cols-3 gap-4">
                  <Fact label="Type" value={kindOf(entry.kind).label} />
                  <Fact
                    label="IP address"
                    value={
                      entry.ip ? (
                        <span>
                          {entry.ip}{' '}
                          <span className="text-xs text-gray-500">
                            {entry.ip_source === 'node' ? '(SSH hostname)' : assignmentLabel(entry.ip_assignment)}
                          </span>
                        </span>
                      ) : (
                        <span className="text-gray-500">Not recorded</span>
                      )
                    }
                  />
                  <Fact label="MAC address" value={entry.mac} />
                  <Fact label="VLAN / network" value={entry.vlan} />
                  <Fact label="Location" value={entry.location} />
                  <Fact
                    label="Plugged into"
                    value={
                      entry.connected_to && byId[entry.connected_to]
                        ? `${byId[entry.connected_to].name}${entry.port ? `, ${entry.port}` : ''} (${LINKS.find((l) => l.id === entry.link)?.label})`
                        : undefined
                    }
                  />
                  <Fact label="Make and model" value={makeModel(entry)} />
                  <Fact label="Serial number" value={entry.serial} />
                  <Fact label="Bought" value={entry.purchase_date} />
                  <Fact label="Warranty until" value={entry.warranty_until} />
                  <Fact label="Connected devices" value={downstream.map((d) => d.name).join(', ')} />
                </section>
                {entry.specs && (
                  <section>
                    <div className={labelCls}>Specs</div>
                    <pre className="whitespace-pre-wrap text-xs text-gray-300 font-mono">{entry.specs}</pre>
                  </section>
                )}
                <section>
                  <div className={labelCls}>Notes</div>
                  {entry.notes ? <Markdown text={entry.notes} /> : <p className="text-sm text-gray-500">No notes yet.</p>}
                </section>
                <section>
                  <div className="flex items-center justify-between">
                    <div className={labelCls}>Pages about this</div>
                    <button className="text-[11px] text-cyan-400 hover:underline flex items-center gap-1" onClick={() => onNewPage(entry.id)}>
                      <Plus className="w-3 h-3" /> New page
                    </button>
                  </div>
                  {related.length ? (
                    <div className="flex flex-wrap gap-1.5 mt-1">
                      {related.map((p) => (
                        <button
                          key={p.id}
                          onClick={() => onOpenPage(p.id)}
                          className="flex items-center gap-1 px-2 py-1 rounded-md bg-dark-900 border border-dark-600 text-xs text-gray-300 hover:border-cyan-500"
                        >
                          <FileText className="w-3 h-3" /> {p.title}
                        </button>
                      ))}
                    </div>
                  ) : (
                    <p className="text-sm text-gray-500">None yet.</p>
                  )}
                </section>
              </>
            )
          )}
        </div>

        <div className="flex items-center gap-2 px-5 py-3 border-t border-dark-700">
          {entry?.source === 'device' && (
            <button className={btnDanger} onClick={remove} disabled={saving}>
              <Trash2 className="w-3.5 h-3.5" /> Remove
            </button>
          )}
          <span className="flex-1" />
          {editing ? (
            <>
              <button
                className={btnNeutral}
                onClick={() => {
                  if (!entry) return onClose();
                  setFields(fieldsOf(entry));
                  setName(entry.name);
                  setEditing(false);
                }}
                disabled={saving}
              >
                Cancel
              </button>
              <button className={btnPrimary} onClick={save} disabled={saving || (entry?.source !== 'node' && !name.trim())}>
                {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
                {entry ? 'Save' : 'Add device'}
              </button>
            </>
          ) : (
            <button className={btnPrimary} onClick={() => setEditing(true)}>
              <Pencil className="w-3.5 h-3.5" /> Edit
            </button>
          )}
        </div>
      </div>
    </div>
  );
};
