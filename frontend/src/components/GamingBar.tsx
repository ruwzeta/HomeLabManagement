import React, { useEffect } from 'react';
import { AlertTriangle, Gamepad2, Loader2, Play, X } from 'lucide-react';
import type { GamingNode } from '../types';
import { canResume, jobProgress, type Gaming } from './useGaming';

const btn =
  'flex items-center justify-center gap-2 px-3 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-200 hover:bg-dark-700`;
const btnGame = `${btn} bg-violet-500/10 text-violet-200 border-violet-500/40 hover:bg-violet-500/20`;

const gb = (mb: number) => `${(mb / 1024).toFixed(1)} GB`;
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

export const GamingButton: React.FC<{ node: GamingNode; gaming: Gaming }> = ({ node, gaming }) => {
  const working = gaming.busy === node.node_id;
  if (node.gaming.phase === 'freeing') {
    return (
      <button disabled className={btnGame}>
        <Loader2 className="w-3.5 h-3.5 animate-spin" />
        Freeing the GPU
      </button>
    );
  }
  if (node.gaming.phase !== 'off') {
    return (
      <button onClick={() => gaming.end(node.node_id)} disabled={working} className={btnNeutral}>
        {working && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
        End gaming
      </button>
    );
  }
  return (
    <button
      onClick={() => gaming.requestStart(node)}
      disabled={working}
      className={btnGame}
      title={`Stop GPU work on ${node.node_name} before you play`}
    >
      {working ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Gamepad2 className="w-3.5 h-3.5" />}
      Gaming mode
    </button>
  );
};

const stoppedSummary = (node: GamingNode) => {
  const { stopped_jobs: jobs, stopped_containers: services, unloaded_models: models } = node.gaming;
  const parts = [
    jobs.length && plural(jobs.length, 'job'),
    services.length && plural(services.length, 'service'),
    models.length && plural(models.length, 'model'),
  ].filter(Boolean);
  return parts.length ? `Stopped ${parts.join(', ')}.` : 'Nothing was using the GPU.';
};

const Problems: React.FC<{ items: string[] }> = ({ items }) => (
  <ul className="mt-1 space-y-0.5 text-xs text-amber-200/90 break-words">
    {items.map((p) => (
      <li key={p}>{p}</li>
    ))}
  </ul>
);

const Banner: React.FC<{ node: GamingNode; gaming: Gaming }> = ({ node, gaming }) => {
  const { phase, problems, free_mb: free, total_mb: total, stopped_jobs: jobs } = node.gaming;
  const attention = problems.length > 0;
  const tone = attention
    ? 'bg-amber-950/30 border-amber-700/60'
    : phase === 'ready'
      ? 'bg-emerald-950/30 border-emerald-700/60'
      : 'bg-dark-800 border-dark-600';

  let title: string;
  let detail: string | null = null;
  if (phase === 'freeing') {
    title = `Freeing the GPU on ${node.node_name}`;
    detail = 'Stopping jobs, services and models. This can take up to 15 seconds.';
  } else if (phase === 'ready') {
    title = free != null && total != null ? `Ready to play: ${gb(free)} of ${gb(total)} free` : 'Ready to play';
    detail = `${stoppedSummary(node)} New GPU jobs on ${node.node_name} are held.`;
  } else if (phase === 'attention') {
    title = `Something is still using the GPU on ${node.node_name}`;
  } else {
    title = attention ? 'Gaming mode ended, but not everything came back' : 'Gaming mode ended';
    const lost = jobs.filter((j) => !canResume(j));
    if (lost.length) detail = `Stopped, and to be started again by hand: ${lost.map((j) => j.name).join(', ')}.`;
  }

  return (
    <div role="status" className={`p-3 rounded-xl border flex flex-col sm:flex-row sm:items-center gap-3 ${tone}`}>
      <div className="flex items-start gap-3 flex-1 min-w-0">
        {phase === 'freeing' ? (
          <Loader2 className="w-5 h-5 mt-0.5 flex-shrink-0 animate-spin text-violet-300" />
        ) : attention ? (
          <AlertTriangle className="w-5 h-5 mt-0.5 flex-shrink-0 text-amber-400" />
        ) : (
          <Gamepad2 className={`w-5 h-5 mt-0.5 flex-shrink-0 ${phase === 'ready' ? 'text-emerald-400' : 'text-gray-400'}`} />
        )}
        <div className="min-w-0">
          <div className="text-sm font-semibold text-white">{title}</div>
          {detail && <div className="text-xs text-gray-300 mt-0.5">{detail}</div>}
          {attention && <Problems items={problems} />}
          {phase === 'off' && (
            <ul className="mt-1.5 space-y-1.5">
              {jobs.filter(canResume).map((j) => (
                <li key={j.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-gray-300">
                  <span className="break-words min-w-0">
                    {j.name}, stopped after {jobProgress(j)}
                  </span>
                  <button onClick={() => gaming.resume(node.node_id, j.id)} disabled={gaming.busy === node.node_id} className={btnGame}>
                    <Play className="w-3.5 h-3.5" />
                    Resume training
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
      {phase !== 'freeing' && (
        <div className="flex gap-2 flex-shrink-0">
          {phase === 'attention' && (
            <button onClick={() => gaming.requestStart(node)} disabled={gaming.busy === node.node_id} className={btnGame}>
              Try again
            </button>
          )}
          {phase === 'off' ? (
            <button onClick={() => gaming.dismiss(node.node_id)} className={btnNeutral}>
              Dismiss
            </button>
          ) : (
            <GamingButton node={node} gaming={gaming} />
          )}
        </div>
      )}
    </div>
  );
};

const ConfirmDialog: React.FC<{ gaming: Gaming }> = ({ gaming }) => {
  const { confirming, cancelStart } = gaming;
  useEffect(() => {
    if (!confirming) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && cancelStart();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });
  if (!confirming) return null;
  const resumable = confirming.jobs.filter(canResume).length;
  const all = resumable === confirming.jobs.length;
  return (
    <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4" onClick={cancelStart}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="gaming-confirm-title"
        className="w-full max-w-md rounded-2xl bg-dark-800 border border-dark-600 p-5 space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <h2 id="gaming-confirm-title" className="text-base font-bold text-white">
          Stop {plural(confirming.jobs.length, 'GPU job')}?
        </h2>
        <ul className="space-y-1 text-sm text-gray-200">
          {confirming.jobs.map((j) => (
            <li key={j.id} className="flex justify-between gap-3">
              <span className="truncate">{j.name}</span>
              <span className="text-gray-400 whitespace-nowrap">{jobProgress(j)}</span>
            </li>
          ))}
        </ul>
        <p className="text-xs text-gray-400">
          {resumable > 0 && 'You can resume training afterwards. It continues after its last finished epoch. '}
          {!all && (resumable > 0 ? 'Other jobs start from the beginning.' : 'Stopped jobs start from the beginning when you run them again.')}
        </p>
        <div className="flex justify-end gap-2">
          <button onClick={cancelStart} className={btnNeutral} autoFocus>
            Keep running
          </button>
          <button onClick={gaming.confirmStart} className={btnGame}>
            Stop and play
          </button>
        </div>
      </div>
    </div>
  );
};

/** Sits at the top of every page: the button while Gaming mode is off, its status while it is on. */
export const GamingBar: React.FC<{ gaming: Gaming; onOpenGpu: () => void }> = ({ gaming, onOpenGpu }) => {
  const { nodes, error } = gaming;
  if (!nodes.length) return null;
  const shown = nodes.filter((n) => n.gaming.phase !== 'off' || n.gaming.problems.length || n.gaming.stopped_jobs.length);
  const idle = nodes.filter((n) => n.gaming.phase === 'off');
  return (
    <>
      <div className="mb-6 space-y-3">
        {idle.length > 0 && (
          <div className="flex justify-end">
            {nodes.length === 1 ? (
              <GamingButton node={nodes[0]} gaming={gaming} />
            ) : (
              <button onClick={onOpenGpu} className={btnGame} title="Choose which machine to free">
                <Gamepad2 className="w-3.5 h-3.5" />
                Gaming mode
              </button>
            )}
          </div>
        )}
        {shown.map((n) => (
          <Banner key={n.node_id} node={n} gaming={gaming} />
        ))}
        {error && (
          <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-center justify-between gap-3">
            <span>{error}</span>
            <button onClick={gaming.clearError} aria-label="Dismiss">
              <X className="w-4 h-4" />
            </button>
          </div>
        )}
      </div>
      <ConfirmDialog gaming={gaming} />
    </>
  );
};
