import React, { useState } from 'react';
import {
  Sparkles,
  ChevronDown,
  ChevronRight,
  AlertTriangle,
  Info,
  Pin,
  ArrowRight,
  WifiOff,
  X,
} from 'lucide-react';
import { AutoOptimizeResult, Node, NodePlacementSummary, PlanRecommendation, ServiceTemplate } from '../types';

interface Props {
  result: AutoOptimizeResult;
  nodes: Node[];
  catalog: ServiceTemplate[];
  onApply: () => void;
  onDismiss: () => void;
}

const SOURCE_LABEL: Record<NodePlacementSummary['source'], string> = {
  metrics: '24h metrics',
  live: 'live containers',
  spec: 'specs only',
};

const gb = (mb: number | null | undefined) => (mb == null ? '?' : (mb / 1024).toFixed(1));

const NodeCard: React.FC<{ n: NodePlacementSummary }> = ({ n }) => {
  const memPct = n.mem_used_mb != null && n.mem_total_mb ? Math.round((n.mem_used_mb / n.mem_total_mb) * 100) : null;
  return (
    <div className="p-3 rounded-lg bg-dark-900/90 border border-dark-700 text-[11px] space-y-1.5 min-w-0">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold text-white truncate" title={n.node_name}>{n.node_name}</span>
        {n.reachable === false ? (
          <span className="flex items-center gap-1 text-rose-400 whitespace-nowrap shrink-0"><WifiOff className="w-3 h-3" /> offline</span>
        ) : (
          <span className="px-1.5 py-0.5 rounded bg-dark-800 text-gray-400 whitespace-nowrap shrink-0">{SOURCE_LABEL[n.source]}</span>
        )}
      </div>
      {memPct != null ? (
        <div>
          <div className="flex justify-between text-gray-400">
            <span>RAM in use</span>
            <span className={memPct > 85 ? 'text-rose-400' : 'text-gray-300'}>
              {gb(n.mem_used_mb)} / {gb(n.mem_total_mb)} GB
            </span>
          </div>
          <div className="w-full h-1 rounded-full bg-dark-800 overflow-hidden mt-0.5">
            <div
              className={`h-full ${memPct > 85 ? 'bg-rose-500' : memPct > 70 ? 'bg-amber-500' : 'bg-cyan-500'}`}
              style={{ width: `${Math.min(memPct, 100)}%` }}
            />
          </div>
        </div>
      ) : (
        <div className="text-gray-500">RAM use not measured yet</div>
      )}
      <div className="flex flex-wrap gap-x-3 text-gray-400">
        {n.cpu_avg_percent != null && (
          <span>
            CPU avg {n.cpu_avg_percent.toFixed(0)}%{n.cpu_peak_percent != null && `, peak ${n.cpu_peak_percent.toFixed(0)}%`}
          </span>
        )}
        {n.disk_free_gb != null && (
          <span className={n.disk_free_gb < 20 ? 'text-rose-400' : ''}>{n.disk_free_gb.toFixed(0)} GB disk free</span>
        )}
        {n.uptime_percent != null && n.uptime_percent < 99 && <span>up {n.uptime_percent.toFixed(0)}%</span>}
      </div>
      <div className="text-gray-400">
        {n.source === 'spec' && n.containers.length === 0 ? 'Running containers unknown' : (
          <>{n.containers.length} running container{n.containers.length === 1 ? '' : 's'}</>
        )}
        {n.ports_in_use.length > 0 && <span className="text-gray-500">, {n.ports_in_use.length} ports bound</span>}
      </div>
      {n.unplanned_services.length > 0 && (
        <div className="text-gray-400" title="Catalog services running here that aren't in your plan. Their RAM and ports are counted.">
          Also running: <span className="text-gray-300">{n.unplanned_services.join(', ')}</span>
        </div>
      )}
    </div>
  );
};

const RecCard: React.FC<{
  rec: PlanRecommendation;
  svcName: string;
  nodeName: (id: string | null | undefined) => string | undefined;
}> = ({ rec, svcName, nodeName }) => {
  const [open, setOpen] = useState(false);
  const keep = rec.action === 'keep';
  const target = nodeName(rec.recommended_node_id);
  const from = rec.current_node_id && rec.current_node_id !== rec.recommended_node_id ? nodeName(rec.current_node_id) : undefined;
  const warnings = rec.warnings ?? [];
  const factors = rec.factors ?? [];
  const alternatives = rec.alternatives ?? [];
  const hasDetails = factors.length > 0 || alternatives.length > 0;

  return (
    <div className={`p-3 rounded-lg bg-dark-900/90 border text-xs ${warnings.length ? 'border-amber-800/60' : 'border-cyan-900/50'}`}>
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold text-cyan-300 truncate">{svcName}</span>
        {keep && (
          <span className="flex items-center gap-1 px-1.5 py-0.5 rounded bg-emerald-950/70 text-emerald-300 text-[10px] shrink-0">
            <Pin className="w-3 h-3" /> running
          </span>
        )}
      </div>
      <div className="my-1 text-[11px] font-mono text-gray-200 truncate" title={from ? `${from} → ${target}` : target}>
        {from && <span className="text-gray-500 line-through mr-1">{from}</span>}➔ {target}
      </div>
      <p className="text-gray-400">{rec.reason}</p>
      {warnings.map((w) => (
        <p key={w} className="mt-1 flex gap-1 text-amber-300">
          <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-px" />
          <span>{w}</span>
        </p>
      ))}
      {hasDetails && (
        <button
          onClick={() => setOpen(!open)}
          className="mt-1.5 flex items-center gap-0.5 text-[11px] text-gray-500 hover:text-gray-300"
        >
          {open ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
          Why this node
        </button>
      )}
      {open && (
        <div className="mt-1.5 space-y-1.5 text-[11px]">
          <ul className="space-y-0.5">
            {factors.map((f) => (
              <li
                key={f.text}
                className={f.effect === 'good' ? 'text-emerald-400' : f.effect === 'bad' ? 'text-rose-400' : 'text-gray-400'}
              >
                {f.effect === 'good' ? '+ ' : f.effect === 'bad' ? '− ' : '· '}
                {f.text}
              </li>
            ))}
          </ul>
          {alternatives.length > 0 && (
            <div className="text-gray-500">
              <div className="mb-0.5">Runners-up:</div>
              {alternatives.map((a) => (
                <div key={a.node_id} className="flex gap-1">
                  <ArrowRight className="w-3 h-3 shrink-0 mt-px" />
                  <span>
                    <span className="text-gray-300">{a.node_name}</span>
                    {a.summary ? `: ${a.summary}` : ': close second'}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export const PlacementRecommendations: React.FC<Props> = ({ result, nodes, catalog, onApply, onDismiss }) => {
  const nodeNames = new Map(nodes.map((n) => [n.id, n.name]));
  const nodeName = (id: string | null | undefined) => (id ? nodeNames.get(id) ?? id : undefined);
  const recs = result.recommendations;
  const kept = recs.filter((r) => r.action === 'keep').length;
  const changes = recs.filter((r) => r.recommended_node_id !== r.current_node_id).length;
  const flagged = recs.filter((r) => (r.warnings ?? []).length > 0).length;

  return (
    <div className="p-5 rounded-2xl bg-cyan-950/40 border border-cyan-800/60 shadow-lg space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <div className="flex items-center space-x-2">
            <Sparkles className="w-5 h-5 text-cyan-400" />
            <h2 className="text-base font-bold text-white">Recommended placement</h2>
          </div>
          <p className="text-xs text-gray-400 mt-1">
            {recs.length} service{recs.length === 1 ? '' : 's'}: {kept} already running and kept in place,{' '}
            {recs.length - kept} newly placed. {changes} change{changes === 1 ? '' : 's'} to your plan
            {flagged > 0 && <span className="text-amber-300">, {flagged} with warnings</span>}.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={onApply}
            disabled={recs.length === 0}
            className="px-4 py-1.5 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-xs font-semibold transition-colors disabled:opacity-50"
          >
            Apply all
          </button>
          <button onClick={onDismiss} className="p-1.5 text-gray-400 hover:text-white rounded-lg" title="Dismiss">
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      {result.notes.length > 0 && (
        <div className="space-y-1">
          {result.notes.map((n) => (
            <p key={n} className="flex gap-1.5 text-[11px] text-gray-400">
              <Info className="w-3.5 h-3.5 shrink-0 mt-px text-cyan-500" />
              <span>{n}</span>
            </p>
          ))}
        </div>
      )}

      {result.nodes.length > 0 && (
        <div>
          <h3 className="text-[11px] uppercase tracking-wide text-gray-500 mb-2">What's on each node now</h3>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
            {result.nodes.map((n) => (
              <NodeCard key={n.node_id} n={n} />
            ))}
          </div>
        </div>
      )}

      {recs.length === 0 ? (
        <p className="text-xs text-gray-400">Nothing to place: no enabled service can run on these nodes.</p>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3 max-h-[28rem] overflow-y-auto pr-1">
          {recs.map((rec) => (
            <RecCard
              key={rec.service_id}
              rec={rec}
              svcName={catalog.find((s) => s.id === rec.service_id)?.name || rec.service_id}
              nodeName={nodeName}
            />
          ))}
        </div>
      )}
    </div>
  );
};
