import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ScrollText, Radio, RefreshCw, Download, Search, Loader2, AlertCircle, WrapText, Trash2 } from 'lucide-react';
import { api, streamText } from '../api';
import type { ContainerInfo, Node } from '../types';

const card = 'rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden';
const btn =
  'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
const inputCls =
  'px-3 py-1.5 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200 focus:outline-none focus:border-cyan-500';

const TAILS = [100, 300, 1000, 5000];
const MAX_CHARS = 2_000_000;
const ERROR_RE = /\b(error|err|fatal|panic|exception|traceback|critical|failed|failure)\b/i;
const WARN_RE = /\b(warn|warning|deprecated)\b/i;

type Level = 'all' | 'warn' | 'error';

function lineClass(line: string): string {
  if (ERROR_RE.test(line)) return 'text-rose-300 bg-rose-500/5';
  if (WARN_RE.test(line)) return 'text-amber-200';
  return 'text-gray-300';
}

export const Logs: React.FC<{ nodes: Node[]; initialNodeId?: string; initialContainer?: string }> = ({
  nodes,
  initialNodeId,
  initialContainer,
}) => {
  const [nodeId, setNodeId] = useState(initialNodeId || nodes[0]?.id || '');
  const [containers, setContainers] = useState<ContainerInfo[]>([]);
  const [listError, setListError] = useState<string | null>(null);
  const [listing, setListing] = useState(false);
  const [container, setContainer] = useState(initialContainer || '');
  const [tail, setTail] = useState(300);
  const [text, setText] = useState('');
  const [loading, setLoading] = useState(false);
  const [following, setFollowing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [level, setLevel] = useState<Level>('all');
  const [wrap, setWrap] = useState(true);
  const [stickToBottom, setStickToBottom] = useState(true);
  const abortRef = useRef<AbortController | null>(null);
  // Bumped whenever the target changes or a new fetch starts, so a late response for an
  // earlier node or container is dropped instead of overwriting the current one.
  const requestRef = useRef(0);
  const nodeRef = useRef(nodeId);
  const boxRef = useRef<HTMLDivElement>(null);

  const stopFollowing = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setFollowing(false);
  }, []);

  useEffect(() => () => abortRef.current?.abort(), []);

  const loadContainers = useCallback(async () => {
    if (!nodeId) return;
    const listFor = nodeId;
    setListing(true);
    setListError(null);
    try {
      const res = await api.getContainers(nodeId);
      if (listFor !== nodeRef.current) return;
      setContainers(res.containers);
      setContainer((current) =>
        res.containers.some((c) => c.name === current) ? current : res.containers.find((c) => c.state === 'running')?.name || res.containers[0]?.name || ''
      );
    } catch (err: any) {
      if (listFor !== nodeRef.current) return;
      setContainers([]);
      setListError(err.message || 'Could not list containers');
    } finally {
      if (listFor === nodeRef.current) setListing(false);
    }
  }, [nodeId]);

  useEffect(() => {
    stopFollowing();
    nodeRef.current = nodeId;
    requestRef.current += 1;
    setText('');
    setContainers([]);
    setLoading(false);
    loadContainers();
  }, [nodeId, loadContainers, stopFollowing]);

  const load = useCallback(async () => {
    if (!nodeId || !container) return;
    stopFollowing();
    const request = ++requestRef.current;
    setLoading(true);
    setError(null);
    try {
      const logs = await api.getContainerLogs(nodeId, container, tail);
      if (request !== requestRef.current) return;
      setText(logs);
      setStickToBottom(true);
    } catch (err: any) {
      if (request !== requestRef.current) return;
      setText('');
      setError(err.message);
    } finally {
      if (request === requestRef.current) setLoading(false);
    }
  }, [nodeId, container, tail, stopFollowing]);

  // Logs are fetched on request only: picking a container (or a node, once its container list
  // is in) loads its recent lines once per target.
  const autoLoaded = useRef('');
  useEffect(() => {
    const target = `${nodeId}/${container}`;
    if (!container || listing || autoLoaded.current === target) return;
    if (!containers.some((c) => c.name === container)) return;
    autoLoaded.current = target;
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodeId, container, listing, containers]);

  const follow = async () => {
    if (following) {
      stopFollowing();
      return;
    }
    if (!nodeId || !container) return;
    const controller = new AbortController();
    abortRef.current = controller;
    requestRef.current += 1; // a pending one-off load must not overwrite the live stream
    setLoading(false);
    setFollowing(true);
    setError(null);
    setText('');
    setStickToBottom(true);
    try {
      await streamText(
        api.followContainerLogsPath(nodeId, container, Math.min(tail, 1000)),
        (chunk) => setText((prev) => (prev + chunk).slice(-MAX_CHARS)),
        {},
        controller.signal
      );
    } catch (err: any) {
      if (err.name !== 'AbortError') setError(err.message);
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
      setFollowing(false);
    }
  };

  const lines = useMemo(() => {
    const all = text.split('\n');
    if (all.length && all[all.length - 1] === '') all.pop();
    const q = query.trim().toLowerCase();
    return all.filter((line) => {
      if (level === 'error' && !ERROR_RE.test(line)) return false;
      if (level === 'warn' && !ERROR_RE.test(line) && !WARN_RE.test(line)) return false;
      return !q || line.toLowerCase().includes(q);
    });
  }, [text, query, level]);

  const totalLines = useMemo(() => (text ? text.split('\n').filter(Boolean).length : 0), [text]);
  const errorCount = useMemo(() => text.split('\n').filter((l) => ERROR_RE.test(l)).length, [text]);

  useEffect(() => {
    if (stickToBottom && boxRef.current) boxRef.current.scrollTop = boxRef.current.scrollHeight;
  }, [lines, stickToBottom]);

  const onScroll = () => {
    const el = boxRef.current;
    if (!el) return;
    setStickToBottom(el.scrollHeight - el.scrollTop - el.clientHeight < 40);
  };

  const download = () => {
    const blob = new Blob([lines.join('\n') + '\n'], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
    a.href = url;
    a.download = `${container || 'logs'}-${stamp}.log`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const node = nodes.find((n) => n.id === nodeId);
  const selected = containers.find((c) => c.name === container);

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white flex items-center gap-2">
            <ScrollText className="w-5 h-5 text-cyan-400" /> Logs
          </h2>
          <p className="text-sm text-gray-400 mt-1">
            Container logs, read from the node when you ask for them. Nothing is stored in HomeOrch.
          </p>
        </div>
      </div>

      <div className={`${card} p-4 flex flex-wrap items-end gap-3`}>
        <label className="flex flex-col gap-1 text-[11px] text-gray-400">
          Node
          <select className={inputCls} value={nodeId} onChange={(e) => setNodeId(e.target.value)}>
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {n.name}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-[11px] text-gray-400 min-w-[12rem] flex-1 sm:flex-none">
          Container
          <select
            className={inputCls}
            value={container}
            onChange={(e) => setContainer(e.target.value)}
            disabled={listing || !containers.length}
          >
            {!containers.length && <option value="">{listing ? 'Loading…' : 'No containers'}</option>}
            {containers.map((c) => (
              <option key={c.id} value={c.name}>
                {c.name}
                {c.state !== 'running' ? ` (${c.state})` : ''}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-[11px] text-gray-400">
          Lines
          <select className={inputCls} value={tail} onChange={(e) => setTail(Number(e.target.value))}>
            {TAILS.map((t) => (
              <option key={t} value={t}>
                Last {t.toLocaleString()}
              </option>
            ))}
          </select>
        </label>
        <button className={btnNeutral} onClick={load} disabled={!container || loading}>
          {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
          Load
        </button>
        <button
          onClick={follow}
          disabled={!container}
          className={`${btn} ${
            following
              ? 'bg-emerald-950 text-emerald-300 border-emerald-800'
              : 'bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20'
          }`}
        >
          <Radio className={`w-3.5 h-3.5 ${following ? 'animate-pulse' : ''}`} />
          {following ? 'Following live (stop)' : 'Follow live'}
        </button>
        <button className={btnNeutral} onClick={() => loadContainers()} disabled={listing} title="Refresh the container list">
          <RefreshCw className={`w-3.5 h-3.5 ${listing ? 'animate-spin' : ''}`} />
          Containers
        </button>
      </div>

      {listError && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-center gap-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0" /> {listError}
        </div>
      )}

      <div className={`${card} flex flex-col`}>
        <div className="flex flex-wrap items-center gap-2 p-3 border-b border-dark-700">
          <div className="relative flex-1 min-w-[10rem]">
            <Search className="w-3.5 h-3.5 text-gray-500 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              className={`${inputCls} w-full pl-8`}
              placeholder="Filter lines"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          <div className="flex rounded-lg border border-dark-600 overflow-hidden text-xs" role="group" aria-label="Level">
            {(['all', 'warn', 'error'] as Level[]).map((l) => (
              <button
                key={l}
                onClick={() => setLevel(l)}
                aria-pressed={level === l}
                className={`px-3 py-1.5 ${level === l ? 'bg-cyan-500/15 text-cyan-300' : 'bg-dark-900 text-gray-400 hover:text-gray-200'}`}
              >
                {l === 'all' ? 'All' : l === 'warn' ? 'Warnings+' : 'Errors'}
              </button>
            ))}
          </div>
          <button className={btnNeutral} onClick={() => setWrap((w) => !w)} aria-pressed={wrap} title="Wrap long lines">
            <WrapText className="w-3.5 h-3.5" /> {wrap ? 'Wrap' : 'No wrap'}
          </button>
          <button className={btnNeutral} onClick={download} disabled={!lines.length}>
            <Download className="w-3.5 h-3.5" /> Download
          </button>
          <button className={btnNeutral} onClick={() => setText('')} disabled={!text}>
            <Trash2 className="w-3.5 h-3.5" /> Clear
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-[11px] text-gray-500 border-b border-dark-700">
          <span className="font-mono truncate">
            {node?.name}
            {selected ? ` / ${selected.name} · ${selected.image} · ${selected.status}` : ''}
          </span>
          <span>
            {lines.length.toLocaleString()} of {totalLines.toLocaleString()} lines
            {errorCount > 0 && <span className="text-rose-300"> · {errorCount} look like errors</span>}
          </span>
        </div>

        {error && (
          <div className="m-3 p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-center gap-2">
            <AlertCircle className="w-4 h-4 flex-shrink-0" /> {error}
          </div>
        )}

        <div
          ref={boxRef}
          onScroll={onScroll}
          className="h-[60vh] overflow-auto bg-dark-900/80 font-mono text-[11px] leading-5 py-2"
        >
          {!lines.length ? (
            <div className="p-4 text-gray-500">
              {loading ? 'Loading logs…' : following ? 'Waiting for new lines…' : text ? 'No lines match the filter.' : 'No output.'}
            </div>
          ) : (
            lines.map((line, i) => (
              <div
                key={i}
                className={`px-4 ${wrap ? 'whitespace-pre-wrap break-all' : 'whitespace-pre'} ${lineClass(line)}`}
              >
                {line || ' '}
              </div>
            ))
          )}
        </div>
        {!stickToBottom && lines.length > 0 && (
          <button
            onClick={() => setStickToBottom(true)}
            className="m-2 self-end px-3 py-1 rounded-lg text-[11px] bg-dark-700 text-gray-200 hover:bg-dark-600"
          >
            Jump to latest
          </button>
        )}
      </div>
    </div>
  );
};
