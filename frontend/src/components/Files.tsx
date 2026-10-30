import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Folder,
  File as FileIcon,
  FileText,
  Link2,
  HardDrive,
  House,
  ArrowUp,
  RefreshCw,
  FolderPlus,
  Upload,
  FolderUp,
  Download,
  Pencil,
  Trash2,
  Copy,
  MoveRight,
  ShieldCheck,
  ShieldAlert,
  Loader2,
  X,
  Eye,
  EyeOff,
  Save,
  AlertCircle,
  Square,
  FolderTree,
} from 'lucide-react';
import { api } from '../api';
import type { Node, FileEntry, FileListing, FileNodeInfo, FilePreview, FileTransfer, FileTransferRequest } from '../types';

const card = 'rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden';
const cardTitle = 'text-xs font-semibold tracking-wider uppercase text-gray-400';
const btn =
  'flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-40 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
const btnPrimary = `${btn} bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20`;
const btnDanger = `${btn} bg-rose-500/10 text-rose-300 border-rose-500/30 hover:bg-rose-500/20`;
const iconBtn = 'p-1.5 rounded-lg text-gray-400 hover:text-white hover:bg-dark-700 disabled:opacity-40';
const inputCls =
  'px-3 py-1.5 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200 focus:outline-none focus:border-cyan-500';

const PANES_KEY = 'homeorch:files-panes';
const DRAG_TYPE = 'application/x-homeorch-files';

interface Loc {
  nodeId: string;
  path: string;
  asRoot: boolean;
}

interface UploadBatch {
  id: string;
  label: string;
  nodeName: string;
  destination: string;
  files: number;
  done: number;
  skipped: number;
  errors: string[];
  bytesTotal: number;
  bytesSent: number;
  status: 'running' | 'done' | 'failed' | 'cancelled';
  abort: AbortController;
}

interface PickedFile {
  file: File;
  rel: string;
}

function bytes(n: number | null | undefined): string {
  let v = n || 0;
  for (const unit of ['B', 'KB', 'MB', 'GB', 'TB']) {
    if (v < 1024 || unit === 'TB') return unit === 'B' ? `${v} B` : `${v.toFixed(1)} ${unit}`;
    v /= 1024;
  }
  return `${v.toFixed(1)} TB`;
}

function modified(iso: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleString(undefined, {
    day: 'numeric',
    month: 'short',
    ...(sameYear ? { hour: '2-digit', minute: '2-digit' } : { year: 'numeric' }),
  });
}

/** '/C:/Users/me' reads as 'C:\Users\me' on Windows nodes. */
function displayPath(path: string, windows: boolean): string {
  if (!windows) return path;
  if (path === '/') return 'This PC';
  const m = path.match(/^\/([A-Za-z]):\/?(.*)$/);
  return m ? `${m[1]}:\\${m[2].replace(/\//g, '\\')}` : path;
}

function crumbs(path: string, windows: boolean): { label: string; path: string }[] {
  const out = [{ label: windows ? 'This PC' : '/', path: '/' }];
  if (path === '/') return out;
  const parts = path.split('/').filter(Boolean);
  let acc = '';
  parts.forEach((part, i) => {
    acc += `/${part}`;
    out.push({ label: part, path: windows && i === 0 ? `${acc}/` : acc });
  });
  return out;
}

function joinPath(dir: string, name: string): string {
  return dir.endsWith('/') ? `${dir}${name}` : `${dir}/${name}`;
}

function isDir(e: FileEntry): boolean {
  return e.kind === 'dir' || (e.kind === 'link' && e.target_kind === 'dir');
}

function readStoredPanes(): Loc[] | null {
  try {
    const raw = JSON.parse(localStorage.getItem(PANES_KEY) || 'null');
    if (Array.isArray(raw) && raw.length === 2) return raw.map((l) => ({ nodeId: String(l.nodeId), path: String(l.path || '.'), asRoot: false }));
  } catch {
    // ignore
  }
  return null;
}

async function entryFiles(entry: FileSystemEntry, prefix: string, out: PickedFile[]): Promise<void> {
  if (entry.isFile) {
    const file = await new Promise<File>((res, rej) => (entry as FileSystemFileEntry).file(res, rej));
    out.push({ file, rel: prefix + file.name });
  } else if (entry.isDirectory) {
    const reader = (entry as FileSystemDirectoryEntry).createReader();
    for (;;) {
      const batch = await new Promise<FileSystemEntry[]>((res, rej) => reader.readEntries(res, rej));
      if (!batch.length) break;
      for (const child of batch) await entryFiles(child, `${prefix}${entry.name}/`, out);
    }
  }
}

// ---------------------------------------------------------------------------
// Files tab
// ---------------------------------------------------------------------------

export const Files: React.FC<{ nodes: Node[] }> = ({ nodes }) => {
  const [locs, setLocs] = useState<Loc[]>(() => {
    const stored = readStoredPanes();
    if (stored && stored.every((l) => nodes.some((n) => n.id === l.nodeId))) return stored;
    const ssh = nodes.filter((n) => n.connection_type === 'ssh');
    const first = (ssh[0] ?? nodes[0])?.id ?? '';
    const second = (ssh[1] ?? ssh[0] ?? nodes[0])?.id ?? '';
    return [
      { nodeId: first, path: '.', asRoot: false },
      { nodeId: second, path: '.', asRoot: false },
    ];
  });
  const [refresh, setRefresh] = useState<[number, number]>([0, 0]);
  const [mobilePane, setMobilePane] = useState(0);
  const [showHidden, setShowHidden] = useState(false);
  const [onConflict, setOnConflict] = useState<'skip' | 'overwrite'>('skip');
  const [transfers, setTransfers] = useState<FileTransfer[]>([]);
  const [uploads, setUploads] = useState<UploadBatch[]>([]);
  const [error, setError] = useState<string | null>(null);
  const seen = useRef<Record<string, string>>({});
  const batchSeq = useRef(0);

  useEffect(() => {
    try {
      localStorage.setItem(PANES_KEY, JSON.stringify(locs.map(({ nodeId, path }) => ({ nodeId, path }))));
    } catch {
      // storage unavailable
    }
  }, [locs]);

  // Nodes can arrive after the first render (or be deleted): keep panes on real nodes.
  useEffect(() => {
    if (!nodes.length) return;
    setLocs((prev) =>
      prev.some((l) => !nodes.some((n) => n.id === l.nodeId))
        ? prev.map((l) => (nodes.some((n) => n.id === l.nodeId) ? l : { nodeId: nodes[0].id, path: '.', asRoot: false }))
        : prev
    );
  }, [nodes]);

  const setLoc = (i: number, loc: Loc) => setLocs((prev) => prev.map((l, j) => (j === i ? loc : l)));

  /** Refreshes every pane showing this node (both panes may show the same folder). */
  const refreshNode = useCallback(
    (nodeId: string) => setRefresh((prev) => [locs[0].nodeId === nodeId ? prev[0] + 1 : prev[0], locs[1].nodeId === nodeId ? prev[1] + 1 : prev[1]]),
    [locs]
  );

  const loadTransfers = useCallback(async () => {
    try {
      const list = await api.getFileTransfers();
      setTransfers(list);
      for (const t of list) {
        const before = seen.current[t.id];
        if (before && before !== t.status && !['scanning', 'running'].includes(t.status)) {
          refreshNode(t.dst_node_id);
          if (t.mode === 'move') refreshNode(t.src_node_id);
        }
        seen.current[t.id] = t.status;
      }
    } catch {
      // shown on the next action
    }
  }, [refreshNode]);

  const active = transfers.some((t) => t.status === 'scanning' || t.status === 'running');
  useEffect(() => {
    loadTransfers();
    const id = window.setInterval(loadTransfers, active ? 1000 : 10000);
    return () => window.clearInterval(id);
  }, [active, loadTransfers]);

  const startTransfer = async (from: number, sources: string[], mode: 'copy' | 'move') => {
    const src = locs[from];
    const dst = locs[1 - from];
    const req: FileTransferRequest = {
      src_node_id: src.nodeId,
      sources,
      dst_node_id: dst.nodeId,
      destination: dst.path,
      mode,
      on_conflict: onConflict,
      src_as_root: src.asRoot,
      dst_as_root: dst.asRoot,
    };
    setError(null);
    try {
      const t = await api.startFileTransfer(req);
      seen.current[t.id] = t.status;
      setTransfers((prev) => [t, ...prev]);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const startUploads = async (pane: number, picked: PickedFile[]) => {
    const loc = locs[pane];
    const node = nodes.find((n) => n.id === loc.nodeId);
    if (!picked.length || !node) return;
    const batch: UploadBatch = {
      id: String((batchSeq.current += 1)),
      label: picked.length === 1 ? picked[0].rel : `${picked.length} files`,
      nodeName: node.name,
      destination: loc.path,
      files: picked.length,
      done: 0,
      skipped: 0,
      errors: [],
      bytesTotal: picked.reduce((s, p) => s + p.file.size, 0),
      bytesSent: 0,
      status: 'running',
      abort: new AbortController(),
    };
    const update = (patch: Partial<UploadBatch>) => setUploads((prev) => prev.map((b) => (b.id === batch.id ? { ...b, ...patch } : b)));
    setUploads((prev) => [batch, ...prev]);
    let sentBefore = 0;
    const errors: string[] = [];
    let done = 0;
    let skipped = 0;
    for (const p of picked) {
      if (batch.abort.signal.aborted) break;
      try {
        await api.uploadFile(loc.nodeId, joinPath(loc.path, p.rel), p.file, {
          overwrite: onConflict === 'overwrite',
          mkdirs: p.rel.includes('/'),
          asRoot: loc.asRoot,
          signal: batch.abort.signal,
          onProgress: (sent) => update({ bytesSent: sentBefore + sent }),
        });
        done += 1;
      } catch (e) {
        const msg = (e as Error).message;
        if (batch.abort.signal.aborted) break;
        if (/already exists/i.test(msg)) skipped += 1;
        else errors.push(`${p.rel}: ${msg}`);
      }
      sentBefore += p.file.size;
      update({ done, skipped, errors: [...errors], bytesSent: sentBefore });
    }
    update({
      status: batch.abort.signal.aborted ? 'cancelled' : errors.length && !done ? 'failed' : 'done',
    });
    refreshNode(loc.nodeId);
  };

  if (!nodes.length) {
    return (
      <div className={`${card} p-8 text-center text-sm text-gray-400`}>
        Add a node in <span className="text-gray-200">Nodes</span> to browse its files.
      </div>
    );
  }

  const finished = transfers.filter((t) => !['scanning', 'running'].includes(t.status)).length + uploads.filter((u) => u.status !== 'running').length;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white flex items-center gap-2">
            <FolderTree className="w-5 h-5 text-cyan-400" /> Files
          </h2>
          <p className="text-sm text-gray-400 mt-1 max-w-2xl">
            Browse every machine over SSH (SFTP) and copy between them. Windows PCs need OpenSSH Server turned on. Drag files from
            your computer onto a folder to upload, or between the two panes to copy.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-2 text-xs text-gray-400">
            If a file exists
            <select value={onConflict} onChange={(e) => setOnConflict(e.target.value as 'skip' | 'overwrite')} className={inputCls}>
              <option value="skip">Skip it</option>
              <option value="overwrite">Replace it</option>
            </select>
          </label>
          <button className={btnNeutral} onClick={() => setShowHidden((v) => !v)} title="Show files starting with a dot">
            {showHidden ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
            {showHidden ? 'Hide hidden' : 'Show hidden'}
          </button>
        </div>
      </div>

      {error && (
        <div className="flex items-start gap-2 p-3 rounded-xl bg-rose-950/50 border border-rose-900 text-sm text-rose-300">
          <AlertCircle className="w-4 h-4 mt-0.5 flex-shrink-0" />
          <span className="flex-1 break-words">{error}</span>
          <button onClick={() => setError(null)} className="text-rose-400 hover:text-white" aria-label="Dismiss">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* On phones one pane shows at a time. */}
      <div className="lg:hidden flex rounded-lg border border-dark-600 overflow-hidden text-xs">
        {[0, 1].map((i) => (
          <button
            key={i}
            onClick={() => setMobilePane(i)}
            className={`flex-1 px-3 py-2 truncate ${mobilePane === i ? 'bg-cyan-500/10 text-cyan-300' : 'bg-dark-900 text-gray-400'}`}
          >
            {i === 0 ? 'Left' : 'Right'}: {nodes.find((n) => n.id === locs[i].nodeId)?.name ?? '?'}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {[0, 1].map((i) => (
          <div key={i} className={mobilePane === i ? '' : 'hidden lg:block'}>
            <Pane
              index={i}
              nodes={nodes}
              loc={locs[i]}
              setLoc={(l) => setLoc(i, l)}
              other={locs[1 - i]}
              refreshKey={refresh[i]}
              showHidden={showHidden}
              onTransfer={(sources, mode) => startTransfer(i, sources, mode)}
              onReceive={(sources, mode) => startTransfer(1 - i, sources, mode)}
              onUpload={(picked) => startUploads(i, picked)}
              onChanged={refreshNode}
              onError={setError}
            />
          </div>
        ))}
      </div>

      {(transfers.length > 0 || uploads.length > 0) && (
        <div className={card}>
          <div className="flex items-center justify-between px-4 py-3 border-b border-dark-700">
            <span className={cardTitle}>Transfers</span>
            {finished > 0 && (
              <button
                className={btnNeutral}
                onClick={async () => {
                  await api.clearFileTransfers().catch(() => undefined);
                  setUploads((prev) => prev.filter((u) => u.status === 'running'));
                  loadTransfers();
                }}
              >
                Clear finished
              </button>
            )}
          </div>
          <div className="divide-y divide-dark-700">
            {uploads.map((u) => (
              <TransferRow
                key={u.id}
                title={`Upload ${u.label}`}
                route={`to ${u.nodeName}: ${u.destination}`}
                status={u.status === 'running' ? 'running' : u.status === 'done' ? (u.errors.length ? 'done_with_errors' : 'done') : u.status}
                done={u.done + u.skipped + u.errors.length}
                total={u.files}
                skipped={u.skipped}
                bytesDone={u.bytesSent}
                bytesTotal={u.bytesTotal}
                errors={u.errors}
                onCancel={u.status === 'running' ? () => u.abort.abort() : undefined}
              />
            ))}
            {transfers.map((t) => (
              <TransferRow
                key={t.id}
                title={`${t.mode === 'move' ? 'Move' : 'Copy'} ${t.label}`}
                route={`${t.src_node_name} → ${t.dst_node_name}: ${t.destination}`}
                status={t.status}
                done={t.files_done}
                total={t.files_total}
                skipped={t.skipped}
                bytesDone={t.bytes_done}
                bytesTotal={t.bytes_total}
                current={t.current}
                errors={t.errors}
                onCancel={['scanning', 'running'].includes(t.status) ? () => api.cancelFileTransfer(t.id).then(loadTransfers) : undefined}
              />
            ))}
          </div>
        </div>
      )}
    </div>
  );
};

const STATUS_TEXT: Record<FileTransfer['status'], string> = {
  scanning: 'Counting files…',
  running: 'Copying',
  done: 'Done',
  done_with_errors: 'Done with errors',
  failed: 'Failed',
  cancelled: 'Cancelled',
};
const STATUS_COLOR: Record<FileTransfer['status'], string> = {
  scanning: 'text-cyan-300',
  running: 'text-cyan-300',
  done: 'text-emerald-300',
  done_with_errors: 'text-amber-300',
  failed: 'text-rose-300',
  cancelled: 'text-gray-400',
};

const TransferRow: React.FC<{
  title: string;
  route: string;
  status: FileTransfer['status'];
  done: number;
  total: number;
  skipped: number;
  bytesDone: number;
  bytesTotal: number;
  current?: string | null;
  errors: string[];
  onCancel?: () => void;
}> = ({ title, route, status, done, total, skipped, bytesDone, bytesTotal, current, errors, onCancel }) => {
  const [open, setOpen] = useState(false);
  const pct = bytesTotal ? Math.min(100, (bytesDone / bytesTotal) * 100) : status === 'done' ? 100 : 0;
  return (
    <div className="px-4 py-3 space-y-1.5">
      <div className="flex items-center gap-2 min-w-0">
        <span className="text-sm text-gray-200 truncate flex-1" title={title}>
          {title}
        </span>
        <span className={`text-xs whitespace-nowrap ${STATUS_COLOR[status]}`}>{STATUS_TEXT[status]}</span>
        {onCancel && (
          <button className={iconBtn} onClick={onCancel} title="Cancel" aria-label="Cancel">
            <Square className="w-3.5 h-3.5" />
          </button>
        )}
      </div>
      <div className="text-xs text-gray-500 truncate" title={route}>
        {route}
      </div>
      <div className="h-1.5 rounded-full bg-dark-900 overflow-hidden">
        <div
          className={`h-full ${status === 'failed' ? 'bg-rose-500' : status === 'done_with_errors' ? 'bg-amber-500' : 'bg-cyan-500'} transition-[width]`}
          style={{ width: `${pct}%` }}
        />
      </div>
      <div className="flex flex-wrap gap-x-3 text-[11px] text-gray-500">
        <span>
          {done}/{total} files
        </span>
        <span>
          {bytes(bytesDone)} of {bytes(bytesTotal)}
        </span>
        {skipped > 0 && <span>{skipped} skipped</span>}
        {current && <span className="truncate max-w-full">{current}</span>}
        {errors.length > 0 && (
          <button className="text-amber-300 hover:underline" onClick={() => setOpen((v) => !v)}>
            {errors.length} problem{errors.length === 1 ? '' : 's'}
          </button>
        )}
      </div>
      {open && (
        <ul className="text-[11px] text-amber-200/80 font-mono space-y-0.5 max-h-40 overflow-auto">
          {errors.map((e, i) => (
            <li key={i} className="break-all">
              {e}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// One pane
// ---------------------------------------------------------------------------

type SortKey = 'name' | 'size' | 'modified';

const Pane: React.FC<{
  index: number;
  nodes: Node[];
  loc: Loc;
  setLoc: (loc: Loc) => void;
  other: Loc;
  refreshKey: number;
  showHidden: boolean;
  onTransfer: (sources: string[], mode: 'copy' | 'move') => void;
  /** Items dragged here from the other pane. */
  onReceive: (sources: string[], mode: 'copy' | 'move') => void;
  onUpload: (picked: PickedFile[]) => void;
  onChanged: (nodeId: string) => void;
  onError: (msg: string) => void;
}> = ({ index, nodes, loc, setLoc, other, refreshKey, showHidden, onTransfer, onReceive, onUpload, onChanged, onError }) => {
  const node = nodes.find((n) => n.id === loc.nodeId);
  const otherNode = nodes.find((n) => n.id === other.nodeId);
  const [info, setInfo] = useState<FileNodeInfo | null>(null);
  const [listing, setListing] = useState<FileListing | null>(null);
  const [loading, setLoading] = useState(false);
  const [paneError, setPaneError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [editingPath, setEditingPath] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: 'name', desc: false });
  const [preview, setPreview] = useState<FileEntry | null>(null);
  const [rootDialog, setRootDialog] = useState(false);
  const [dropping, setDropping] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const folderInput = useRef<HTMLInputElement>(null);
  const windows = listing?.windows ?? info?.windows ?? false;

  useEffect(() => {
    folderInput.current?.setAttribute('webkitdirectory', '');
  }, []);

  useEffect(() => {
    if (!loc.nodeId) return;
    let cancelled = false;
    setInfo(null);
    api
      .getFileNodeInfo(loc.nodeId)
      .then((i) => !cancelled && setInfo(i))
      .catch((e) => !cancelled && setPaneError((e as Error).message));
    return () => {
      cancelled = true;
    };
  }, [loc.nodeId]);

  const load = useCallback(async () => {
    if (!loc.nodeId) return;
    setLoading(true);
    setPaneError(null);
    try {
      const l = await api.listFiles(loc.nodeId, loc.path, loc.asRoot);
      setListing(l);
      setSelected(new Set());
      if (l.path !== loc.path) setLoc({ ...loc, path: l.path });
    } catch (e) {
      setPaneError((e as Error).message);
    } finally {
      setLoading(false);
    }
    // setLoc is a new function each render; loc covers what matters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loc.nodeId, loc.path, loc.asRoot]);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  const go = (path: string) => {
    setFilter('');
    setLoc({ ...loc, path });
  };

  const entries = useMemo(() => {
    const list = (listing?.entries ?? []).filter(
      (e) => (showHidden || !e.name.startsWith('.')) && (!filter || e.name.toLowerCase().includes(filter.toLowerCase()))
    );
    const dir = sort.desc ? -1 : 1;
    return [...list].sort((a, b) => {
      const d = Number(isDir(b)) - Number(isDir(a));
      if (d) return d;
      if (sort.key === 'size') return ((a.size ?? 0) - (b.size ?? 0)) * dir;
      if (sort.key === 'modified') return (a.modified ?? '').localeCompare(b.modified ?? '') * dir;
      return a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }) * dir;
    });
  }, [listing, showHidden, filter, sort]);

  const selectedEntries = entries.filter((e) => selected.has(e.path));
  const sel = selectedEntries.map((e) => e.path);
  const atDriveList = windows && listing?.path === '/';
  const sameSpot = other.nodeId === loc.nodeId && other.path === listing?.path;

  const toggle = (path: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });

  const open = (e: FileEntry) => {
    if (isDir(e)) go(e.path);
    else if (e.kind === 'file' || e.target_kind === 'file') setPreview(e);
  };

  const run = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
    } catch (e) {
      onError((e as Error).message);
    }
    onChanged(loc.nodeId);
  };

  const newFolder = () => {
    const name = prompt('New folder name');
    if (!name || !listing) return;
    run(() => api.makeFolder(loc.nodeId, joinPath(listing.path, name.trim()), loc.asRoot));
  };

  const renameSelected = () => {
    const e = selectedEntries[0];
    if (!e || !listing) return;
    const name = prompt('Rename to', e.name);
    if (!name || name === e.name) return;
    run(() => api.renameFile(loc.nodeId, e.path, joinPath(listing.path, name.trim()), loc.asRoot));
  };

  const deleteSelected = () => {
    if (!sel.length) return;
    const what = sel.length === 1 ? `"${selectedEntries[0].name}"` : `${sel.length} items`;
    const folders = selectedEntries.some((e) => e.kind === 'dir');
    if (!confirm(`Delete ${what} on ${node?.name}${folders ? ', including everything inside' : ''}? This can't be undone.`)) return;
    run(() => api.deleteFiles(loc.nodeId, sel, loc.asRoot));
  };

  const download = (entries: FileEntry[]) => {
    entries.forEach((e, i) => {
      // Spaced out so the browser doesn't drop all but one of several downloads.
      window.setTimeout(() => {
        const a = document.createElement('a');
        a.href = api.fileDownloadUrl(loc.nodeId, e.path, loc.asRoot);
        a.download = '';
        document.body.appendChild(a);
        a.click();
        a.remove();
      }, i * 400);
    });
  };

  const onDrop = async (e: React.DragEvent) => {
    e.preventDefault();
    setDropping(false);
    if (!listing || atDriveList) return;
    const internal = e.dataTransfer.getData(DRAG_TYPE);
    if (internal) {
      const data = JSON.parse(internal) as { pane: number; paths: string[] };
      if (data.pane !== index) onReceive(data.paths, e.shiftKey ? 'move' : 'copy');
      return;
    }
    const items = Array.from(e.dataTransfer.items || []);
    const picked: PickedFile[] = [];
    const roots = items.map((it) => it.webkitGetAsEntry?.()).filter((x): x is FileSystemEntry => !!x);
    if (roots.length) {
      for (const r of roots) await entryFiles(r, '', picked);
    } else {
      Array.from(e.dataTransfer.files).forEach((file) => picked.push({ file, rel: file.name }));
    }
    onUpload(picked);
  };

  const rootAccess = info?.root_access;
  const sortHeader = (key: SortKey, label: string, cls = '') => (
    <button
      className={`text-left hover:text-gray-200 ${cls}`}
      onClick={() => setSort((s) => ({ key, desc: s.key === key ? !s.desc : false }))}
    >
      {label}
      {sort.key === key ? (sort.desc ? ' ↓' : ' ↑') : ''}
    </button>
  );

  return (
    <div
      className={`${card} flex flex-col ${dropping ? 'ring-2 ring-cyan-500' : ''}`}
      onDragOver={(e) => {
        if (atDriveList) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = e.dataTransfer.types.includes(DRAG_TYPE) && e.shiftKey ? 'move' : 'copy';
        setDropping(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as globalThis.Node | null)) setDropping(false);
      }}
      onDrop={onDrop}
    >
      {/* Machine, start points, root */}
      <div className="flex flex-wrap items-center gap-2 p-3 border-b border-dark-700">
        <select
          value={loc.nodeId}
          onChange={(e) => {
            setListing(null);
            setLoc({ nodeId: e.target.value, path: '.', asRoot: false });
          }}
          className={`${inputCls} min-w-0 flex-1 sm:flex-none sm:w-48`}
          aria-label="Machine"
        >
          {nodes.map((n) => (
            <option key={n.id} value={n.id}>
              {n.name}
            </option>
          ))}
        </select>
        <div className="flex items-center gap-1 flex-wrap">
          {(info?.roots ?? []).map((r) => (
            <button
              key={r.path}
              className={`${btnNeutral} !px-2`}
              onClick={() => go(r.path)}
              title={displayPath(r.path, info?.windows ?? false)}
            >
              {r.label === 'Home' ? <House className="w-3.5 h-3.5" /> : <HardDrive className="w-3.5 h-3.5" />}
              {r.label}
            </button>
          ))}
        </div>
        <div className="ml-auto flex items-center gap-1">
          {rootAccess === 'root' && (
            <span className="flex items-center gap-1 text-[11px] text-amber-300" title="This connection already runs as root">
              <ShieldAlert className="w-3.5 h-3.5" /> root
            </span>
          )}
          {rootAccess === 'ready' && (
            <button
              className={loc.asRoot ? `${btn} bg-amber-500/10 text-amber-300 border-amber-500/40` : btnNeutral}
              onClick={() => setLoc({ ...loc, asRoot: !loc.asRoot })}
              title={loc.asRoot ? 'Browsing as root. Click to go back to your user.' : `Browse as root instead of ${node?.ssh_user}`}
            >
              {loc.asRoot ? <ShieldAlert className="w-3.5 h-3.5" /> : <ShieldCheck className="w-3.5 h-3.5" />}
              {loc.asRoot ? 'Root' : 'User'}
            </button>
          )}
          {(rootAccess === 'setup' || rootAccess === 'ready') && (
            <button className={iconBtn} onClick={() => setRootDialog(true)} title="Root access settings">
              <ShieldCheck className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Path */}
      <div className="flex items-center gap-1 px-3 py-2 border-b border-dark-700 min-w-0">
        <button className={iconBtn} disabled={!listing?.parent} onClick={() => listing?.parent && go(listing.parent)} title="Up">
          <ArrowUp className="w-4 h-4" />
        </button>
        <button className={iconBtn} onClick={load} title="Refresh">
          <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
        </button>
        {editingPath !== null ? (
          <form
            className="flex-1 min-w-0"
            onSubmit={(e) => {
              e.preventDefault();
              go(editingPath.trim() || '.');
              setEditingPath(null);
            }}
          >
            <input
              autoFocus
              value={editingPath}
              onChange={(e) => setEditingPath(e.target.value)}
              onBlur={() => setEditingPath(null)}
              onKeyDown={(e) => e.key === 'Escape' && setEditingPath(null)}
              className={`${inputCls} w-full font-mono`}
              aria-label="Path"
            />
          </form>
        ) : (
          <div
            className="flex-1 min-w-0 flex items-center gap-0.5 overflow-x-auto text-xs font-mono text-gray-300 cursor-text whitespace-nowrap"
            onClick={(e) => e.target === e.currentTarget && listing && setEditingPath(displayPath(listing.path, windows))}
            title="Click empty space to type a path"
          >
            {listing &&
              crumbs(listing.path, windows).map((c, i, all) => (
                <React.Fragment key={c.path}>
                  {(windows ? i > 0 : i > 1) && <span className="text-gray-600">{windows ? (i === 1 ? '›' : '\\') : '/'}</span>}
                  <button
                    className={`px-1 py-0.5 rounded hover:bg-dark-700 ${i === all.length - 1 ? 'text-white' : 'text-gray-400'}`}
                    onClick={() => go(c.path)}
                  >
                    {c.label}
                  </button>
                </React.Fragment>
              ))}
            <button
              className="ml-1 px-1 text-gray-600 hover:text-gray-300"
              onClick={() => listing && setEditingPath(displayPath(listing.path, windows))}
              title="Type a path"
            >
              <Pencil className="w-3 h-3" />
            </button>
          </div>
        )}
      </div>

      {/* Actions */}
      <div className="flex flex-wrap items-center gap-1.5 px-3 py-2 border-b border-dark-700">
        <button className={btnNeutral} onClick={newFolder} disabled={!listing || atDriveList}>
          <FolderPlus className="w-3.5 h-3.5" /> Folder
        </button>
        <button className={btnNeutral} onClick={() => fileInput.current?.click()} disabled={!listing || atDriveList}>
          <Upload className="w-3.5 h-3.5" /> Upload
        </button>
        <button className={btnNeutral} onClick={() => folderInput.current?.click()} disabled={!listing || atDriveList} title="Upload a folder">
          <FolderUp className="w-3.5 h-3.5" />
        </button>
        <span className="w-px h-5 bg-dark-600 mx-0.5" />
        <button className={btnNeutral} onClick={() => download(selectedEntries)} disabled={!sel.length || atDriveList} title="Folders download as .zip">
          <Download className="w-3.5 h-3.5" />
        </button>
        <button className={btnNeutral} onClick={renameSelected} disabled={sel.length !== 1 || atDriveList} title="Rename">
          <Pencil className="w-3.5 h-3.5" />
        </button>
        <button className={btnDanger} onClick={deleteSelected} disabled={!sel.length || atDriveList} title="Delete">
          <Trash2 className="w-3.5 h-3.5" />
        </button>
        <span className="w-px h-5 bg-dark-600 mx-0.5" />
        <button
          className={btnPrimary}
          onClick={() => onTransfer(sel, 'copy')}
          disabled={!sel.length || atDriveList}
          title={`Copy to ${otherNode?.name}: ${other.path}`}
        >
          <Copy className="w-3.5 h-3.5" /> Copy<span className="hidden lg:inline">{index === 0 ? ' →' : ' ←'}</span>
        </button>
        <button
          className={btnPrimary}
          onClick={() => {
            if (confirm(`Move ${sel.length} item(s) from ${node?.name} to ${otherNode?.name}: ${other.path}?`)) onTransfer(sel, 'move');
          }}
          disabled={!sel.length || atDriveList || sameSpot}
          title={`Move to ${otherNode?.name}: ${other.path}`}
        >
          <MoveRight className={`w-3.5 h-3.5 ${index === 1 ? 'rotate-180' : ''}`} /> Move
        </button>
        <input
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
          placeholder="Filter"
          className={`${inputCls} ml-auto w-24 sm:w-32`}
          aria-label="Filter"
        />
        <input
          ref={fileInput}
          type="file"
          multiple
          hidden
          onChange={(e) => {
            onUpload(Array.from(e.target.files ?? []).map((file) => ({ file, rel: file.name })));
            e.target.value = '';
          }}
        />
        <input
          ref={folderInput}
          type="file"
          hidden
          onChange={(e) => {
            onUpload(Array.from(e.target.files ?? []).map((file) => ({ file, rel: file.webkitRelativePath || file.name })));
            e.target.value = '';
          }}
        />
      </div>

      {/* Listing */}
      <div className="h-[55vh] min-h-[320px] overflow-auto">
        {paneError && (
          <div className="m-3 flex items-start gap-2 p-3 rounded-xl bg-rose-950/50 border border-rose-900 text-xs text-rose-300">
            <AlertCircle className="w-4 h-4 flex-shrink-0" />
            <span className="break-words">{paneError}</span>
          </div>
        )}
        {!listing && loading && (
          <div className="flex items-center justify-center h-full text-gray-500">
            <Loader2 className="w-5 h-5 animate-spin" />
          </div>
        )}
        {listing && (
          <table className="w-full text-xs">
            <thead className="sticky top-0 bg-dark-800 text-gray-500 z-10">
              <tr className="border-b border-dark-700">
                <th className="w-8 pl-3 py-2">
                  <input
                    type="checkbox"
                    aria-label="Select all"
                    checked={entries.length > 0 && selected.size === entries.length}
                    onChange={(e) => setSelected(e.target.checked ? new Set(entries.map((x) => x.path)) : new Set())}
                    className="accent-cyan-500"
                  />
                </th>
                <th className="text-left font-medium py-2">{sortHeader('name', 'Name')}</th>
                <th className="text-right font-medium py-2 px-2 w-20">{sortHeader('size', 'Size', 'w-full text-right')}</th>
                <th className="text-left font-medium py-2 px-2 hidden sm:table-cell w-32">{sortHeader('modified', 'Modified')}</th>
                {!windows && <th className="text-left font-medium py-2 pr-3 hidden 2xl:table-cell w-24">Mode</th>}
              </tr>
            </thead>
            <tbody>
              {entries.map((e) => {
                const dir = isDir(e);
                const Icon = atDriveList ? HardDrive : e.kind === 'link' ? Link2 : dir ? Folder : /\.(txt|md|log|conf|cfg|ini|ya?ml|json|toml|sh|py|env)$/i.test(e.name) ? FileText : FileIcon;
                const isSel = selected.has(e.path);
                return (
                  <tr
                    key={e.path}
                    draggable={!atDriveList}
                    onDragStart={(ev) => {
                      const paths = isSel ? sel : [e.path];
                      ev.dataTransfer.setData(DRAG_TYPE, JSON.stringify({ pane: index, paths }));
                      ev.dataTransfer.effectAllowed = 'copyMove';
                    }}
                    onClick={() => !atDriveList && toggle(e.path)}
                    onDoubleClick={() => open(e)}
                    className={`border-b border-dark-700/50 cursor-default select-none ${isSel ? 'bg-cyan-500/10' : 'hover:bg-dark-700/40'}`}
                  >
                    <td className="pl-3 py-1.5" onClick={(ev) => ev.stopPropagation()}>
                      {!atDriveList && (
                        <input type="checkbox" checked={isSel} onChange={() => toggle(e.path)} className="accent-cyan-500" aria-label={`Select ${e.name}`} />
                      )}
                    </td>
                    <td className="py-1.5 max-w-0 w-full">
                      <button
                        className="flex items-center gap-2 min-w-0 max-w-full text-left hover:text-cyan-300"
                        onClick={(ev) => {
                          ev.stopPropagation();
                          open(e);
                        }}
                        title={e.kind === 'link' ? `${e.name} (link${e.target_kind === 'broken' ? ', broken' : ''})` : e.name}
                      >
                        <Icon className={`w-4 h-4 flex-shrink-0 ${dir ? 'text-cyan-400' : e.target_kind === 'broken' ? 'text-rose-400' : 'text-gray-500'}`} />
                        <span className={`truncate ${dir ? 'text-gray-100' : 'text-gray-300'}`}>{e.name}</span>
                      </button>
                    </td>
                    <td className="py-1.5 px-2 text-right text-gray-500 whitespace-nowrap">{dir || e.size === null ? '' : bytes(e.size)}</td>
                    <td className="py-1.5 px-2 text-gray-500 whitespace-nowrap hidden sm:table-cell">{modified(e.modified)}</td>
                    {!windows && <td className="py-1.5 pr-3 text-gray-600 font-mono whitespace-nowrap hidden 2xl:table-cell">{e.mode}</td>}
                  </tr>
                );
              })}
              {!entries.length && (
                <tr>
                  <td colSpan={5} className="py-10 text-center text-gray-500">
                    {filter ? 'Nothing matches the filter.' : 'This folder is empty.'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        )}
      </div>
      <div className="px-3 py-2 border-t border-dark-700 text-[11px] text-gray-500 flex items-center gap-2">
        <span>
          {entries.length} item{entries.length === 1 ? '' : 's'}
          {sel.length > 0 && `, ${sel.length} selected (${bytes(selectedEntries.reduce((s, e) => s + (isDir(e) ? 0 : e.size ?? 0), 0))})`}
        </span>
        {loc.asRoot && <span className="ml-auto text-amber-300">as root</span>}
        {!loc.asRoot && node && node.connection_type === 'ssh' && <span className="ml-auto">as {node.ssh_user}</span>}
      </div>

      {preview && (
        <PreviewDialog
          nodeId={loc.nodeId}
          asRoot={loc.asRoot}
          entry={preview}
          windows={windows}
          onClose={() => setPreview(null)}
          onSaved={() => onChanged(loc.nodeId)}
          onDownload={() => download([preview])}
        />
      )}
      {rootDialog && node && info && (
        <RootDialog
          node={node}
          info={info}
          onClose={() => setRootDialog(false)}
          onChanged={(i) => {
            setInfo(i);
            if (i.root_access !== 'ready' && loc.asRoot) setLoc({ ...loc, asRoot: false });
          }}
        />
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Dialogs
// ---------------------------------------------------------------------------

const Modal: React.FC<{ title: string; onClose: () => void; children: React.ReactNode; footer?: React.ReactNode; wide?: boolean }> = ({
  title,
  onClose,
  children,
  footer,
  wide,
}) => (
  <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm" onClick={onClose}>
    <div
      className={`bg-dark-800 border border-dark-700 rounded-2xl w-full shadow-2xl max-h-[90vh] flex flex-col ${wide ? 'max-w-4xl' : 'max-w-lg'}`}
      onClick={(e) => e.stopPropagation()}
    >
      <div className="flex items-center justify-between gap-2 p-4 border-b border-dark-700">
        <h3 className="text-base font-bold text-white truncate">{title}</h3>
        <button onClick={onClose} className="p-1.5 text-gray-400 hover:text-white rounded-lg hover:bg-dark-700" aria-label="Close">
          <X className="w-4 h-4" />
        </button>
      </div>
      <div className="flex-1 overflow-auto p-4 space-y-3">{children}</div>
      {footer && <div className="p-4 border-t border-dark-700 flex flex-wrap justify-end gap-2">{footer}</div>}
    </div>
  </div>
);

const PreviewDialog: React.FC<{
  nodeId: string;
  asRoot: boolean;
  entry: FileEntry;
  windows: boolean;
  onClose: () => void;
  onSaved: () => void;
  onDownload: () => void;
}> = ({ nodeId, asRoot, entry, windows, onClose, onSaved, onDownload }) => {
  const [data, setData] = useState<FilePreview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api
      .previewFile(nodeId, entry.path, asRoot)
      .then(setData)
      .catch((e) => setErr((e as Error).message));
  }, [nodeId, entry.path, asRoot]);

  const save = async () => {
    if (draft === null) return;
    setSaving(true);
    setErr(null);
    try {
      await api.saveTextFile(nodeId, entry.path, draft, asRoot);
      setData((d) => (d ? { ...d, text: draft, size: new Blob([draft]).size } : d));
      setDraft(null);
      onSaved();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const editable = data && !data.binary && !data.truncated;
  return (
    <Modal
      title={entry.name}
      onClose={onClose}
      wide
      footer={
        <>
          <span className="mr-auto self-center text-xs text-gray-500 truncate max-w-full">{displayPath(entry.path, windows)}</span>
          <button className={btnNeutral} onClick={onDownload}>
            <Download className="w-3.5 h-3.5" /> Download
          </button>
          {editable && draft === null && (
            <button className={btnPrimary} onClick={() => setDraft(data.text)}>
              <Pencil className="w-3.5 h-3.5" /> Edit
            </button>
          )}
          {draft !== null && (
            <>
              <button className={btnNeutral} onClick={() => setDraft(null)}>
                Discard
              </button>
              <button className={btnPrimary} onClick={save} disabled={saving}>
                {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />} Save
              </button>
            </>
          )}
        </>
      }
    >
      {err && <div className="text-xs text-rose-300">{err}</div>}
      {!data && !err && <Loader2 className="w-5 h-5 animate-spin text-gray-500" />}
      {data?.binary && <div className="text-sm text-gray-400">This looks like a binary file ({bytes(data.size)}). Download it to open it.</div>}
      {data && !data.binary && draft === null && (
        <>
          {data.truncated && <div className="text-xs text-amber-300">Showing the first 512 KB of {bytes(data.size)}. Download it for the rest.</div>}
          <pre className="text-xs font-mono text-gray-200 whitespace-pre-wrap break-all bg-dark-900 rounded-lg p-3 border border-dark-700">
            {data.text || <span className="text-gray-500">Empty file</span>}
          </pre>
        </>
      )}
      {draft !== null && (
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          spellCheck={false}
          className="w-full h-[55vh] text-xs font-mono text-gray-200 bg-dark-900 rounded-lg p-3 border border-dark-600 focus:outline-none focus:border-cyan-500"
        />
      )}
    </Modal>
  );
};

const RootDialog: React.FC<{ node: Node; info: FileNodeInfo; onClose: () => void; onChanged: (info: FileNodeInfo) => void }> = ({
  node,
  info,
  onClose,
  onChanged,
}) => {
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const enabled = info.root_access === 'ready';

  const act = async () => {
    setBusy(true);
    setErr(null);
    try {
      const next = enabled ? await api.disableRootFiles(node.id) : await api.enableRootFiles(node.id, password);
      onChanged(next);
      onClose();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title={`Root access on ${node.name}`}
      onClose={onClose}
      footer={
        <>
          <button className={btnNeutral} onClick={onClose}>
            Close
          </button>
          <button className={enabled ? btnDanger : btnPrimary} onClick={act} disabled={busy}>
            {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            {enabled ? 'Turn off root access' : 'Enable root access'}
          </button>
        </>
      }
    >
      {enabled ? (
        <p className="text-sm text-gray-300">
          {node.ssh_user} can start the SFTP server as root, so the Files tab can switch a pane to <b>Root</b>. Turning it off removes
          HomeOrch's sudoers rule. If {node.ssh_user} has passwordless sudo of its own, root stays available.
        </p>
      ) : (
        <>
          <p className="text-sm text-gray-300">
            Files are read and written as <span className="font-mono">{node.ssh_user}</span>, so system folders and other users' files are
            off limits. Enabling root access adds a sudoers rule that lets {node.ssh_user} start the SFTP server as root, and nothing
            else. Each pane then has a <b>User / Root</b> switch.
          </p>
          <p className="text-xs text-amber-300/90 flex items-start gap-1.5">
            <ShieldAlert className="w-4 h-4 flex-shrink-0" />
            Anyone with HomeOrch's API token could then change any file on {node.name}.
          </p>
          <label className="block text-xs text-gray-400">
            Sudo password for {node.ssh_user} (used once, not stored)
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && act()}
              className={`${inputCls} w-full mt-1`}
              autoComplete="off"
            />
          </label>
        </>
      )}
      {err && <div className="text-xs text-rose-300 whitespace-pre-wrap">{err}</div>}
    </Modal>
  );
};
