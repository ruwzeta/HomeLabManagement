import React, { useEffect, useMemo, useRef, useState } from 'react';
import type { DocEntry } from '../../types';
import { STATUS_DOT, card, kindOf } from './shared';

const W = 176;
const H = 56;
const GAP_X = 20;
const GAP_Y = 56;
const PAD = 16;
// Wide maps shrink to fit down to this scale, then scroll sideways.
const MIN_SCALE = 0.6;

interface Placed {
  entry: DocEntry;
  x: number;
  y: number;
}

/** Lays the uplink tree out top-down: leaves get a slot each, parents sit centred over their children. */
function layout(entries: DocEntry[]) {
  const byId = new Map(entries.map((e) => [e.id, e]));
  const children = new Map<string, DocEntry[]>();
  for (const e of entries) {
    if (e.connected_to && byId.has(e.connected_to)) {
      children.set(e.connected_to, [...(children.get(e.connected_to) ?? []), e]);
    }
  }
  const byName = (a: DocEntry, b: DocEntry) => a.name.localeCompare(b.name);
  for (const list of children.values()) list.sort(byName);

  const placed: Placed[] = [];
  const visited = new Set<string>();
  let slot = 0;
  let maxDepth = 0;

  const place = (e: DocEntry, depth: number): number => {
    visited.add(e.id);
    maxDepth = Math.max(maxDepth, depth);
    const kids = (children.get(e.id) ?? []).filter((c) => !visited.has(c.id));
    let x: number;
    if (!kids.length) {
      x = slot++;
    } else {
      const xs = kids.map((c) => place(c, depth + 1));
      x = (xs[0] + xs[xs.length - 1]) / 2;
    }
    placed.push({ entry: e, x, y: depth });
    return x;
  };

  const isRoot = (e: DocEntry) => !e.connected_to || !byId.has(e.connected_to);
  const roots = entries.filter((e) => isRoot(e) && children.has(e.id)).sort(byName);
  for (const r of roots) place(r, 0);
  // Entries caught in an uplink loop have no root above them; start from any of them.
  for (const e of entries) if (!visited.has(e.id) && !isRoot(e)) place(e, 0);
  const unlinked = entries.filter((e) => !visited.has(e.id)).sort(byName);

  return { placed, slots: slot, depth: maxDepth + 1, unlinked };
}

const px = (slotX: number) => PAD + slotX * (W + GAP_X);
const py = (depth: number) => PAD + depth * (H + GAP_Y);

const EntryBox: React.FC<{ entry: DocEntry; onOpen: (e: DocEntry) => void; style?: React.CSSProperties }> = ({
  entry,
  onOpen,
  style,
}) => {
  const Icon = kindOf(entry.kind).icon;
  return (
    <button
      onClick={() => onOpen(entry)}
      style={style}
      className="flex items-center gap-2 px-2.5 rounded-xl bg-dark-900 border border-dark-600 hover:border-cyan-500 text-left transition-colors"
      title={entry.name}
    >
      <span className="relative p-1.5 rounded-lg bg-cyan-500/10 text-cyan-400 flex-shrink-0">
        <Icon className="w-4 h-4" />
        {entry.node && (
          <span
            className={`absolute -top-0.5 -right-0.5 w-2 h-2 rounded-full ring-2 ring-dark-900 ${STATUS_DOT[entry.node.status] ?? 'bg-gray-500'}`}
          />
        )}
      </span>
      <span className="min-w-0">
        <span className="block text-xs font-semibold text-gray-100 truncate">{entry.name}</span>
        <span className="block text-[11px] text-gray-500 truncate font-mono">{entry.ip || kindOf(entry.kind).label}</span>
      </span>
    </button>
  );
};

export const NetworkMap: React.FC<{ entries: DocEntry[]; onOpen: (e: DocEntry) => void }> = ({ entries, onOpen }) => {
  const { placed, slots, depth, unlinked } = useMemo(() => layout(entries), [entries]);
  const pos = new Map(placed.map((p) => [p.entry.id, p]));
  const width = PAD * 2 + slots * W + Math.max(0, slots - 1) * GAP_X;
  const height = PAD * 2 + depth * H + Math.max(0, depth - 1) * GAP_Y;
  const boxRef = useRef<HTMLDivElement>(null);
  const [available, setAvailable] = useState(0);

  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const observer = new ResizeObserver(() => setAvailable(el.clientWidth));
    observer.observe(el);
    return () => observer.disconnect();
  }, [placed.length]);

  const scale = available ? Math.min(1, Math.max(MIN_SCALE, available / width)) : 1;

  // When the map still doesn't fit, start scrolled to the middle, where the top of the tree is.
  useEffect(() => {
    const el = boxRef.current;
    if (el) el.scrollLeft = (el.scrollWidth - el.clientWidth) / 2;
  }, [scale, width]);

  return (
    <div className="space-y-4">
      <div className={`${card} p-4`}>
        {placed.length ? (
          <>
            <div ref={boxRef} className="overflow-x-auto">
              <div className="mx-auto" style={{ width: width * scale, height: height * scale }}>
                <div className="relative origin-top-left" style={{ width, height, transform: scale < 1 ? `scale(${scale})` : undefined }}>
                  <svg className="absolute inset-0" width={width} height={height} aria-hidden="true">
                    {placed.map(({ entry, x, y }) => {
                      const parent = entry.connected_to ? pos.get(entry.connected_to) : undefined;
                      if (!parent || parent.y >= y) return null;
                      const x1 = px(parent.x) + W / 2;
                      const y1 = py(parent.y) + H;
                      const x2 = px(x) + W / 2;
                      const y2 = py(y);
                      const mid = y1 + GAP_Y / 2;
                      const wifi = entry.link === 'wifi';
                      return (
                        <g key={entry.id}>
                          <path
                            d={`M${x1},${y1} V${mid} H${x2} V${y2}`}
                            fill="none"
                            stroke={wifi ? '#a78bfa' : entry.link === 'virtual' ? '#64748b' : '#22d3ee'}
                            strokeOpacity={0.6}
                            strokeWidth={1.5}
                            strokeDasharray={wifi || entry.link === 'virtual' ? '4 4' : undefined}
                          />
                          {entry.port && (
                            <text x={x2 + 4} y={y2 - 6} className="fill-gray-500" fontSize={10}>
                              {entry.port}
                            </text>
                          )}
                        </g>
                      );
                    })}
                  </svg>
                  {placed.map(({ entry, x, y }) => (
                    <EntryBox
                      key={entry.id}
                      entry={entry}
                      onOpen={onOpen}
                      style={{ position: 'absolute', left: px(x), top: py(y), width: W, height: H }}
                    />
                  ))}
                </div>
              </div>
            </div>
            <div className="flex flex-wrap gap-4 mt-3 text-[11px] text-gray-500">
              <span className="flex items-center gap-1.5"><span className="w-5 border-t-2 border-cyan-400/60" /> Ethernet</span>
              <span className="flex items-center gap-1.5"><span className="w-5 border-t-2 border-dashed border-violet-400/60" /> Wi-Fi</span>
              <span className="flex items-center gap-1.5"><span className="w-5 border-t-2 border-dashed border-slate-500/60" /> Virtual</span>
            </div>
          </>
        ) : (
          <p className="text-sm text-gray-400 py-8 text-center">
            Nothing is linked yet. Open a device or node and set what it’s plugged into, and the map draws itself.
          </p>
        )}
      </div>

      {unlinked.length > 0 && (
        <div className={`${card} p-4`}>
          <h3 className="text-sm font-semibold text-gray-300 mb-1">Not on the map yet</h3>
          <p className="text-xs text-gray-500 mb-3">Set “Plugged into” on these to place them.</p>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
            {unlinked.map((e) => (
              <EntryBox key={e.id} entry={e} onOpen={onOpen} style={{ height: H }} />
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
