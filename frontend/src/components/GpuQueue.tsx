import React, { useState } from 'react';
import { ListOrdered, Network } from 'lucide-react';
import { api } from '../api';
import type { QueueItem, QueueView } from '../types';

const btn =
  'px-2.5 py-1 rounded-lg text-xs bg-dark-900 border border-dark-600 text-gray-200 hover:bg-dark-700 disabled:opacity-50 whitespace-nowrap';

const hour = (value: string) => {
  const [h, m] = value.split(':').map(Number);
  return `${h % 12 || 12}${m ? `:${String(m).padStart(2, '0')}` : ''} ${h < 12 ? 'AM' : 'PM'}`;
};

const HoursForm: React.FC<{ queue: QueueView; onSave: (start: string, end: string) => Promise<void>; onCancel: () => void }> = ({
  queue,
  onSave,
  onCancel,
}) => {
  const [start, setStart] = useState(queue.settings.start);
  const [end, setEnd] = useState(queue.settings.end);
  const input = 'px-2.5 py-1.5 rounded-lg bg-dark-900 border border-dark-600 text-sm text-gray-100';
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onSave(start, end);
      }}
      className="px-5 py-4 border-b border-dark-700 space-y-3"
    >
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-xs text-gray-400 space-y-1">
          <span className="block">Start</span>
          <input type="time" required value={start} onChange={(e) => setStart(e.target.value)} className={input} />
        </label>
        <label className="text-xs text-gray-400 space-y-1">
          <span className="block">End</span>
          <input type="time" required value={end} onChange={(e) => setEnd(e.target.value)} className={input} />
        </label>
        <button type="submit" className={`${btn} py-2`}>
          Save hours
        </button>
        <button type="button" onClick={onCancel} className={`${btn} py-2`}>
          Cancel
        </button>
      </div>
      <p className="text-xs text-gray-400">
        HomeOrch's clock says {queue.clock}. If that is wrong, set <code className="text-gray-300">TZ</code> in its .env file.
      </p>
    </form>
  );
};

const describe = (job: QueueItem) => {
  const parts = [job.training ? 'Training' : 'Job'];
  if (job.training && job.epochs && job.epoch) parts.push(`epoch ${job.epoch} of ${job.epochs}`);
  if (job.vram_gb) parts.push(`about ${job.vram_gb} GB`);
  return parts.join(' · ');
};

/** The jobs that wait for an NVIDIA GPU or run on one, in the order they get it. */
export const GpuQueue: React.FC<{
  queue: QueueView;
  onChange: (queue: QueueView) => void;
  reload: () => Promise<void>;
  onError: (message: string) => void;
}> = ({ queue, onChange, reload, onError }) => {
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const { start, end } = queue.settings;
  const severalNodes = new Set(queue.jobs.map((j) => j.node_id)).size > 1;

  const act = async (id: string, work: () => Promise<void>) => {
    setBusy(id);
    try {
      await work();
    } catch (err: any) {
      onError(err.message);
    } finally {
      setBusy(null);
    }
  };

  const changeWhen = (job: QueueItem) =>
    act(job.id, async () => onChange(await api.setQueueWhen(job.id, job.when === 'now' ? 'overnight' : 'now')));

  const cancel = (job: QueueItem) =>
    act(job.id, async () => {
      if (job.status !== 'queued' && !confirm(`Stop "${job.name}"?`)) return;
      await (job.ml ? api.cancelMLRun(job.id) : api.cancelJob(job.id));
      await reload();
    });

  const whenLabel = (job: QueueItem) => {
    if (job.status === 'queued') return job.when === 'now' ? 'Run overnight' : 'Run now';
    if (!job.training) return null; // it can't be paused, so there is nothing to choose
    return job.when === 'now' ? `Pause at ${hour(end)}` : 'Let it finish';
  };

  return (
    <section className="rounded-2xl bg-dark-800 border border-dark-700">
      <header className="flex flex-wrap items-center justify-between gap-3 px-5 py-4 border-b border-dark-700">
        <h2 className="text-base font-bold text-white flex items-center gap-2">
          <ListOrdered className="w-4 h-4 text-cyan-400" />
          Queue
        </h2>
        {!editing && (
          <div className="flex items-center gap-3 text-xs text-gray-400">
            Overnight is {hour(start)} to {hour(end)}
            <button onClick={() => setEditing(true)} className={btn}>
              Change hours
            </button>
          </div>
        )}
      </header>
      {editing && (
        <HoursForm
          queue={queue}
          onCancel={() => setEditing(false)}
          onSave={(newStart, newEnd) =>
            act('hours', async () => {
              await api.setGpuQueueSettings({ ...queue.settings, start: newStart, end: newEnd });
              setEditing(false);
              await reload();
            })
          }
        />
      )}
      {!queue.jobs.length ? (
        <p className="px-5 py-6 text-sm text-gray-500">
          No GPU jobs are waiting. Training from ML Studio and GPU jobs from AI Lab line up here and run one at a time.
        </p>
      ) : (
        <ol className="divide-y divide-dark-700 px-5">
          {queue.jobs.map((job) => {
            const label = whenLabel(job);
            return (
              <li key={job.id} className="flex flex-col sm:flex-row sm:items-center gap-x-4 gap-y-2 py-3">
                <div className="flex items-center gap-3 min-w-0 flex-1">
                  <Network className={`w-4 h-4 flex-shrink-0 ${job.status === 'queued' ? 'text-gray-500' : 'text-emerald-400'}`} />
                  <div className="min-w-0">
                    <div className="text-sm text-gray-100 truncate" title={job.name}>
                      {job.name}
                    </div>
                    <div className="text-xs text-gray-500">
                      {describe(job)}
                      {severalNodes && ` · ${job.node_name}`}
                    </div>
                  </div>
                </div>
                <div className="text-xs text-gray-300 sm:text-right sm:max-w-sm">
                  {job.status === 'running' ? ['Running', job.note].filter(Boolean).join('. ') : job.note}
                </div>
                <div className="flex gap-2">
                  {label && (
                    <button onClick={() => changeWhen(job)} disabled={busy === job.id} className={btn}>
                      {label}
                    </button>
                  )}
                  <button onClick={() => cancel(job)} disabled={busy === job.id} className={btn}>
                    {job.status === 'queued' ? 'Remove' : 'Stop'}
                  </button>
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
};
