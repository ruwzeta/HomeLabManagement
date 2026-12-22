import { useCallback, useEffect, useState } from 'react';
import { api } from '../api';
import type { GamingJob, GamingNode, GamingState } from '../types';

const POLL_MS = 15000;

export const jobProgress = (job: GamingJob) =>
  job.training && job.epochs ? `epoch ${job.epoch ?? 0} of ${job.epochs}` : null;

/** Training continues after its last finished epoch; other jobs start over. */
export const canResume = (job: GamingJob) => job.training && !!job.epoch;

export interface Gaming {
  nodes: GamingNode[];
  /** Node an action is running for. */
  busy: string | null;
  error: string | null;
  /** GPU jobs that would be lost, waiting for the user's yes. */
  confirming: { node: GamingNode; jobs: GamingJob[] } | null;
  /** Asks first when GPU jobs would be stopped. */
  requestStart: (node: GamingNode) => Promise<void>;
  confirmStart: () => Promise<void>;
  cancelStart: () => void;
  end: (nodeId: string) => Promise<void>;
  dismiss: (nodeId: string) => Promise<void>;
  /** Continues a training job that Gaming mode stopped. */
  resume: (nodeId: string, jobId: string) => Promise<void>;
  clearError: () => void;
}

/** Gaming mode, shared by the bar on every page and the GPU page. */
export function useGaming(enabled: boolean): Gaming {
  const [nodes, setNodes] = useState<GamingNode[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<Gaming['confirming']>(null);

  const refresh = useCallback(() => api.getGaming().then(setNodes).catch(() => undefined), []);

  useEffect(() => {
    if (!enabled) return;
    refresh();
    const timer = setInterval(refresh, POLL_MS);
    return () => clearInterval(timer);
  }, [enabled, refresh]);

  const setState = (nodeId: string, change: Partial<GamingState>) =>
    setNodes((prev) => prev.map((n) => (n.node_id === nodeId ? { ...n, gaming: { ...n.gaming, ...change } } : n)));

  const act = async (nodeId: string, action: 'start' | 'end' | 'dismiss') => {
    setBusy(nodeId);
    setError(null);
    if (action === 'start') setState(nodeId, { phase: 'freeing', problems: [] });
    try {
      setState(nodeId, await api.gamingAction(nodeId, action));
    } catch (err: any) {
      setError(err.message || 'Gaming mode failed');
      await refresh();
    } finally {
      setBusy(null);
    }
  };

  const resume = async (nodeId: string, jobId: string) => {
    setBusy(nodeId);
    setError(null);
    try {
      const run = await api.resumeMLRun(jobId);
      if (run.status === 'failed') setError(run.error || 'The training failed to start');
    } catch (err: any) {
      setError(err.message || 'Could not resume the training');
    }
    await refresh();
    setBusy(null);
  };

  const requestStart = async (node: GamingNode) => {
    setBusy(node.node_id);
    setError(null);
    let jobs: GamingJob[];
    try {
      jobs = (await api.getGpus()).find((n) => n.node_id === node.node_id)?.jobs ?? [];
    } catch (err: any) {
      setError(err.message || 'Could not check what is running on the GPU');
      setBusy(null);
      return;
    }
    if (jobs.length) {
      setBusy(null);
      setConfirming({ node, jobs });
    } else {
      await act(node.node_id, 'start');
    }
  };

  return {
    nodes,
    busy,
    error,
    confirming,
    requestStart,
    confirmStart: async () => {
      const target = confirming;
      setConfirming(null);
      if (target) await act(target.node.node_id, 'start');
    },
    cancelStart: () => setConfirming(null),
    end: (nodeId) => act(nodeId, 'end'),
    dismiss: (nodeId) => act(nodeId, 'dismiss'),
    resume,
    clearError: () => setError(null),
  };
}
