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
  ArrowLeftRight,
  ClipboardCopy,
  ClipboardPaste,
  Scissors,
  RotateCcw,
  Keyboard,
} from 'lucide-react';
import { api } from '../api';
import type {
  Node,
  FileConflictMode,
  FileEntry,
  FileListing,
  FileNodeInfo,
  FilePreview,
  FileTransfer,
  FileTransferRequest,
} from '../types';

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

/** Where files come from: a node, read as the SSH user or as root. */
interface Source {
  nodeId: string;
  asRoot: boolean;
}

/** What Copy / Cut put aside, to paste into any folder on any machine. */
interface Clip extends Source {
  nodeName: string;
  paths: string[];
  mode: 'copy' | 'move';
}

/** What a drag from a pane carries. */
interface DragData extends Source {
  pane: number;
  paths: string[];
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

function duration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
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
  if (!windows && !/^\/[A-Za-z]:(\/|$)/.test(path)) return path;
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

function baseName(path: string): string {
  return path.replace(/\/+$/, '').split('/').pop() || path;
}

function isDir(e: FileEntry): boolean {
  return e.kind === 'dir' || (e.kind === 'link' && e.target_kind === 'dir');
}

function itemsLabel(paths: string[]): string {
  return paths.length === 1 ? `"${baseName(paths[0])}"` : `${paths.length} items`;
}

/** True when keys typed here belong to a text field, not to the pane's shortcuts. */
function typingIn(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  if (el instanceof HTMLInputElement) return el.type !== 'checkbox';
  return el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement || el.isContentEditable;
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

/** Files dropped from the computer. Must be read before the drop handler awaits anything. */
function droppedFiles(dt: DataTransfer): Promise<PickedFile[]> {
  const roots = Array.from(dt.items || [])
    .map((it) => it.webkitGetAsEntry?.())
    .filter((x): x is FileSystemEntry => !!x);
  const plain = Array.from(dt.files).map((file) => ({ file, rel: file.name }));
  return (async () => {
    if (!roots.length) return plain;
    const picked: PickedFile[] = [];
    for (const r of roots) await entryFiles(r, '', picked);
    return picked;
  })();
}

const CONFLICT_TEXT: Record<FileConflictMode, string> = {
  skip: 'Skip it',
  overwrite: 'Replace it',
  rename: 'Keep both',
};

// ---------------------------------------------------------------------------
// Files tab
// ---------------------------------------------------------------------------

export const Files: React.FC<{ nodes: Node[] }> = ({ nodes }) => {
  // The node list may still be loading on the first render: keep the stored panes until it arrives.
  const [locs, setLocs] = useState<Loc[]>(() => {
    const stored = readStoredPanes();
    if (stored && (!nodes.length || stored.every((l) => nodes.some((n) => n.id === l.nodeId)))) return stored;
    return [0, 1].map((i) => ({ nodeId: defaultNode(nodes, i), path: '.', asRoot: false }));
  });
  const [refresh, setRefresh] = useState<[number, number]>([0, 0]);
  const [activePane, setActivePane] = useState(0);
  const [showHidden, setShowHidden] = useState(false);
  const [onConflict, setOnConflict] = useState<FileConflictMode>('skip');
  const [clip, setClip] = useState<Clip | null>(null);
  const [transfers, setTransfers] = useState<FileTransfer[]>([]);
  const [uploads, setUploads] = useState<UploadBatch[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [showKeys, setShowKeys] = useState(false);
  const seen = useRef<Record<string, string>>({});
  const batchSeq = useRef(0);
  const transfersRef = useRef<HTMLDivElement>(null);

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
        ? prev.map((l, i) => (nodes.some((n) => n.id === l.nodeId) ? l : { nodeId: defaultNode(nodes, i), path: '.', asRoot: false }))
        : prev
    );
    setClip((c) => (c && !nodes.some((n) => n.id === c.nodeId) ? null : c));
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

  const track = (t: FileTransfer) => {
    seen.current[t.id] = t.status;
    setTransfers((prev) => [t, ...prev.filter((x) => x.id !== t.id)]);
  };

  /** Copies or moves `sources` from one machine into a folder on (possibly) another. */
  const startTransfer = async (src: Source, sources: string[], dst: Loc, mode: 'copy' | 'move') => {
    if (!sources.length) return;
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
      track(await api.startFileTransfer(req));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const startUploads = async (pane: number, picked: PickedFile[], dir?: string) => {
    const loc = locs[pane];
    const destination = dir ?? loc.path;
    const node = nodes.find((n) => n.id === loc.nodeId);
    if (!picked.length || !node) return;
    const batch: UploadBatch = {
      id: String((batchSeq.current += 1)),
      label: picked.length === 1 ? picked[0].rel : `${picked.length} files`,
      nodeName: node.name,
      destination,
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
      let rel = p.rel;
      // "Keep both" for uploads: ask the server for a free name by trying "name (copy)".
      for (let attempt = 1; ; attempt += 1) {
        try {
          await api.uploadFile(loc.nodeId, joinPath(destination, rel), p.file, {
            overwrite: onConflict === 'overwrite',
            mkdirs: rel.includes('/'),
            asRoot: loc.asRoot,
            signal: batch.abort.signal,
            onProgress: (sent) => update({ bytesSent: sentBefore + sent }),
          });
          done += 1;
        } catch (e) {
          const msg = (e as Error).message;
          if (batch.abort.signal.aborted) break;
          if (/already exists/i.test(msg) && onConflict === 'rename' && attempt < 50) {
            rel = copyName(p.rel, attempt);
            continue;
          }
          if (/already exists/i.test(msg)) skipped += 1;
          else errors.push(`${p.rel}: ${msg}`);
        }
        break;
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
  const running = [
    ...transfers.filter((t) => ['scanning', 'running'].includes(t.status)).map((t) => [t.bytes_done, t.bytes_total]),
    ...uploads.filter((u) => u.status === 'running').map((u) => [u.bytesSent, u.bytesTotal]),
  ];
  const runningTotal = running.reduce((s, [, total]) => s + total, 0);
  const runningPct = runningTotal ? Math.round((running.reduce((s, [d]) => s + d, 0) / runningTotal) * 100) : 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white flex items-center gap-2">
            <FolderTree className="w-5 h-5 text-cyan-400" /> Files
          </h2>
          <p className="text-sm text-gray-400 mt-1 max-w-2xl">
            Browse every machine over SSH (SFTP) and copy between them. Drag files onto a folder or the other pane, or use Copy / Cut and
            Paste to send them to any machine. Windows PCs need OpenSSH Server turned on.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {running.length > 0 && (
            <button
              className={`${btn} bg-cyan-500/10 text-cyan-300 border-cyan-500/30`}
              onClick={() => transfersRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })}
              title="Show transfers"
            >
              <Loader2 className="w-3.5 h-3.5 animate-spin" /> {running.length} transfer{running.length === 1 ? '' : 's'} · {runningPct}%
            </button>
          )}
          <label className="flex items-center gap-2 text-xs text-gray-400">
            If a file exists
            <select value={onConflict} onChange={(e) => setOnConflict(e.target.value as FileConflictMode)} className={inputCls}>
              {(Object.keys(CONFLICT_TEXT) as FileConflictMode[]).map((k) => (
                <option key={k} value={k}>
                  {CONFLICT_TEXT[k]}
                </option>
              ))}
            </select>
          </label>
          <button className={btnNeutral} onClick={() => setShowHidden((v) => !v)} title="Show dotfiles and Windows system files">
            {showHidden ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
            {showHidden ? 'Hide hidden' : 'Show hidden'}
          </button>
          <button className={`${btnNeutral} hidden lg:flex`} onClick={() => setLocs((prev) => [prev[1], prev[0]])} title="Swap the two panes">
            <ArrowLeftRight className="w-3.5 h-3.5" />
          </button>
          <button className={`${btnNeutral} hidden lg:flex`} onClick={() => setShowKeys((v) => !v)} title="Keyboard shortcuts">
            <Keyboard className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {showKeys && (
        <div className={`${card} p-4 text-xs text-gray-400 grid sm:grid-cols-2 lg:grid-cols-3 gap-x-6 gap-y-1.5`}>
          {[
            ['Click / Ctrl+click / Shift+click', 'Select one / add / select a range'],
            ['Double-click, Enter', 'Open folder or file'],
            ['Backspace', 'Up one folder'],
            ['Ctrl+A', 'Select everything'],
            ['Ctrl+C, Ctrl+X', 'Copy or cut to the clipboard'],
            ['Ctrl+V', 'Paste into this folder (any machine)'],
            ['F5 / F6', 'Copy / move to the other pane'],
            ['F2, Delete', 'Rename, delete'],
            ['Drag + Ctrl / Shift', 'Copy / move without asking'],
          ].map(([k, v]) => (
            <div key={k} className="flex gap-2">
              <span className="font-mono text-gray-200 whitespace-nowrap">{k}</span>
              <span>{v}</span>
            </div>
          ))}
        </div>
      )}

      {error && (
        <div className="flex items-start gap-2 p-3 rounded-xl bg-rose-950/50 border border-rose-900 text-sm text-rose-300">
          <AlertCircle className="w-4 h-4 mt-0.5 flex-shrink-0" />
          <span className="flex-1 break-words">{error}</span>
          <button onClick={() => setError(null)} className="text-rose-400 hover:text-white" aria-label="Dismiss">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {clip && (
        <div className="flex flex-wrap items-center gap-2 p-3 rounded-xl bg-cyan-950/40 border border-cyan-900 text-sm text-cyan-200">
          {clip.mode === 'move' ? <Scissors className="w-4 h-4 flex-shrink-0" /> : <ClipboardCopy className="w-4 h-4 flex-shrink-0" />}
          <span className="flex-1 min-w-0 break-words">
            {clip.mode === 'move' ? 'Cut' : 'Copied'} {itemsLabel(clip.paths)} from <b>{clip.nodeName}</b>. Open any folder on any machine and
            press Paste (Ctrl+V).
          </span>
          <button onClick={() => setClip(null)} className="text-cyan-400 hover:text-white" aria-label="Clear clipboard" title="Clear">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* On phones one pane shows at a time. */}
      <div className="lg:hidden flex rounded-lg border border-dark-600 overflow-hidden text-xs">
        {[0, 1].map((i) => (
          <button
            key={i}
            onClick={() => setActivePane(i)}
            className={`flex-1 px-3 py-2 truncate ${activePane === i ? 'bg-cyan-500/10 text-cyan-300' : 'bg-dark-900 text-gray-400'}`}
          >
            {i === 0 ? 'Left' : 'Right'}: {nodes.find((n) => n.id === locs[i].nodeId)?.name ?? '?'}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {[0, 1].map((i) => (
          <div key={i} className={activePane === i ? '' : 'hidden lg:block'}>
            <Pane
              index={i}
              nodes={nodes}
              loc={locs[i]}
              setLoc={(l) => setLoc(i, l)}
              other={locs[1 - i]}
              active={activePane === i}
              onActivate={() => setActivePane(i)}
              refreshKey={refresh[i]}
              showHidden={showHidden}
              clip={clip}
              setClip={setClip}
              onTransfer={startTransfer}
              onUpload={(picked, dir) => startUploads(i, picked, dir)}
              onChanged={refreshNode}
              onError={setError}
            />
          </div>
        ))}
      </div>

      {(transfers.length > 0 || uploads.length > 0) && (
        <div className={card} ref={transfersRef}>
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
                key={`u${u.id}`}
                title={`Upload ${u.label}`}
                route={`to ${u.nodeName}: ${displayPath(u.destination, false)}`}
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
                route={`${t.src_node_name} → ${t.dst_node_name}: ${displayPath(t.destination, false)}`}
                status={t.status}
                done={t.files_done}
                total={t.files_total}
                skipped={t.skipped}
                bytesDone={t.bytes_done}
                bytesTotal={t.bytes_total}
                current={t.current}
                errors={t.errors}
                elapsed={t.finished_at ? (Date.parse(t.finished_at) - Date.parse(t.started_at)) / 1000 : undefined}
                onCancel={['scanning', 'running'].includes(t.status) ? () => api.cancelFileTransfer(t.id).then(loadTransfers) : undefined}
                onRetry={
                  ['failed', 'cancelled', 'done_with_errors'].includes(t.status)
                    ? () =>
                        api
                          .retryFileTransfer(t.id)
                          .then(track)
                          .catch((e) => setError((e as Error).message))
                    : undefined
                }
              />
            ))}
          </div>
        </div>
      )}
    </div>
  );
};

/** The left pane starts on the first SSH machine, the right one on the second. */
function defaultNode(nodes: Node[], pane: number): string {
  const ssh = nodes.filter((n) => n.connection_type === 'ssh');
  return (ssh[pane] ?? ssh[0] ?? nodes[0])?.id ?? '';
}

/** "photo.jpg" -> "photo (copy).jpg", "photo (copy 2).jpg"... (folders in the path stay as they are). */
function copyName(rel: string, n: number): string {
  const slash = rel.lastIndexOf('/');
  const dir = rel.slice(0, slash + 1);
  const name = rel.slice(slash + 1);
  const dot = name.lastIndexOf('.');
  const [stem, ext] = dot > 0 ? [name.slice(0, dot), name.slice(dot)] : [name, ''];
  return `${dir}${stem} (copy${n === 1 ? '' : ` ${n}`})${ext}`;
}

const STATUS_TEXT: Record<FileTransfer['status'], string> = {
  scanning: 'Counting files…',
  running: 'Copying',
  done: 'Done',
  done_with_errors: 'Done with problems',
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
  elapsed?: number;
  onCancel?: () => void;
  onRetry?: () => void;
}> = ({ title, route, status, done, total, skipped, bytesDone, bytesTotal, current, errors, elapsed, onCancel, onRetry }) => {
  const [open, setOpen] = useState(false);
  const [rate, setRate] = useState<number | null>(null);
  const sample = useRef<{ bytes: number; at: number } | null>(null);
  const running = status === 'running';

  // Speed from how fast bytes_done moves, smoothed so the ETA doesn't jump around.
  useEffect(() => {
    if (!running) {
      sample.current = null;
      setRate(null);
      return;
    }
    const now = performance.now();
    const prev = sample.current;
    if (!prev) {
      sample.current = { bytes: bytesDone, at: now };
    } else if (now - prev.at >= 500) {
      const r = Math.max(0, (bytesDone - prev.bytes) / ((now - prev.at) / 1000));
      setRate((old) => (old === null ? r : old * 0.6 + r * 0.4));
      sample.current = { bytes: bytesDone, at: now };
    }
  }, [bytesDone, running]);

  const pct = bytesTotal ? Math.min(100, (bytesDone / bytesTotal) * 100) : status === 'done' ? 100 : 0;
  const eta = rate && rate > 0 && bytesTotal > bytesDone ? (bytesTotal - bytesDone) / rate : null;
  return (
    <div className="px-4 py-3 space-y-1.5">
      <div className="flex items-center gap-2 min-w-0">
        <span className="text-sm text-gray-200 truncate flex-1" title={title}>
          {title}
        </span>
        <span className={`text-xs whitespace-nowrap ${STATUS_COLOR[status]}`}>
          {STATUS_TEXT[status]}
          {running && bytesTotal > 0 && ` ${Math.floor(pct)}%`}
        </span>
        {onRetry && (
          <button className={iconBtn} onClick={onRetry} title="Run again (files already there are skipped)" aria-label="Retry">
            <RotateCcw className="w-3.5 h-3.5" />
          </button>
        )}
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
        {rate !== null && <span>{bytes(rate)}/s</span>}
        {eta !== null && <span>{duration(eta)} left</span>}
        {!running && elapsed !== undefined && elapsed >= 1 && (
          <span>
            took {duration(elapsed)}
            {bytesDone > 0 && ` (${bytes(bytesDone / elapsed)}/s)`}
          </span>
        )}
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

interface DropMenu {
  x: number;
  y: number;
  data: DragData;
  dir: string;
}

const Pane: React.FC<{
  index: number;
  nodes: Node[];
  loc: Loc;
  setLoc: (loc: Loc) => void;
  other: Loc;
  active: boolean;
  onActivate: () => void;
  refreshKey: number;
  showHidden: boolean;
  clip: Clip | null;
  setClip: (clip: Clip | null) => void;
  onTransfer: (src: Source, sources: string[], dst: Loc, mode: 'copy' | 'move') => void;
  /** Files from the computer, into `dir` (default: the open folder). */
  onUpload: (picked: PickedFile[], dir?: string) => void;
  onChanged: (nodeId: string) => void;
  onError: (msg: string) => void;
}> = ({ index, nodes, loc, setLoc, other, active, onActivate, refreshKey, showHidden, clip, setClip, onTransfer, onUpload, onChanged, onError }) => {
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
  const [dropRow, setDropRow] = useState<string | null>(null);
  const [dropMenu, setDropMenu] = useState<DropMenu | null>(null);
  const anchor = useRef<string | null>(null);
  const listedPath = useRef<string | null>(null);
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
      // A refresh of the same folder keeps the selection (minus anything that went away).
      const samePlace = listedPath.current === `${loc.nodeId}:${l.path}`;
      listedPath.current = `${loc.nodeId}:${l.path}`;
      setListing(l);
      setSelected((prev) => (samePlace ? new Set(l.entries.filter((e) => prev.has(e.path)).map((e) => e.path)) : new Set()));
      if (!samePlace) anchor.current = null;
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
      (e) => (showHidden || !e.hidden) && (!filter || e.name.toLowerCase().includes(filter.toLowerCase()))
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
  const here: Loc | null = listing && !atDriveList ? { ...loc, path: listing.path } : null;
  const source: Source = { nodeId: loc.nodeId, asRoot: loc.asRoot };

  const toggle = (path: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });

  /** Explorer-style: click selects one, Ctrl/Cmd+click adds, Shift+click selects a range. */
  const clickRow = (e: FileEntry, ev: React.MouseEvent) => {
    if (ev.shiftKey && anchor.current) {
      const a = entries.findIndex((x) => x.path === anchor.current);
      const b = entries.findIndex((x) => x.path === e.path);
      if (a >= 0 && b >= 0) {
        const range = entries.slice(Math.min(a, b), Math.max(a, b) + 1).map((x) => x.path);
        setSelected((prev) => new Set([...(ev.ctrlKey || ev.metaKey ? prev : []), ...range]));
        return;
      }
    }
    anchor.current = e.path;
    if (ev.ctrlKey || ev.metaKey) toggle(e.path);
    else setSelected(new Set([e.path]));
  };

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
    if (!e || !listing || sel.length !== 1) return;
    const name = prompt('Rename to', e.name);
    if (!name || name === e.name) return;
    run(() => api.renameFile(loc.nodeId, e.path, joinPath(listing.path, name.trim()), loc.asRoot));
  };

  const deleteSelected = () => {
    if (!sel.length) return;
    const folders = selectedEntries.some((e) => e.kind === 'dir');
    if (!confirm(`Delete ${itemsLabel(sel)} on ${node?.name}${folders ? ', including everything inside' : ''}? This can't be undone.`)) return;
    run(() => api.deleteFiles(loc.nodeId, sel, loc.asRoot));
  };

  const toOther = (mode: 'copy' | 'move') => {
    if (!sel.length) return;
    if (mode === 'move' && !confirm(`Move ${itemsLabel(sel)} from ${node?.name} to ${otherNode?.name}: ${other.path}?`)) return;
    onTransfer(source, sel, other, mode);
  };

  const toClipboard = (mode: 'copy' | 'move') => {
    if (!sel.length || !node) return;
    setClip({ ...source, nodeName: node.name, paths: sel, mode });
  };

  const paste = (dir?: string) => {
    if (!clip || !here) return;
    onTransfer(clip, clip.paths, { ...here, path: dir ?? here.path }, clip.mode);
    if (clip.mode === 'move') setClip(null);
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

  /** A drop on the pane (into the open folder) or on a folder row (into that folder). */
  const handleDrop = async (ev: React.DragEvent, dir: string) => {
    ev.preventDefault();
    ev.stopPropagation();
    setDropping(false);
    setDropRow(null);
    if (!here) return;
    const internal = ev.dataTransfer.getData(DRAG_TYPE);
    if (internal) {
      const data = JSON.parse(internal) as DragData;
      const sameNode = data.nodeId === loc.nodeId && data.asRoot === loc.asRoot;
      // Dropping back where the items already are does nothing.
      if (sameNode && (data.paths.includes(dir) || data.paths.every((p) => p.slice(0, p.lastIndexOf('/')) === dir.replace(/\/$/, '')))) return;
      if (ev.ctrlKey || ev.metaKey || ev.altKey) onTransfer(data, data.paths, { ...here, path: dir }, 'copy');
      else if (ev.shiftKey) onTransfer(data, data.paths, { ...here, path: dir }, 'move');
      else setDropMenu({ x: ev.clientX, y: ev.clientY, data, dir });
      return;
    }
    onUpload(await droppedFiles(ev.dataTransfer), dir);
  };

  const onKeyDown = (ev: React.KeyboardEvent) => {
    if (typingIn(ev.target) || preview || rootDialog) return;
    const mod = ev.ctrlKey || ev.metaKey;
    const key = ev.key;
    const handled = () => {
      ev.preventDefault();
      ev.stopPropagation();
    };
    if (mod && key.toLowerCase() === 'a') {
      handled();
      if (!atDriveList) setSelected(new Set(entries.map((e) => e.path)));
    } else if (mod && key.toLowerCase() === 'c' && !window.getSelection()?.toString()) {
      handled();
      toClipboard('copy');
    } else if (mod && key.toLowerCase() === 'x') {
      handled();
      toClipboard('move');
    } else if (mod && key.toLowerCase() === 'v') {
      handled();
      paste();
    } else if (key === 'F5') {
      handled();
      toOther('copy');
    } else if (key === 'F6') {
      handled();
      toOther('move');
    } else if (key === 'F2') {
      handled();
      renameSelected();
    } else if (key === 'Delete') {
      handled();
      deleteSelected();
    } else if (key === 'Backspace') {
      handled();
      if (listing?.parent) go(listing.parent);
    } else if (key === 'Enter' && selectedEntries.length === 1) {
      handled();
      open(selectedEntries[0]);
    } else if (key === 'Escape') {
      setSelected(new Set());
    } else if ((key === 'ArrowDown' || key === 'ArrowUp') && entries.length) {
      handled();
      const at = entries.findIndex((e) => e.path === anchor.current);
      const next = entries[Math.max(0, Math.min(entries.length - 1, at < 0 ? 0 : at + (key === 'ArrowDown' ? 1 : -1)))];
      anchor.current = next.path;
      setSelected(new Set([next.path]));
      document.getElementById(rowId(index, next.path))?.scrollIntoView({ block: 'nearest' });
    }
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
  const visibleAllSelected = entries.length > 0 && entries.every((e) => selected.has(e.path));

  return (
    <div
      tabIndex={0}
      onMouseDown={onActivate}
      onFocus={onActivate}
      onKeyDown={onKeyDown}
      className={`${card} flex flex-col outline-none ${dropping ? 'ring-2 ring-cyan-500' : active ? 'lg:border-cyan-500/40' : ''}`}
      onDragOver={(e) => {
        if (!here) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = e.shiftKey ? 'move' : 'copy';
        setDropping(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as globalThis.Node | null)) {
          setDropping(false);
          setDropRow(null);
        }
      }}
      onDrop={(e) => listing && handleDrop(e, listing.path)}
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
              {n.os_type === 'windows' ? ' (Windows)' : ''}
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
        <button className={iconBtn} disabled={!listing?.parent} onClick={() => listing?.parent && go(listing.parent)} title="Up (Backspace)">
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
              placeholder={windows ? 'C:\\Users\\me or ~' : '/srv/data or ~/Downloads'}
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
        <button className={btnNeutral} onClick={newFolder} disabled={!here} title="New folder">
          <FolderPlus className="w-3.5 h-3.5" /> Folder
        </button>
        <button className={btnNeutral} onClick={() => fileInput.current?.click()} disabled={!here} title="Upload files from this computer">
          <Upload className="w-3.5 h-3.5" /> Upload
        </button>
        <button className={btnNeutral} onClick={() => folderInput.current?.click()} disabled={!here} title="Upload a folder from this computer">
          <FolderUp className="w-3.5 h-3.5" />
        </button>
        <span className="w-px h-5 bg-dark-600 mx-0.5" />
        <button className={btnNeutral} onClick={() => download(selectedEntries)} disabled={!sel.length || atDriveList} title="Download (folders as .zip)">
          <Download className="w-3.5 h-3.5" />
        </button>
        <button className={btnNeutral} onClick={renameSelected} disabled={sel.length !== 1 || atDriveList} title="Rename (F2)">
          <Pencil className="w-3.5 h-3.5" />
        </button>
        <button className={btnDanger} onClick={deleteSelected} disabled={!sel.length || atDriveList} title="Delete (Del)">
          <Trash2 className="w-3.5 h-3.5" />
        </button>
        <span className="w-px h-5 bg-dark-600 mx-0.5" />
        <button
          className={btnPrimary}
          onClick={() => toOther('copy')}
          disabled={!sel.length || atDriveList}
          title={`Copy to ${otherNode?.name}: ${other.path} (F5)`}
        >
          <Copy className="w-3.5 h-3.5" /> Copy<span className="hidden lg:inline">{index === 0 ? '→' : '←'}</span>
          <span className="lg:hidden">to {otherNode?.name}</span>
        </button>
        <button
          className={btnPrimary}
          onClick={() => toOther('move')}
          disabled={!sel.length || atDriveList || sameSpot}
          title={`Move to ${otherNode?.name}: ${other.path} (F6)`}
        >
          <MoveRight className={`w-3.5 h-3.5 ${index === 1 ? 'lg:rotate-180' : ''}`} /> Move
        </button>
        <span className="w-px h-5 bg-dark-600 mx-0.5" />
        <button className={btnNeutral} onClick={() => toClipboard('copy')} disabled={!sel.length || atDriveList} title="Copy to the clipboard, to paste on any machine (Ctrl+C)">
          <ClipboardCopy className="w-3.5 h-3.5" />
        </button>
        <button className={btnNeutral} onClick={() => toClipboard('move')} disabled={!sel.length || atDriveList} title="Cut, to move with Paste (Ctrl+X)">
          <Scissors className="w-3.5 h-3.5" />
        </button>
        <button
          className={clip ? btnPrimary : btnNeutral}
          onClick={() => paste()}
          disabled={!clip || !here}
          title={clip ? `Paste ${itemsLabel(clip.paths)} from ${clip.nodeName} here (Ctrl+V)` : 'Copy or cut something first'}
        >
          <ClipboardPaste className="w-3.5 h-3.5" /> Paste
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
                  {!atDriveList && (
                    <input
                      type="checkbox"
                      aria-label="Select all"
                      checked={visibleAllSelected}
                      onChange={(e) => setSelected(e.target.checked ? new Set(entries.map((x) => x.path)) : new Set())}
                      className="accent-cyan-500"
                    />
                  )}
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
                const Icon = atDriveList ? HardDrive : e.kind === 'link' ? Link2 : dir ? Folder : /\.(txt|md|log|conf|cfg|ini|ya?ml|json|toml|sh|ps1|py|env)$/i.test(e.name) ? FileText : FileIcon;
                const isSel = selected.has(e.path);
                const isDropRow = dropRow === e.path;
                return (
                  <tr
                    key={e.path}
                    id={rowId(index, e.path)}
                    draggable={!atDriveList}
                    onDragStart={(ev) => {
                      const paths = isSel ? sel : [e.path];
                      if (!isSel) setSelected(new Set([e.path]));
                      const data: DragData = { ...source, pane: index, paths };
                      ev.dataTransfer.setData(DRAG_TYPE, JSON.stringify(data));
                      ev.dataTransfer.effectAllowed = 'copyMove';
                    }}
                    onDragOver={(ev) => {
                      if (!dir || atDriveList) return;
                      ev.preventDefault();
                      ev.stopPropagation();
                      ev.dataTransfer.dropEffect = ev.shiftKey ? 'move' : 'copy';
                      setDropping(false);
                      setDropRow(e.path);
                    }}
                    onDragLeave={(ev) => {
                      if (!ev.currentTarget.contains(ev.relatedTarget as globalThis.Node | null)) setDropRow((r) => (r === e.path ? null : r));
                    }}
                    onDrop={(ev) => dir && !atDriveList && handleDrop(ev, e.path)}
                    onClick={(ev) => (atDriveList ? open(e) : clickRow(e, ev))}
                    onDoubleClick={() => !atDriveList && open(e)}
                    className={`border-b border-dark-700/50 cursor-default select-none ${
                      isDropRow ? 'bg-cyan-500/20 outline outline-1 outline-cyan-500' : isSel ? 'bg-cyan-500/10' : 'hover:bg-dark-700/40'
                    } ${e.hidden ? 'opacity-60' : ''}`}
                  >
                    <td className="pl-3 py-1.5" onClick={(ev) => ev.stopPropagation()}>
                      {!atDriveList && (
                        <input
                          type="checkbox"
                          checked={isSel}
                          onChange={() => {
                            anchor.current = e.path;
                            toggle(e.path);
                          }}
                          className="accent-cyan-500"
                          aria-label={`Select ${e.name}`}
                        />
                      )}
                    </td>
                    <td className="py-1.5 max-w-0 w-full">
                      <span
                        className="flex items-center gap-2 min-w-0 max-w-full"
                        title={e.kind === 'link' ? `${e.name} (link${e.target_kind === 'broken' ? ', broken' : ''})` : e.name}
                      >
                        <Icon className={`w-4 h-4 flex-shrink-0 ${dir ? 'text-cyan-400' : e.target_kind === 'broken' ? 'text-rose-400' : 'text-gray-500'}`} />
                        {dir ? (
                          // Folders open with one click on their name, like links; the rest of the row selects.
                          <button
                            className={`truncate text-left hover:text-cyan-300 hover:underline ${dir ? 'text-gray-100' : 'text-gray-300'}`}
                            onClick={(ev) => {
                              if (ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
                              ev.stopPropagation();
                              open(e);
                            }}
                          >
                            {e.name}
                          </button>
                        ) : (
                          <span className="truncate text-gray-300">{e.name}</span>
                        )}
                      </span>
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
                    {filter
                      ? 'Nothing matches the filter.'
                      : listing.entries.length
                        ? 'Only hidden files here. Use "Show hidden" to see them.'
                        : 'This folder is empty. Drop files here to copy them in.'}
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
        {sel.length === 1 && !isDir(selectedEntries[0]) && (
          <button className="text-cyan-400 hover:underline" onClick={() => open(selectedEntries[0])}>
            Open
          </button>
        )}
        {loc.asRoot && <span className="ml-auto text-amber-300">as root</span>}
        {!loc.asRoot && node && node.connection_type === 'ssh' && <span className="ml-auto">as {node.ssh_user}</span>}
      </div>

      {dropMenu && (
        <DropMenuPopover
          menu={dropMenu}
          nodes={nodes}
          target={node?.name ?? '?'}
          targetWindows={windows}
          onPick={(mode) => {
            if (here) onTransfer(dropMenu.data, dropMenu.data.paths, { ...here, path: dropMenu.dir }, mode);
            setDropMenu(null);
          }}
          onClose={() => setDropMenu(null)}
        />
      )}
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

function rowId(pane: number, path: string): string {
  return `files-${pane}-${path}`;
}

/** After dragging items between folders: copy or move? (Ctrl or Shift while dropping skips this.) */
const DropMenuPopover: React.FC<{
  menu: DropMenu;
  nodes: Node[];
  target: string;
  targetWindows: boolean;
  onPick: (mode: 'copy' | 'move') => void;
  onClose: () => void;
}> = ({ menu, nodes, target, targetWindows, onPick, onClose }) => {
  const from = nodes.find((n) => n.id === menu.data.nodeId)?.name ?? '?';
  const left = Math.min(menu.x, window.innerWidth - 272);
  const top = Math.min(menu.y, window.innerHeight - 160);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50" onMouseDown={onClose}>
      <div
        className="absolute w-64 rounded-xl bg-dark-800 border border-dark-600 shadow-2xl p-1.5 text-sm"
        style={{ left: Math.max(8, left), top: Math.max(8, top) }}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="px-2.5 py-1.5 text-[11px] text-gray-500 break-words">
          {itemsLabel(menu.data.paths)} from {from} to {target}: {displayPath(menu.dir, targetWindows)}
        </div>
        <button autoFocus className="w-full flex items-center gap-2 px-2.5 py-2 rounded-lg text-gray-200 hover:bg-dark-700" onClick={() => onPick('copy')}>
          <Copy className="w-4 h-4 text-cyan-400" /> Copy here
        </button>
        <button className="w-full flex items-center gap-2 px-2.5 py-2 rounded-lg text-gray-200 hover:bg-dark-700" onClick={() => onPick('move')}>
          <MoveRight className="w-4 h-4 text-cyan-400" /> Move here
        </button>
        <button className="w-full flex items-center gap-2 px-2.5 py-2 rounded-lg text-gray-400 hover:bg-dark-700" onClick={onClose}>
          <X className="w-4 h-4" /> Cancel
        </button>
      </div>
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
  // Text areas turn \r\n into \n; put Windows line endings back when the file had them.
  const crlf = !!data && data.text.includes('\r\n');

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
      const text = crlf ? draft.replace(/\r?\n/g, '\r\n') : draft;
      await api.saveTextFile(nodeId, entry.path, text, asRoot);
      setData((d) => (d ? { ...d, text, size: new Blob([text]).size } : d));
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
            <button className={btnPrimary} onClick={() => setDraft(data.text.replace(/\r\n/g, '\n'))}>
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
