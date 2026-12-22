import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Network,
  Database,
  ListChecks,
  Loader2,
  Play,
  Square,
  Trash2,
  RefreshCw,
  FileText,
  X,
  Radio,
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Plus,
  Save,
  ScanSearch,
  ArrowUp,
  ArrowDown,
  Download,
  BarChart3,
  Zap,
} from 'lucide-react';
import type {
  Node,
  DatasetFormat,
  LayerSpec,
  LayerType,
  MLArtifact,
  MLDataset,
  MLDatasetInput,
  MLPlan,
  MLPlanCheck,
  MLPlanInput,
  MLRun,
  MLRunInput,
  MLRunKind,
  MLTask,
  QueueWhen,
  SahiParams,
  TrainParams,
} from '../types';
import { api, streamText } from '../api';

interface MLStudioProps {
  nodes: Node[];
}

type Section = 'plans' | 'datasets' | 'runs';

const inputCls =
  'w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-cyan-500';
const labelCls = 'text-[11px] text-gray-400 block mb-1';
const cardCls = 'p-5 rounded-2xl bg-dark-800 border border-dark-700 space-y-4';
const btnCls = 'flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold disabled:opacity-50';

const statusCls: Record<string, string> = {
  running: 'bg-cyan-950 text-cyan-400 border-cyan-800',
  queued: 'bg-dark-700 text-gray-300 border-dark-600',
  pending: 'bg-dark-700 text-gray-300 border-dark-600',
  succeeded: 'bg-emerald-950 text-emerald-400 border-emerald-800',
  failed: 'bg-rose-950 text-rose-400 border-rose-800',
  cancelled: 'bg-amber-950 text-amber-400 border-amber-800',
  unknown: 'bg-dark-700 text-gray-400 border-dark-600',
};

const ULTRALYTICS_TASKS: MLTask[] = ['detect', 'segment', 'classify', 'pose', 'obb'];
const PYTORCH_TASKS: MLTask[] = ['classify', 'regress'];
const TASK_LABEL: Record<MLTask, string> = {
  detect: 'Object detection',
  segment: 'Instance segmentation',
  classify: 'Classification',
  pose: 'Pose / keypoints',
  obb: 'Oriented boxes (OBB)',
  regress: 'Regression',
};
const TASK_SUFFIX: Record<string, string> = { detect: '', segment: '-seg', classify: '-cls', pose: '-pose', obb: '-obb' };
const SIZES = [
  ['n', 'nano'],
  ['s', 'small'],
  ['m', 'medium'],
  ['l', 'large'],
  ['x', 'extra large'],
];
const FAMILIES = ['yolo26', 'yolo11', 'yolov8'];

const KIND_LABEL: Record<MLRunKind, string> = {
  train: 'Train',
  val: 'Validate',
  test: 'Test',
  predict: 'Predict',
  export: 'Export',
};

const LAYER_TYPES: LayerType[] = [
  'conv2d', 'maxpool2d', 'avgpool2d', 'adaptiveavgpool2d', 'batchnorm2d', 'flatten', 'linear', 'batchnorm1d',
  'relu', 'leakyrelu', 'gelu', 'silu', 'sigmoid', 'tanh', 'dropout', 'softmax',
];

const layer = (type: LayerType, extra: Partial<LayerSpec> = {}): LayerSpec => ({
  type,
  kernel_size: type.endsWith('pool2d') ? 2 : 3,
  stride: type.endsWith('pool2d') ? 2 : 1,
  padding: type === 'conv2d' ? 1 : 0,
  output_size: 1,
  p: 0.5,
  out_channels: type === 'conv2d' ? 32 : null,
  out_features: type === 'linear' ? 64 : null,
  ...extra,
});

const NETWORK_PRESETS: { name: string; input: number[]; layers: LayerSpec[] }[] = [
  {
    name: 'Small CNN (images)',
    input: [3, 64, 64],
    layers: [
      layer('conv2d', { out_channels: 32 }), layer('batchnorm2d'), layer('relu'), layer('maxpool2d'),
      layer('conv2d', { out_channels: 64 }), layer('batchnorm2d'), layer('relu'), layer('maxpool2d'),
      layer('conv2d', { out_channels: 128 }), layer('relu'), layer('adaptiveavgpool2d', { output_size: 1 }),
      layer('flatten'), layer('dropout', { p: 0.3 }), layer('linear', { out_features: 2 }),
    ],
  },
  {
    name: 'MLP (CSV / tabular)',
    input: [8],
    layers: [
      layer('linear', { out_features: 64 }), layer('relu'), layer('dropout', { p: 0.1 }),
      layer('linear', { out_features: 32 }), layer('relu'), layer('linear', { out_features: 1 }),
    ],
  },
];

const DEFAULT_PARAMS: TrainParams = {
  epochs: 100,
  imgsz: 640,
  batch: 16,
  lr0: 0.01,
  optimizer: 'auto',
  patience: 50,
  workers: 4,
  seed: 0,
  cos_lr: false,
  amp: true,
  val_fraction: 0.2,
  test_fraction: 0,
  extra: {},
};

const emptyPlan = (): MLPlanInput => ({
  name: '',
  description: '',
  framework: 'ultralytics',
  task: 'detect',
  base_model: 'yolo26n.pt',
  layers: [],
  input_shape: [],
  dataset_id: null,
  params: { ...DEFAULT_PARAMS },
});

const DEFAULT_SAHI: SahiParams = {
  enabled: false,
  slice_height: 640,
  slice_width: 640,
  overlap_height_ratio: 0.2,
  overlap_width_ratio: 0.2,
  perform_standard_pred: true,
  postprocess_type: 'GREEDYNMM',
  postprocess_match_metric: 'IOS',
  postprocess_match_threshold: 0.5,
};

const fmtNum = (n?: number | null) => {
  if (n == null) return '-';
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)}B`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}K`;
  return String(n);
};

const fmtBytes = (n: number) => {
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(1)} GB`;
  if (n >= 1024 ** 2) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  if (n >= 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${n} B`;
};

const fmtMetric = (v: number) => (Math.abs(v) >= 1000 || Number.isInteger(v) ? String(Math.round(v * 100) / 100) : v.toFixed(4));

// The metric shown first in tables and charts for each task.
const HEADLINE: Record<MLTask, string[]> = {
  detect: ['metrics/mAP50-95(B)', 'metrics/mAP50(B)'],
  obb: ['metrics/mAP50-95(B)', 'metrics/mAP50(B)'],
  segment: ['metrics/mAP50-95(M)', 'metrics/mAP50-95(B)'],
  pose: ['metrics/mAP50-95(P)', 'metrics/mAP50-95(B)'],
  classify: ['metrics/accuracy_top1', 'val/accuracy', 'accuracy'],
  regress: ['val/rmse', 'rmse', 'val/loss'],
};

const headline = (run: MLRun): [string, number] | null => {
  for (const key of HEADLINE[run.task] || []) {
    if (run.metrics[key] != null) return [key.replace('metrics/', '').replace('val/', 'val '), run.metrics[key]];
  }
  if (run.metrics.detections != null) return ['detections', run.metrics.detections];
  if (run.metrics.rows != null) return ['rows', run.metrics.rows];
  return null;
};

const ErrorBox: React.FC<{ error: string | null; onClose?: () => void }> = ({ error, onClose }) =>
  error ? (
    <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-start space-x-2">
      <AlertCircle className="w-4 h-4 flex-shrink-0" />
      <span className="whitespace-pre-wrap flex-1">{error}</span>
      {onClose && (
        <button onClick={onClose} className="text-rose-400 hover:text-white">
          <X className="w-3.5 h-3.5" />
        </button>
      )}
    </div>
  ) : null;

// ---------------------------------------------------------------------------
// Datasets
// ---------------------------------------------------------------------------

const emptyDataset = (nodeId: string): MLDatasetInput => ({
  name: '',
  node_id: nodeId,
  path: '',
  format: 'yolo',
  data_yaml: 'data.yaml',
  target_column: '',
  description: '',
});

const FORMAT_HELP: Record<DatasetFormat, string> = {
  yolo: 'Ultralytics YOLO layout: a data.yaml with names and train / val (/ test) paths, images/ and labels/ folders. Used for detect, segment, pose and OBB.',
  imagefolder: 'One folder per class: train/<class>/*.jpg, val/<class>/*.jpg, test/<class>/*.jpg (or just <class>/*.jpg and a random split). Used for classification.',
  csv: 'A .csv file with a header row. Numeric columns are the inputs; pick the target column. Used by custom networks.',
};

const DatasetsPanel: React.FC<{ nodes: Node[]; datasets: MLDataset[]; reload: () => Promise<void> }> = ({
  nodes,
  datasets,
  reload,
}) => {
  const [form, setForm] = useState<MLDatasetInput>(emptyDataset(nodes[0]?.id || ''));
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const nodeName = (id: string) => nodes.find((n) => n.id === id)?.name || id;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy('save');
    try {
      const payload = { ...form, target_column: form.format === 'csv' ? form.target_column || null : null };
      const saved = editing ? await api.updateMLDataset(editing, payload) : await api.createMLDataset(payload);
      setBusy(saved.id);
      await api.inspectMLDataset(saved.id).catch((err) => setError(`Saved, but the inspection failed: ${err.message}`));
      setForm(emptyDataset(form.node_id));
      setEditing(null);
      await reload();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  };

  const inspect = async (id: string) => {
    setBusy(id);
    setError(null);
    try {
      await api.inspectMLDataset(id);
      await reload();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-6">
      <div className={cardCls}>
        <div className="flex items-center space-x-2">
          <Database className="w-5 h-5 text-cyan-400" />
          <h2 className="text-base font-bold text-white">{editing ? 'Edit dataset' : 'Add a dataset'}</h2>
        </div>
        <p className="text-xs text-gray-400">
          Datasets stay where they are on the node; HomeOrch mounts them read-only into the training container. Runs happen
          on the node that holds the data.
        </p>
        <ErrorBox error={error} onClose={() => setError(null)} />
        <form onSubmit={submit} className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div>
            <label className={labelCls}>Name</label>
            <input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} className={inputCls} />
          </div>
          <div>
            <label className={labelCls}>Node</label>
            <select value={form.node_id} onChange={(e) => setForm({ ...form, node_id: e.target.value })} className={inputCls}>
              {nodes.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.name} {n.gpu_vendor === 'nvidia' ? `(${n.gpu_info})` : ''}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className={labelCls}>Format</label>
            <select
              value={form.format}
              onChange={(e) => setForm({ ...form, format: e.target.value as DatasetFormat })}
              className={inputCls}
            >
              <option value="yolo">YOLO (data.yaml)</option>
              <option value="imagefolder">Image folders (classification)</option>
              <option value="csv">CSV table</option>
            </select>
          </div>
          <div>
            <label className={labelCls}>{form.format === 'csv' ? 'CSV file on the node' : 'Folder on the node'}</label>
            <input
              required
              value={form.path}
              onChange={(e) => setForm({ ...form, path: e.target.value })}
              placeholder={form.format === 'csv' ? '/mnt/data/houses.csv' : '/mnt/data/birds'}
              className={inputCls}
            />
          </div>
          {form.format === 'yolo' && (
            <div>
              <label className={labelCls}>data.yaml (relative to the folder)</label>
              <input value={form.data_yaml} onChange={(e) => setForm({ ...form, data_yaml: e.target.value })} className={inputCls} />
            </div>
          )}
          {form.format === 'csv' && (
            <div>
              <label className={labelCls}>Target column (what to predict)</label>
              <input
                value={form.target_column || ''}
                onChange={(e) => setForm({ ...form, target_column: e.target.value })}
                className={inputCls}
              />
            </div>
          )}
          <div className={form.format === 'imagefolder' ? '' : 'md:col-span-1'}>
            <label className={labelCls}>Notes</label>
            <input value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} className={inputCls} />
          </div>
          <div className="md:col-span-2 flex items-center justify-between gap-3">
            <p className="text-[11px] text-gray-500">{FORMAT_HELP[form.format]}</p>
            <div className="flex items-center gap-2 flex-shrink-0">
              {editing && (
                <button
                  type="button"
                  onClick={() => {
                    setEditing(null);
                    setForm(emptyDataset(form.node_id));
                  }}
                  className={`${btnCls} bg-dark-700 text-gray-200`}
                >
                  Cancel
                </button>
              )}
              <button type="submit" disabled={!!busy || !form.node_id} className={`${btnCls} bg-cyan-600 hover:bg-cyan-500 text-white`}>
                <Save className="w-3.5 h-3.5" />
                <span>{busy === 'save' ? 'Saving...' : busy ? 'Inspecting...' : editing ? 'Save and inspect' : 'Add and inspect'}</span>
              </button>
            </div>
          </div>
        </form>
      </div>

      <div className="rounded-xl border border-dark-700 overflow-x-auto">
        <table className="w-full text-left text-xs text-gray-300 min-w-[640px]">
          <thead className="uppercase bg-dark-900/80 text-gray-400 font-mono">
            <tr>
              <th className="px-4 py-2.5">Dataset</th>
              <th className="px-4 py-2.5">Node</th>
              <th className="px-4 py-2.5">Contents</th>
              <th className="px-4 py-2.5 text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-dark-700 bg-dark-800">
            {datasets.length === 0 && (
              <tr>
                <td colSpan={4} className="px-4 py-6 text-center text-gray-500">
                  No datasets yet.
                </td>
              </tr>
            )}
            {datasets.map((d) => (
              <tr key={d.id}>
                <td className="px-4 py-2.5">
                  <div className="text-white font-semibold">
                    {d.name} <span className="text-[10px] text-gray-500 font-mono uppercase">{d.format}</span>
                  </div>
                  <div className="text-[10px] text-gray-500 font-mono truncate max-w-xs" title={d.path}>
                    {d.path}
                  </div>
                </td>
                <td className="px-4 py-2.5">{nodeName(d.node_id)}</td>
                <td className="px-4 py-2.5">
                  {!d.inspection && <span className="text-gray-500">Not inspected</span>}
                  {d.inspection && (
                    <div className={`flex items-start gap-1.5 ${d.inspection.ok ? 'text-emerald-400' : 'text-rose-400'}`}>
                      {d.inspection.ok ? <CheckCircle2 className="w-3.5 h-3.5 mt-0.5 flex-shrink-0" /> : <AlertCircle className="w-3.5 h-3.5 mt-0.5 flex-shrink-0" />}
                      <div>
                        <div>{d.inspection.message}</div>
                        {d.inspection.classes.length > 0 && (
                          <div className="text-[10px] text-gray-500 truncate max-w-sm" title={d.inspection.classes.join(', ')}>
                            {d.inspection.classes.slice(0, 12).join(', ')}
                            {d.inspection.classes.length > 12 ? ` +${d.inspection.classes.length - 12} more` : ''}
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </td>
                <td className="px-4 py-2.5">
                  <div className="flex items-center justify-end space-x-1">
                    <button
                      onClick={() => inspect(d.id)}
                      disabled={busy === d.id}
                      className="p-1.5 text-gray-400 hover:text-white rounded hover:bg-dark-700"
                      title="Inspect on the node"
                    >
                      <RefreshCw className={`w-3.5 h-3.5 ${busy === d.id ? 'animate-spin' : ''}`} />
                    </button>
                    <button
                      onClick={() => {
                        setEditing(d.id);
                        setForm({ ...d, target_column: d.target_column || '' });
                      }}
                      className="p-1.5 text-gray-400 hover:text-white rounded hover:bg-dark-700"
                      title="Edit"
                    >
                      <FileText className="w-3.5 h-3.5" />
                    </button>
                    <button
                      onClick={async () => {
                        if (!confirm(`Remove ${d.name} from HomeOrch? The files on the node are not touched.`)) return;
                        await api.deleteMLDataset(d.id).catch((err) => setError(err.message));
                        reload();
                      }}
                      className="p-1.5 text-rose-400 hover:bg-rose-950/40 rounded"
                      title="Remove"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Plans: editor + live check
// ---------------------------------------------------------------------------

const LayerEditor: React.FC<{ layers: LayerSpec[]; onChange: (layers: LayerSpec[]) => void }> = ({ layers, onChange }) => {
  const update = (i: number, patch: Partial<LayerSpec>) => onChange(layers.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const move = (i: number, d: number) => {
    const next = [...layers];
    [next[i], next[i + d]] = [next[i + d], next[i]];
    onChange(next);
  };
  const num = (v: string) => (v === '' ? null : Number(v));
  const small = 'w-16 bg-dark-900 border border-dark-600 rounded px-2 py-1 text-[11px] text-white font-mono';

  return (
    <div className="space-y-1.5">
      {layers.map((l, i) => (
        <div key={i} className="flex flex-wrap items-center gap-2 p-2 rounded-lg bg-dark-900/60 border border-dark-700">
          <span className="text-[10px] text-gray-500 font-mono w-5">{i + 1}</span>
          <select
            value={l.type}
            onChange={(e) => update(i, layer(e.target.value as LayerType))}
            className="bg-dark-900 border border-dark-600 rounded px-2 py-1 text-[11px] text-white font-mono"
          >
            {LAYER_TYPES.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
          {l.type === 'linear' && (
            <label className="text-[10px] text-gray-400 flex items-center gap-1">
              out
              <input type="number" min={1} value={l.out_features ?? ''} onChange={(e) => update(i, { out_features: num(e.target.value) })} className={small} />
            </label>
          )}
          {l.type === 'conv2d' && (
            <label className="text-[10px] text-gray-400 flex items-center gap-1">
              channels
              <input type="number" min={1} value={l.out_channels ?? ''} onChange={(e) => update(i, { out_channels: num(e.target.value) })} className={small} />
            </label>
          )}
          {['conv2d', 'maxpool2d', 'avgpool2d'].includes(l.type) && (
            <>
              <label className="text-[10px] text-gray-400 flex items-center gap-1">
                kernel
                <input type="number" min={1} value={l.kernel_size} onChange={(e) => update(i, { kernel_size: Number(e.target.value) })} className={small} />
              </label>
              <label className="text-[10px] text-gray-400 flex items-center gap-1">
                stride
                <input type="number" min={1} value={l.stride} onChange={(e) => update(i, { stride: Number(e.target.value) })} className={small} />
              </label>
              <label className="text-[10px] text-gray-400 flex items-center gap-1">
                pad
                <input type="number" min={0} value={l.padding} onChange={(e) => update(i, { padding: Number(e.target.value) })} className={small} />
              </label>
            </>
          )}
          {l.type === 'adaptiveavgpool2d' && (
            <label className="text-[10px] text-gray-400 flex items-center gap-1">
              size
              <input type="number" min={1} value={l.output_size} onChange={(e) => update(i, { output_size: Number(e.target.value) })} className={small} />
            </label>
          )}
          {l.type === 'dropout' && (
            <label className="text-[10px] text-gray-400 flex items-center gap-1">
              p
              <input type="number" min={0} max={0.95} step={0.05} value={l.p} onChange={(e) => update(i, { p: Number(e.target.value) })} className={small} />
            </label>
          )}
          <div className="ml-auto flex items-center">
            <button type="button" disabled={i === 0} onClick={() => move(i, -1)} className="p-1 text-gray-500 hover:text-white disabled:opacity-30">
              <ArrowUp className="w-3 h-3" />
            </button>
            <button type="button" disabled={i === layers.length - 1} onClick={() => move(i, 1)} className="p-1 text-gray-500 hover:text-white disabled:opacity-30">
              <ArrowDown className="w-3 h-3" />
            </button>
            <button type="button" onClick={() => onChange(layers.filter((_, j) => j !== i))} className="p-1 text-rose-400 hover:text-rose-300">
              <X className="w-3 h-3" />
            </button>
          </div>
        </div>
      ))}
      <div className="flex flex-wrap gap-1.5">
        {(['conv2d', 'maxpool2d', 'relu', 'flatten', 'linear', 'dropout', 'batchnorm2d'] as LayerType[]).map((t) => (
          <button
            key={t}
            type="button"
            onClick={() => onChange([...layers, layer(t)])}
            className="px-2 py-1 rounded bg-dark-700 hover:bg-dark-600 text-[10px] text-gray-200 font-mono"
          >
            + {t}
          </button>
        ))}
      </div>
    </div>
  );
};

const PlanCheckView: React.FC<{ check: MLPlanCheck | null; checking: boolean }> = ({ check, checking }) => {
  if (!check) return <div className="text-xs text-gray-500">{checking ? 'Checking...' : 'Fill in the plan to check it.'}</div>;
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
        {[
          ['Parameters', fmtNum(check.params)],
          ['GFLOPs', check.gflops != null ? String(check.gflops) : '-'],
          ['Train memory', check.est_train_vram_gb != null ? `~${check.est_train_vram_gb} GB` : '-'],
          ['Inference memory', check.est_infer_vram_gb != null ? `~${check.est_infer_vram_gb} GB` : '-'],
        ].map(([k, v]) => (
          <div key={k} className="p-2.5 rounded-lg bg-dark-900/60 border border-dark-700">
            <div className="text-[10px] text-gray-500 uppercase">{k}</div>
            <div className="text-sm text-white font-mono">{v}</div>
          </div>
        ))}
      </div>
      {check.errors.map((e) => (
        <div key={e} className="flex items-start gap-1.5 text-xs text-rose-400">
          <AlertCircle className="w-3.5 h-3.5 mt-0.5 flex-shrink-0" />
          <span>{e}</span>
        </div>
      ))}
      {check.warnings.map((w) => (
        <div key={w} className="flex items-start gap-1.5 text-xs text-amber-400">
          <AlertTriangle className="w-3.5 h-3.5 mt-0.5 flex-shrink-0" />
          <span>{w}</span>
        </div>
      ))}
      {check.ok && check.errors.length === 0 && (
        <div className="flex items-center gap-1.5 text-xs text-emerald-400">
          <CheckCircle2 className="w-3.5 h-3.5" />
          <span>The plan is ready to run.</span>
        </div>
      )}
      {check.layers.length > 0 && (
        <div className="rounded-lg border border-dark-700 overflow-hidden">
          <table className="w-full text-[11px] font-mono text-gray-300">
            <thead className="bg-dark-900/80 text-gray-500">
              <tr>
                <th className="px-2 py-1 text-left">#</th>
                <th className="px-2 py-1 text-left">Layer</th>
                <th className="px-2 py-1 text-left">Output</th>
                <th className="px-2 py-1 text-right">Params</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-dark-700">
              {check.layers.map((l) => (
                <tr key={l.index}>
                  <td className="px-2 py-1 text-gray-500">{l.index}</td>
                  <td className="px-2 py-1">{l.type}</td>
                  <td className="px-2 py-1">[{l.output_shape.join(', ')}]</td>
                  <td className="px-2 py-1 text-right">{l.params ? l.params.toLocaleString() : ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div>
        <div className="text-[11px] text-gray-400 mb-1">Where it can run</div>
        <div className="space-y-1">
          {check.node_fits.map((f) => (
            <div
              key={f.node_id}
              className={`flex items-start gap-2 text-xs p-2 rounded-lg border ${
                f.node_id === check.recommended_node_id ? 'border-emerald-700 bg-emerald-950/30' : 'border-dark-700'
              } ${f.fits ? '' : 'opacity-60'}`}
            >
              {f.device === 'cuda' ? <Zap className="w-3.5 h-3.5 text-amber-400 mt-0.5" /> : <span className="w-3.5" />}
              <div className="flex-1">
                <span className="text-white font-semibold">{f.node_name}</span>
                {f.node_id === check.recommended_node_id && <span className="ml-2 text-[10px] text-emerald-400 uppercase">recommended</span>}
                <div className="text-[11px] text-gray-400">{f.reason}</div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};

const extraToText = (extra: Record<string, string | number | boolean>) =>
  Object.entries(extra)
    .map(([k, v]) => `${k}=${v}`)
    .join('\n');

const textToExtra = (text: string): Record<string, string | number | boolean> =>
  Object.fromEntries(
    text
      .split('\n')
      .map((l) => l.trim())
      .filter((l) => l.includes('='))
      .map((l) => {
        const key = l.slice(0, l.indexOf('=')).trim();
        const raw = l.slice(l.indexOf('=') + 1).trim();
        const value = raw === 'true' ? true : raw === 'false' ? false : raw !== '' && !isNaN(Number(raw)) ? Number(raw) : raw;
        return [key, value];
      })
  );

const PlanEditor: React.FC<{
  plan: MLPlan | null;
  datasets: MLDataset[];
  onSaved: (plan: MLPlan) => void;
  onDeleted: () => void;
}> = ({ plan, datasets, onSaved, onDeleted }) => {
  const [form, setForm] = useState<MLPlanInput>(plan ? { ...plan } : emptyPlan());
  const [extraText, setExtraText] = useState(extraToText(plan?.params.extra || {}));
  const [check, setCheck] = useState<MLPlanCheck | null>(null);
  const [checking, setChecking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const payload = useMemo<MLPlanInput>(
    () => ({ ...form, name: form.name || 'draft', params: { ...form.params, extra: textToExtra(extraText) } }),
    [form, extraText]
  );

  // Re-check the plan shortly after each edit.
  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      setChecking(true);
      try {
        setCheck(await api.checkMLPlan(payload, controller.signal));
      } catch (err: any) {
        if (err.name !== 'AbortError') setCheck({ ok: false, errors: [err.message], warnings: [], layers: [], node_fits: [] });
      } finally {
        setChecking(false);
      }
    }, 400);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [payload]);

  const sizeMatch = /^(yolov?\d+)([nsmlx])/.exec(form.base_model);
  const family = sizeMatch?.[1] || 'yolo26';
  const size = sizeMatch?.[2] || 'n';
  const fromScratch = form.base_model.endsWith('.yaml');
  const modelName = (f: string, s: string, task: MLTask, scratch: boolean) => `${f}${s}${TASK_SUFFIX[task] ?? ''}.${scratch ? 'yaml' : 'pt'}`;
  const isPreset = /^yolov?\d+[nsmlx](-(seg|cls|pose|obb))?\.(pt|yaml)$/.test(form.base_model);
  const setParam = (patch: Partial<TrainParams>) => setForm({ ...form, params: { ...form.params, ...patch } });
  const compatible = datasets.filter((d) =>
    form.framework === 'ultralytics'
      ? form.task === 'classify'
        ? d.format === 'imagefolder'
        : d.format === 'yolo'
      : form.task === 'regress'
        ? d.format === 'csv'
        : d.format === 'imagefolder' || d.format === 'csv'
  );

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const data = { ...payload, name: form.name.trim() };
      const saved = plan ? await api.updateMLPlan(plan.id, data) : await api.createMLPlan(data);
      onSaved(saved);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="grid grid-cols-1 xl:grid-cols-5 gap-6">
      <div className={`${cardCls} xl:col-span-3`}>
        <div className="flex items-center justify-between">
          <div className="flex items-center space-x-2">
            <ListChecks className="w-5 h-5 text-violet-400" />
            <h2 className="text-base font-bold text-white">{plan ? `Plan: ${plan.name}` : 'New plan'}</h2>
          </div>
          {plan && (
            <button
              onClick={async () => {
                if (!confirm(`Delete plan ${plan.name}? Its runs and their files are kept.`)) return;
                await api.deleteMLPlan(plan.id);
                onDeleted();
              }}
              className="p-1.5 text-rose-400 hover:bg-rose-950/40 rounded"
              title="Delete plan"
            >
              <Trash2 className="w-4 h-4" />
            </button>
          )}
        </div>
        <ErrorBox error={error} onClose={() => setError(null)} />
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div>
            <label className={labelCls}>Name</label>
            <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Birds detector" className={inputCls} />
          </div>
          <div>
            <label className={labelCls}>Model type</label>
            <select
              value={form.framework}
              onChange={(e) => {
                const framework = e.target.value as MLPlanInput['framework'];
                if (framework === 'pytorch') {
                  const preset = NETWORK_PRESETS[0];
                  setForm({ ...form, framework, task: 'classify', layers: form.layers.length ? form.layers : preset.layers, input_shape: form.input_shape.length ? form.input_shape : preset.input, params: { ...form.params, epochs: 30, lr0: 0.001, batch: 32 } });
                } else {
                  setForm({ ...form, framework, task: 'detect', base_model: 'yolo26n.pt', params: { ...form.params, epochs: 100, lr0: 0.01, batch: 16 } });
                }
              }}
              className={inputCls}
            >
              <option value="ultralytics">Ultralytics YOLO (YOLO26, YOLO11, ...)</option>
              <option value="pytorch">Custom PyTorch network</option>
            </select>
          </div>
          <div>
            <label className={labelCls}>Task</label>
            <select
              value={form.task}
              onChange={(e) => {
                const task = e.target.value as MLTask;
                setForm({
                  ...form,
                  task,
                  base_model: form.framework === 'ultralytics' && isPreset ? modelName(family, size, task, fromScratch) : form.base_model,
                  params: form.framework === 'ultralytics' ? { ...form.params, imgsz: task === 'classify' ? 224 : form.params.imgsz === 224 ? 640 : form.params.imgsz } : form.params,
                });
              }}
              className={inputCls}
            >
              {(form.framework === 'ultralytics' ? ULTRALYTICS_TASKS : PYTORCH_TASKS).map((t) => (
                <option key={t} value={t}>
                  {TASK_LABEL[t]}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className={labelCls}>Dataset</label>
            <select
              value={form.dataset_id || ''}
              onChange={(e) => setForm({ ...form, dataset_id: e.target.value || null })}
              className={inputCls}
            >
              <option value="">(choose later)</option>
              {compatible.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name} ({d.format})
                </option>
              ))}
            </select>
          </div>
          <div className="md:col-span-2">
            <label className={labelCls}>Description</label>
            <input value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} className={inputCls} />
          </div>
        </div>

        {form.framework === 'ultralytics' ? (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div>
              <label className={labelCls}>Family</label>
              <select
                value={isPreset ? family : ''}
                onChange={(e) => setForm({ ...form, base_model: modelName(e.target.value, size, form.task, fromScratch) })}
                className={inputCls}
              >
                {!isPreset && <option value="">custom</option>}
                {FAMILIES.map((f) => (
                  <option key={f} value={f}>
                    {f.toUpperCase()}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className={labelCls}>Size</label>
              <select
                value={size}
                disabled={!isPreset}
                onChange={(e) => setForm({ ...form, base_model: modelName(family, e.target.value, form.task, fromScratch) })}
                className={inputCls}
              >
                {SIZES.map(([s, label]) => (
                  <option key={s} value={s}>
                    {s} ({label})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className={labelCls}>Weights file</label>
              <input value={form.base_model} onChange={(e) => setForm({ ...form, base_model: e.target.value.trim() })} className={inputCls} />
            </div>
            <label className="md:col-span-3 flex items-center space-x-2 text-xs text-gray-300 cursor-pointer">
              <input
                type="checkbox"
                checked={fromScratch}
                disabled={!isPreset}
                onChange={(e) => setForm({ ...form, base_model: modelName(family, size, form.task, e.target.checked) })}
                className="w-4 h-4 rounded bg-dark-900 border-dark-600"
              />
              <span>Train from scratch (.yaml, random weights) instead of fine-tuning the pretrained COCO weights</span>
            </label>
          </div>
        ) : (
          <div className="space-y-3">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div>
                <label className={labelCls}>Input shape (channels, height, width — or number of CSV features)</label>
                <input
                  value={form.input_shape.join(', ')}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      input_shape: e.target.value
                        .split(',')
                        .map((x) => parseInt(x.trim(), 10))
                        .filter((x) => !isNaN(x)),
                    })
                  }
                  placeholder="3, 64, 64"
                  className={inputCls}
                />
              </div>
              <div>
                <label className={labelCls}>Start from a preset</label>
                <select
                  value=""
                  onChange={(e) => {
                    const preset = NETWORK_PRESETS[Number(e.target.value)];
                    if (preset) setForm({ ...form, layers: preset.layers, input_shape: preset.input, task: preset.input.length === 1 ? 'regress' : 'classify' });
                  }}
                  className={inputCls}
                >
                  <option value="">Choose...</option>
                  {NETWORK_PRESETS.map((p, i) => (
                    <option key={p.name} value={i}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div>
              <label className={labelCls}>Layers (run in order; the last layer has one output per class, or 1 for regression)</label>
              <LayerEditor layers={form.layers} onChange={(layers) => setForm({ ...form, layers })} />
            </div>
          </div>
        )}

        <div>
          <div className="text-[11px] text-gray-400 mb-2 font-semibold uppercase tracking-wider">Training</div>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <div>
              <label className={labelCls}>Epochs</label>
              <input type="number" min={1} value={form.params.epochs} onChange={(e) => setParam({ epochs: Number(e.target.value) })} className={inputCls} />
            </div>
            <div>
              <label className={labelCls}>Batch {form.framework === 'ultralytics' ? '(-1 = auto)' : ''}</label>
              <input type="number" min={-1} value={form.params.batch} onChange={(e) => setParam({ batch: Number(e.target.value) })} className={inputCls} />
            </div>
            {form.framework === 'ultralytics' && (
              <div>
                <label className={labelCls}>Image size</label>
                <input type="number" min={32} step={32} value={form.params.imgsz} onChange={(e) => setParam({ imgsz: Number(e.target.value) })} className={inputCls} />
              </div>
            )}
            <div>
              <label className={labelCls}>Learning rate</label>
              <input type="number" min={0} step={0.0001} value={form.params.lr0} onChange={(e) => setParam({ lr0: Number(e.target.value) })} className={inputCls} />
            </div>
            <div>
              <label className={labelCls}>Optimizer</label>
              <select value={form.params.optimizer} onChange={(e) => setParam({ optimizer: e.target.value as TrainParams['optimizer'] })} className={inputCls}>
                {['auto', 'SGD', 'Adam', 'AdamW'].map((o) => (
                  <option key={o} value={o}>
                    {o}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className={labelCls}>Early-stop patience</label>
              <input type="number" min={0} value={form.params.patience} onChange={(e) => setParam({ patience: Number(e.target.value) })} className={inputCls} />
            </div>
            <div>
              <label className={labelCls}>Data workers</label>
              <input type="number" min={0} value={form.params.workers} onChange={(e) => setParam({ workers: Number(e.target.value) })} className={inputCls} />
            </div>
            <div>
              <label className={labelCls}>Seed</label>
              <input type="number" value={form.params.seed} onChange={(e) => setParam({ seed: Number(e.target.value) })} className={inputCls} />
            </div>
            {form.framework === 'pytorch' && (
              <>
                <div>
                  <label className={labelCls}>Val share (no val split)</label>
                  <input type="number" min={0} max={0.9} step={0.05} value={form.params.val_fraction} onChange={(e) => setParam({ val_fraction: Number(e.target.value) })} className={inputCls} />
                </div>
                <div>
                  <label className={labelCls}>Test share (no test split)</label>
                  <input type="number" min={0} max={0.9} step={0.05} value={form.params.test_fraction} onChange={(e) => setParam({ test_fraction: Number(e.target.value) })} className={inputCls} />
                </div>
              </>
            )}
          </div>
          <div className="flex flex-wrap gap-4 mt-3">
            <label className="flex items-center space-x-2 text-xs text-gray-300 cursor-pointer">
              <input type="checkbox" checked={form.params.cos_lr} onChange={(e) => setParam({ cos_lr: e.target.checked })} className="w-4 h-4 rounded bg-dark-900 border-dark-600" />
              <span>Cosine learning-rate schedule</span>
            </label>
            {form.framework === 'ultralytics' && (
              <label className="flex items-center space-x-2 text-xs text-gray-300 cursor-pointer">
                <input type="checkbox" checked={form.params.amp} onChange={(e) => setParam({ amp: e.target.checked })} className="w-4 h-4 rounded bg-dark-900 border-dark-600" />
                <span>Mixed precision (AMP)</span>
              </label>
            )}
          </div>
          {form.framework === 'ultralytics' && (
            <div className="mt-3">
              <label className={labelCls}>Other Ultralytics train arguments (key=value per line, e.g. mosaic=0.5, fliplr=0, cache=true)</label>
              <textarea rows={2} value={extraText} onChange={(e) => setExtraText(e.target.value)} className={inputCls} />
            </div>
          )}
        </div>

        <div className="flex justify-end">
          <button onClick={save} disabled={saving || !form.name.trim()} className={`${btnCls} px-5 py-2 bg-violet-600 hover:bg-violet-500 text-white`}>
            <Save className="w-3.5 h-3.5" />
            <span>{saving ? 'Saving...' : plan ? 'Save plan' : 'Create plan'}</span>
          </button>
        </div>
      </div>

      <div className={`${cardCls} xl:col-span-2 self-start`}>
        <div className="flex items-center space-x-2">
          <ScanSearch className="w-5 h-5 text-emerald-400" />
          <h2 className="text-base font-bold text-white">Plan check</h2>
          {checking && <RefreshCw className="w-3.5 h-3.5 text-gray-500 animate-spin" />}
        </div>
        <PlanCheckView check={check} checking={checking} />
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Launching runs
// ---------------------------------------------------------------------------

const RunLauncher: React.FC<{
  plan: MLPlan;
  nodes: Node[];
  datasets: MLDataset[];
  runs: MLRun[];
  onLaunched: (run: MLRun) => void;
}> = ({ plan, nodes, datasets, runs, onLaunched }) => {
  const dataset = datasets.find((d) => d.id === plan.dataset_id);
  const trained = runs.filter((r) => r.plan_id === plan.id && r.kind === 'train' && r.status === 'succeeded');
  const [kind, setKind] = useState<MLRunKind>('train');
  const [nodeId, setNodeId] = useState<string>(dataset?.node_id || '');
  const [weights, setWeights] = useState<string>('');
  const [customWeights, setCustomWeights] = useState('');
  const [device, setDevice] = useState('auto');
  const [whenChoice, setWhenChoice] = useState<QueueWhen | null>(null);
  const [source, setSource] = useState('');
  const [conf, setConf] = useState(0.25);
  const [iou, setIou] = useState(0.7);
  const [imgsz, setImgsz] = useState<string>('');
  const [epochs, setEpochs] = useState<string>('');
  const [batch, setBatch] = useState<string>('');
  const [exportFormat, setExportFormat] = useState<MLRunInput['export_format']>('onnx');
  const [sahi, setSahi] = useState<SahiParams>({ ...DEFAULT_SAHI });
  const [launching, setLaunching] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const node = nodes.find((n) => n.id === (nodeId || dataset?.node_id));
  const custom = plan.framework === 'pytorch';
  const sahiAllowed = plan.framework === 'ultralytics' && (kind === 'predict' || ((kind === 'val' || kind === 'test') && plan.task === 'detect'));
  const needsWeights = custom && kind !== 'train';
  const usesQueue = device !== 'cpu' && (!node || node.gpu_vendor === 'nvidia');
  const when = whenChoice ?? (kind === 'train' ? 'overnight' : 'now');

  const launch = async () => {
    setLaunching(true);
    setError(null);
    const params: Record<string, number> = {};
    if (kind === 'train' && epochs) params.epochs = Number(epochs);
    if (batch) params.batch = Number(batch);
    try {
      const run = await api.createMLRun({
        plan_id: plan.id,
        kind,
        node_id: nodeId || null,
        dataset_id: null,
        weights: weights === 'custom' ? customWeights.trim() || null : weights || null,
        source: kind === 'predict' ? source.trim() || null : null,
        device,
        imgsz: imgsz ? Number(imgsz) : null,
        conf,
        iou,
        sahi: { ...sahi, enabled: sahiAllowed && sahi.enabled },
        export_format: exportFormat,
        image: null,
        params,
        when,
      });
      if (run.status === 'failed') setError(run.error || 'The run failed to start');
      onLaunched(run);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLaunching(false);
    }
  };

  const gpuOptions = node && node.gpu_vendor === 'nvidia' && node.gpu_count > 0 ? Array.from({ length: node.gpu_count }, (_, i) => String(i)) : [];

  return (
    <div className={cardCls}>
      <div className="flex items-center space-x-2">
        <Play className="w-5 h-5 text-amber-400" />
        <h2 className="text-base font-bold text-white">Run {plan.name}</h2>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {(Object.keys(KIND_LABEL) as MLRunKind[]).map((k) => (
          <button
            key={k}
            onClick={() => {
              setKind(k);
              // Train fine-tunes the base model by default; everything else defaults to the latest trained weights.
              if (k === 'train' && weights.startsWith('run:')) setWeights('');
              if (k !== 'train' && !weights && trained[0]) setWeights(`run:${trained[0].id}`);
            }}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold border ${
              kind === k ? 'bg-amber-500/10 text-amber-400 border-amber-600' : 'border-dark-600 text-gray-400 hover:text-gray-200'
            }`}
          >
            {KIND_LABEL[k]}
          </button>
        ))}
      </div>
      <p className="text-[11px] text-gray-500">
        {kind === 'train' && 'Trains on the dataset\'s train split and validates every epoch. best.pt lands in the run folder on the node.'}
        {kind === 'val' && 'Scores the model on the val split: mAP, precision and recall per class (accuracy for classifiers).'}
        {kind === 'test' && 'Scores the model on the held-out test split; use it once you are done tuning.'}
        {kind === 'predict' && 'Runs the model on images, a folder or a video on the node and saves annotated copies and predictions.json.'}
        {kind === 'export' && 'Converts the weights for deployment (ONNX, TensorRT engine, OpenVINO, ...).'}
      </p>
      <ErrorBox error={error} onClose={() => setError(null)} />
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        <div>
          <label className={labelCls}>Node</label>
          <select value={nodeId} onChange={(e) => setNodeId(e.target.value)} className={inputCls}>
            <option value="">{dataset ? `Dataset's node (${nodes.find((n) => n.id === dataset.node_id)?.name || '?'})` : 'Recommended'}</option>
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {n.name} {n.gpu_vendor === 'nvidia' ? `(${n.gpu_info})` : '(CPU)'}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className={labelCls}>Device</label>
          <select value={device} onChange={(e) => setDevice(e.target.value)} className={inputCls}>
            <option value="auto">Auto (first GPU, else CPU)</option>
            <option value="cpu">CPU</option>
            {gpuOptions.length > 1 && <option value="all">All {gpuOptions.length} GPUs</option>}
            {gpuOptions.map((g) => (
              <option key={g} value={g}>
                GPU {g}
              </option>
            ))}
          </select>
        </div>
        {usesQueue && (
          <div>
            <label htmlFor="run-when" className={labelCls}>Start</label>
            <select id="run-when" value={when} onChange={(e) => setWhenChoice(e.target.value as QueueWhen)} className={inputCls}>
              <option value="now">When the GPU is free</option>
              <option value="overnight">Overnight{kind === 'train' ? ', paused during the day' : ''}</option>
            </select>
          </div>
        )}
        <div>
          <label className={labelCls}>Weights</label>
          <select value={weights} onChange={(e) => setWeights(e.target.value)} className={inputCls}>
            {!custom && <option value="">{kind === 'train' ? `Fine-tune ${plan.base_model}` : plan.base_model}</option>}
            {custom && <option value="">{kind === 'train' ? 'New network' : 'Pick a trained run'}</option>}
            {trained.map((r) => (
              <option key={r.id} value={`run:${r.id}`}>
                best.pt of {new Date(r.created_at).toLocaleString()} {headline(r) ? `(${headline(r)![0]} ${fmtMetric(headline(r)![1])})` : ''}
              </option>
            ))}
            <option value="custom">A .pt file on the node...</option>
          </select>
        </div>
        {weights === 'custom' && (
          <div className="md:col-span-3">
            <label className={labelCls}>Weights path on the node</label>
            <input value={customWeights} onChange={(e) => setCustomWeights(e.target.value)} placeholder="/mnt/models/birds.pt" className={inputCls} />
          </div>
        )}
        {kind === 'predict' && (
          <div className="md:col-span-3">
            <label className={labelCls}>Source on the node (image, folder or video{custom ? ', or a .csv for tabular networks' : ''})</label>
            <input value={source} onChange={(e) => setSource(e.target.value)} placeholder="/mnt/cameras/2026-10-20" className={inputCls} />
          </div>
        )}
        {(kind === 'predict' || kind === 'val' || kind === 'test') && !custom && (
          <>
            {kind === 'predict' && (
              <div>
                <label className={labelCls}>Confidence threshold</label>
                <input type="number" min={0} max={1} step={0.05} value={conf} onChange={(e) => setConf(Number(e.target.value))} className={inputCls} />
              </div>
            )}
            <div>
              <label className={labelCls}>NMS IoU</label>
              <input type="number" min={0.05} max={1} step={0.05} value={iou} onChange={(e) => setIou(Number(e.target.value))} className={inputCls} />
            </div>
          </>
        )}
        {!custom && (
          <div>
            <label className={labelCls}>Image size (default {plan.params.imgsz})</label>
            <input type="number" min={32} step={32} value={imgsz} onChange={(e) => setImgsz(e.target.value)} className={inputCls} />
          </div>
        )}
        {kind === 'train' && (
          <div>
            <label className={labelCls}>Epochs (default {plan.params.epochs})</label>
            <input type="number" min={1} value={epochs} onChange={(e) => setEpochs(e.target.value)} className={inputCls} />
          </div>
        )}
        {(kind === 'train' || kind === 'val' || kind === 'test') && (
          <div>
            <label className={labelCls}>Batch (default {plan.params.batch})</label>
            <input type="number" min={-1} value={batch} onChange={(e) => setBatch(e.target.value)} className={inputCls} />
          </div>
        )}
        {kind === 'export' && (
          <div>
            <label className={labelCls}>Format</label>
            <select value={exportFormat} onChange={(e) => setExportFormat(e.target.value as MLRunInput['export_format'])} className={inputCls}>
              {(custom ? ['onnx', 'torchscript'] : ['onnx', 'engine', 'openvino', 'torchscript', 'ncnn', 'tflite', 'coreml']).map((f) => (
                <option key={f} value={f}>
                  {f === 'engine' ? 'TensorRT engine (NVIDIA node)' : f}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      {sahiAllowed && (
        <div className="p-3 rounded-xl border border-dark-700 bg-dark-900/40 space-y-3">
          <label className="flex items-center space-x-2 text-xs text-gray-200 cursor-pointer">
            <input
              type="checkbox"
              checked={sahi.enabled}
              onChange={(e) => setSahi({ ...sahi, enabled: e.target.checked })}
              className="w-4 h-4 rounded bg-dark-900 border-dark-600"
            />
            <span className="font-semibold">SAHI sliced inference</span>
            <span className="text-gray-500">— finds small objects in large images by predicting on overlapping tiles</span>
          </label>
          {sahi.enabled && (
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <div>
                <label className={labelCls}>Slice width</label>
                <input type="number" min={64} step={32} value={sahi.slice_width} onChange={(e) => setSahi({ ...sahi, slice_width: Number(e.target.value) })} className={inputCls} />
              </div>
              <div>
                <label className={labelCls}>Slice height</label>
                <input type="number" min={64} step={32} value={sahi.slice_height} onChange={(e) => setSahi({ ...sahi, slice_height: Number(e.target.value) })} className={inputCls} />
              </div>
              <div>
                <label className={labelCls}>Overlap (width)</label>
                <input type="number" min={0} max={0.9} step={0.05} value={sahi.overlap_width_ratio} onChange={(e) => setSahi({ ...sahi, overlap_width_ratio: Number(e.target.value) })} className={inputCls} />
              </div>
              <div>
                <label className={labelCls}>Overlap (height)</label>
                <input type="number" min={0} max={0.9} step={0.05} value={sahi.overlap_height_ratio} onChange={(e) => setSahi({ ...sahi, overlap_height_ratio: Number(e.target.value) })} className={inputCls} />
              </div>
              <div>
                <label className={labelCls}>Merge method</label>
                <select value={sahi.postprocess_type} onChange={(e) => setSahi({ ...sahi, postprocess_type: e.target.value as SahiParams['postprocess_type'] })} className={inputCls}>
                  <option value="GREEDYNMM">Greedy NMM (default)</option>
                  <option value="NMM">NMM</option>
                  <option value="NMS">NMS</option>
                </select>
              </div>
              <div>
                <label className={labelCls}>Match metric</label>
                <select value={sahi.postprocess_match_metric} onChange={(e) => setSahi({ ...sahi, postprocess_match_metric: e.target.value as SahiParams['postprocess_match_metric'] })} className={inputCls}>
                  <option value="IOS">IOS</option>
                  <option value="IOU">IOU</option>
                </select>
              </div>
              <div>
                <label className={labelCls}>Match threshold</label>
                <input type="number" min={0.05} max={1} step={0.05} value={sahi.postprocess_match_threshold} onChange={(e) => setSahi({ ...sahi, postprocess_match_threshold: Number(e.target.value) })} className={inputCls} />
              </div>
              <label className="flex items-center space-x-2 text-xs text-gray-300 cursor-pointer self-end pb-2">
                <input type="checkbox" checked={sahi.perform_standard_pred} onChange={(e) => setSahi({ ...sahi, perform_standard_pred: e.target.checked })} className="w-4 h-4 rounded bg-dark-900 border-dark-600" />
                <span>Also predict on the full image</span>
              </label>
            </div>
          )}
        </div>
      )}

      <div className="flex items-center justify-between gap-3">
        <span className="text-[11px] text-gray-500">
          {node ? `Runs on ${node.name} in ${node.gpu_vendor === 'nvidia' && device !== 'cpu' ? 'the CUDA' : 'the CPU'} Ultralytics image. The first run pulls the image (several GB).` : ''}
        </span>
        <button
          onClick={launch}
          disabled={launching || (kind === 'predict' && !source.trim()) || (needsWeights && !weights) || (weights === 'custom' && !customWeights.trim())}
          className={`${btnCls} px-5 py-2 bg-gradient-to-r from-amber-600 to-orange-600 hover:from-amber-500 hover:to-orange-500 text-white flex-shrink-0`}
        >
          <Play className="w-3.5 h-3.5" />
          <span>{launching ? (usesQueue ? 'Adding to the queue...' : 'Starting (pulling image)...') : `Start ${KIND_LABEL[kind].toLowerCase()}`}</span>
        </button>
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Runs: table, details, logs
// ---------------------------------------------------------------------------

const LineChart: React.FC<{ points: { x: number; y: number }[] }> = ({ points }) => {
  if (points.length < 2) return <div className="text-xs text-gray-500 py-8 text-center">Not enough epochs to chart yet.</div>;
  const w = 600;
  const h = 180;
  const pad = 32;
  const xs = points.map((p) => p.x);
  const ys = points.map((p) => p.y);
  const [x0, x1] = [Math.min(...xs), Math.max(...xs)];
  let [y0, y1] = [Math.min(...ys), Math.max(...ys)];
  if (y0 === y1) [y0, y1] = [y0 - Math.max(Math.abs(y0) * 0.1, 1e-3), y1 + Math.max(Math.abs(y1) * 0.1, 1e-3)];
  const sx = (x: number) => pad + ((x - x0) / (x1 - x0 || 1)) * (w - pad * 1.5);
  const sy = (y: number) => h - pad + -((y - y0) / (y1 - y0)) * (h - pad * 1.6);
  const d = points.map((p, i) => `${i ? 'L' : 'M'}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join(' ');
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="w-full h-44">
      {[y0, (y0 + y1) / 2, y1].map((v) => (
        <g key={v}>
          <line x1={pad} x2={w - pad / 2} y1={sy(v)} y2={sy(v)} stroke="#334155" strokeDasharray="3 3" />
          <text x={pad - 4} y={sy(v) + 3} fontSize="9" textAnchor="end" fill="#94a3b8">
            {fmtMetric(v)}
          </text>
        </g>
      ))}
      <text x={sx(x0)} y={h - 8} fontSize="9" fill="#94a3b8">
        epoch {x0}
      </text>
      <text x={sx(x1)} y={h - 8} fontSize="9" textAnchor="end" fill="#94a3b8">
        {x1}
      </text>
      <path d={d} fill="none" stroke="#22d3ee" strokeWidth="2" />
      {points.length <= 60 && points.map((p) => <circle key={p.x} cx={sx(p.x)} cy={sy(p.y)} r="2.5" fill="#22d3ee" />)}
    </svg>
  );
};

const IMAGE_RE = /\.(png|jpe?g|webp|gif|bmp)$/i;

const useEscape = (onClose: () => void) =>
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

const RunDetails: React.FC<{ run: MLRun; nodeName: string; onClose: () => void }> = ({ run, nodeName, onClose }) => {
  useEscape(onClose);
  const [artifacts, setArtifacts] = useState<MLArtifact[] | null>(null);
  const [artifactError, setArtifactError] = useState<string | null>(null);
  const metricKeys = useMemo(() => {
    const keys = new Set<string>();
    run.history.forEach((h) => Object.keys(h).forEach((k) => k !== 'epoch' && keys.add(k)));
    return [...keys];
  }, [run.history]);
  const [pickedKey, setChartKey] = useState<string>('');
  const [preview, setPreview] = useState<string | null>(null);
  const chartKey = metricKeys.includes(pickedKey)
    ? pickedKey
    : (HEADLINE[run.task] || []).find((k) => metricKeys.includes(k)) || metricKeys[0] || '';

  useEffect(() => {
    api
      .getMLArtifacts(run.id)
      .then(setArtifacts)
      .catch((err) => setArtifactError(err.message));
  }, [run.id, run.status]);

  const images = (artifacts || []).filter((a) => IMAGE_RE.test(a.path) && a.size < 30 * 2 ** 20);
  const files = (artifacts || []).filter((a) => !IMAGE_RE.test(a.path));
  const points = run.history.filter((h) => h[chartKey] != null).map((h) => ({ x: h.epoch, y: h[chartKey] }));
  const perClassCols = run.per_class.length ? Object.keys(run.per_class[0]) : [];

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
      <div className="bg-dark-800 border border-dark-700 rounded-2xl max-w-6xl w-full shadow-2xl max-h-[90vh] flex flex-col">
        <div className="flex items-center justify-between p-4 border-b border-dark-700">
          <div className="min-w-0">
            <h3 className="text-base font-bold text-white truncate">{run.name}</h3>
            <div className="text-[11px] text-gray-400 font-mono truncate">
              {nodeName} · {run.device_used} · {run.output_dir}
            </div>
          </div>
          <button onClick={onClose} className="p-1.5 text-gray-400 hover:text-white rounded-lg hover:bg-dark-700">
            <X className="w-4 h-4" />
          </button>
        </div>
        <div className="flex-1 overflow-auto p-4 space-y-5">
          <div className="flex flex-wrap items-center gap-2">
            <span className={`text-[10px] px-2 py-0.5 rounded-full border font-mono uppercase ${statusCls[run.status]}`}>{run.status}</span>
            {run.summary && <span className="text-sm text-gray-200">{run.summary}</span>}
          </div>
          {run.error && <ErrorBox error={run.error} />}

          {metricKeys.length > 0 && (
            <div className="p-3 rounded-xl border border-dark-700 bg-dark-900/40">
              <div className="flex items-center justify-between mb-2">
                <span className="text-xs text-gray-300 font-semibold flex items-center gap-1.5">
                  <BarChart3 className="w-3.5 h-3.5 text-cyan-400" /> Per epoch
                </span>
                <select value={chartKey} onChange={(e) => setChartKey(e.target.value)} className="bg-dark-900 border border-dark-600 rounded px-2 py-1 text-[11px] text-white font-mono">
                  {metricKeys.map((k) => (
                    <option key={k} value={k}>
                      {k}
                    </option>
                  ))}
                </select>
              </div>
              <LineChart points={points} />
            </div>
          )}

          {Object.keys(run.metrics).length > 0 && (
            <div>
              <div className="text-xs text-gray-300 font-semibold mb-2">{run.status === 'running' ? 'Latest metrics' : 'Final metrics'}</div>
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2">
                {Object.entries(run.metrics).map(([k, v]) => (
                  <div key={k} className="p-2 rounded-lg bg-dark-900/60 border border-dark-700">
                    <div className="text-[10px] text-gray-500 font-mono truncate" title={k}>
                      {k}
                    </div>
                    <div className="text-sm text-white font-mono">{fmtMetric(v)}</div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {run.per_class.length > 0 && (
            <div>
              <div className="text-xs text-gray-300 font-semibold mb-2">Per class</div>
              <div className="rounded-lg border border-dark-700 overflow-x-auto max-h-72">
                <table className="w-full text-[11px] font-mono text-gray-300">
                  <thead className="bg-dark-900/80 text-gray-500 sticky top-0">
                    <tr>
                      {perClassCols.map((c) => (
                        <th key={c} className="px-2 py-1 text-left">
                          {c}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-dark-700">
                    {run.per_class.map((row, i) => (
                      <tr key={i}>
                        {perClassCols.map((c) => (
                          <td key={c} className="px-2 py-1">
                            {typeof row[c] === 'number' ? fmtMetric(row[c] as number) : row[c]}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          <div>
            <div className="text-xs text-gray-300 font-semibold mb-2">Files on the node</div>
            {artifactError && <ErrorBox error={artifactError} />}
            {!artifacts && !artifactError && <div className="text-xs text-gray-500">Loading...</div>}
            {images.length > 0 && (
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2 mb-3">
                {images.slice(0, 48).map((a) => (
                  <button key={a.path} onClick={() => setPreview(a.path)} className="group text-left rounded-lg border border-dark-700 overflow-hidden bg-dark-900">
                    <img src={api.mlFileUrl(run.id, a.path)} alt={a.path} loading="lazy" className="w-full h-28 object-contain bg-black/40" />
                    <div className="px-2 py-1 text-[10px] text-gray-400 font-mono truncate group-hover:text-white">{a.path}</div>
                  </button>
                ))}
              </div>
            )}
            {files.length > 0 && (
              <div className="rounded-lg border border-dark-700 divide-y divide-dark-700">
                {files.map((a) => (
                  <a
                    key={a.path}
                    href={api.mlFileUrl(run.id, a.path, true)}
                    className="flex items-center justify-between px-3 py-1.5 text-[11px] font-mono text-gray-300 hover:bg-dark-700"
                  >
                    <span className="truncate">{a.path}</span>
                    <span className="flex items-center gap-2 text-gray-500 flex-shrink-0">
                      {fmtBytes(a.size)} <Download className="w-3 h-3" />
                    </span>
                  </a>
                ))}
              </div>
            )}
            {artifacts && artifacts.length === 0 && <div className="text-xs text-gray-500">No files yet.</div>}
          </div>
        </div>
      </div>
      {preview && (
        <div className="fixed inset-0 z-[60] flex items-center justify-center p-4 bg-black/85" onClick={() => setPreview(null)}>
          <img src={api.mlFileUrl(run.id, preview)} alt={preview} className="max-w-full max-h-full object-contain" />
        </div>
      )}
    </div>
  );
};

const LogsModal: React.FC<{ run: MLRun; onClose: () => void }> = ({ run, onClose }) => {
  useEscape(onClose);
  const [logs, setLogs] = useState('');
  const [following, setFollowing] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const preRef = useRef<HTMLPreElement | null>(null);

  useEffect(() => {
    api.getMLRunLogs(run.id).then(setLogs).catch((err) => setLogs(`[ERROR] ${err.message}`));
    return () => abortRef.current?.abort();
  }, [run.id]);

  useEffect(() => {
    if (following && preRef.current) preRef.current.scrollTop = preRef.current.scrollHeight;
  }, [logs, following]);

  const toggleFollow = async () => {
    if (following) {
      abortRef.current?.abort();
      return;
    }
    const controller = new AbortController();
    abortRef.current = controller;
    setFollowing(true);
    setLogs('');
    try {
      // Ultralytics redraws progress bars with \r; keep only the last state of each line.
      await streamText(
        api.followMLRunLogsPath(run.id),
        (c) => setLogs((p) => (p + c).replace(/[^\n]*\r(?!\n)/g, '').slice(-200000)),
        {},
        controller.signal
      );
    } catch (err: any) {
      if (err.name !== 'AbortError') setLogs((p) => p + `\n[ERROR] ${err.message}`);
    } finally {
      setFollowing(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
      <div className="bg-dark-800 border border-dark-700 rounded-2xl max-w-5xl w-full shadow-2xl max-h-[85vh] flex flex-col">
        <div className="flex items-center justify-between p-4 border-b border-dark-700">
          <h3 className="text-base font-bold text-white truncate">Logs: {run.name}</h3>
          <div className="flex items-center space-x-2">
            <button
              onClick={toggleFollow}
              className={`${btnCls} ${following ? 'bg-emerald-950 text-emerald-400 border border-emerald-800' : 'bg-dark-700 text-gray-200'}`}
            >
              <Radio className={`w-3.5 h-3.5 ${following ? 'animate-pulse' : ''}`} />
              <span>{following ? 'Following' : 'Follow'}</span>
            </button>
            <button onClick={onClose} className="p-1.5 text-gray-400 hover:text-white rounded-lg hover:bg-dark-700">
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>
        <pre ref={preRef} className="flex-1 overflow-auto p-4 bg-dark-900/80 text-[11px] text-gray-200 font-mono whitespace-pre-wrap">
          {logs.replace(/[^\n]*\r(?!\n)/g, '') || '(no output yet)'}
        </pre>
      </div>
    </div>
  );
};

/** The run saved at least one finished epoch before it stopped. */
const canResume = (r: MLRun) => r.kind === 'train' && (r.status === 'cancelled' || r.status === 'failed') && !!r.epoch;

const RunsTable: React.FC<{
  runs: MLRun[];
  nodes: Node[];
  plans: MLPlan[];
  reload: () => Promise<void>;
  onError: (e: string) => void;
  onOpen: (run: MLRun) => void;
  onLogs: (run: MLRun) => void;
}> = ({ runs, nodes, plans, reload, onError, onOpen, onLogs }) => {
  const [resuming, setResuming] = useState<string | null>(null);
  const resume = async (run: MLRun) => {
    setResuming(run.id);
    try {
      const started = await api.resumeMLRun(run.id);
      if (started.status === 'failed') onError(started.error || 'The run failed to start');
    } catch (err: any) {
      onError(err.message);
    }
    await reload();
    setResuming(null);
  };
  const runNow = async (run: MLRun) => {
    await api.setQueueWhen(run.id, 'now').catch((e) => onError(e.message));
    await reload();
  };
  const nodeName = (id: string) => nodes.find((n) => n.id === id)?.name || id;
  const planName = (id: string) => plans.find((p) => p.id === id)?.name;
  return (
    <div className="rounded-xl border border-dark-700 overflow-x-auto">
      <table className="w-full text-left text-xs text-gray-300 min-w-[720px]">
        <thead className="uppercase bg-dark-900/80 text-gray-400 font-mono">
          <tr>
            <th className="px-4 py-2.5">Run</th>
            <th className="px-4 py-2.5">Node</th>
            <th className="px-4 py-2.5">Status</th>
            <th className="px-4 py-2.5">Result</th>
            <th className="px-4 py-2.5">Started</th>
            <th className="px-4 py-2.5 text-right">Actions</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-dark-700 bg-dark-800">
          {runs.length === 0 && (
            <tr>
              <td colSpan={6} className="px-4 py-6 text-center text-gray-500">
                No runs yet. Create a plan, then start a run from it.
              </td>
            </tr>
          )}
          {runs.map((r) => {
            const head = headline(r);
            const pct = r.epoch && r.epochs ? Math.min(100, (r.epoch / r.epochs) * 100) : 0;
            return (
              <tr key={r.id} className="hover:bg-dark-700/40 cursor-pointer" onClick={() => onOpen(r)}>
                <td className="px-4 py-2.5">
                  <div className="text-white font-semibold flex items-center gap-1.5">
                    <span>{r.name}</span>
                    {r.device_used.startsWith('cuda') && <Zap className="w-3 h-3 text-amber-400" />}
                  </div>
                  <div className="text-[10px] text-gray-500">{planName(r.plan_id) ? '' : 'plan deleted'}</div>
                </td>
                <td className="px-4 py-2.5">{nodeName(r.node_id)}</td>
                <td className="px-4 py-2.5">
                  <span className={`text-[10px] px-2 py-0.5 rounded-full border font-mono uppercase ${statusCls[r.status]}`}>{r.status}</span>
                  {canResume(r) && (
                    <div className="text-[10px] text-gray-500 mt-1">
                      stopped after epoch {r.epoch}/{r.epochs}
                    </div>
                  )}
                  {r.status === 'queued' && (
                    <div className="text-[10px] text-gray-500 mt-1">
                      {r.when === 'overnight' ? 'runs overnight' : 'waits for the GPU'}
                      {r.epoch ? `, continues after epoch ${r.epoch}/${r.epochs}` : ''}
                    </div>
                  )}
                  {r.kind === 'train' && r.status === 'running' && r.epochs && (
                    <div className="mt-1.5 w-28">
                      <div className="h-1.5 rounded-full bg-dark-700 overflow-hidden">
                        <div className="h-full bg-cyan-500" style={{ width: `${pct}%` }} />
                      </div>
                      <div className="text-[10px] text-gray-500 mt-0.5">
                        epoch {r.epoch || 0}/{r.epochs}
                      </div>
                    </div>
                  )}
                </td>
                <td className="px-4 py-2.5">
                  {head ? (
                    <span className="font-mono">
                      <span className="text-gray-500">{head[0]}</span> <span className="text-white">{fmtMetric(head[1])}</span>
                    </span>
                  ) : r.error ? (
                    <span className="text-rose-400 truncate block max-w-[220px]" title={r.error}>
                      {r.error}
                    </span>
                  ) : (
                    <span className="text-gray-500">{r.summary || '-'}</span>
                  )}
                </td>
                <td className="px-4 py-2.5 font-mono text-[11px] text-gray-400">{new Date(r.created_at).toLocaleString()}</td>
                <td className="px-4 py-2.5" onClick={(e) => e.stopPropagation()}>
                  <div className="flex items-center justify-end space-x-1">
                    <button onClick={() => onLogs(r)} className="p-1.5 text-gray-400 hover:text-white rounded hover:bg-dark-700" title="Logs">
                      <FileText className="w-3.5 h-3.5" />
                    </button>
                    {r.status === 'queued' && r.when === 'overnight' && (
                      <button
                        onClick={() => runNow(r)}
                        className="p-1.5 text-emerald-400 hover:bg-emerald-950/40 rounded"
                        title="Run now"
                        aria-label={`Run ${r.name} now`}
                      >
                        <Play className="w-3.5 h-3.5" />
                      </button>
                    )}
                    {['queued', 'pending', 'running'].includes(r.status) && (
                      <button
                        onClick={async () => {
                          await api.cancelMLRun(r.id).catch((e) => onError(e.message));
                          reload();
                        }}
                        className="p-1.5 text-amber-400 hover:bg-amber-950/40 rounded"
                        title="Cancel"
                      >
                        <Square className="w-3.5 h-3.5" />
                      </button>
                    )}
                    {canResume(r) && (
                      <button
                        onClick={() => resume(r)}
                        disabled={resuming === r.id}
                        className="p-1.5 text-emerald-400 hover:bg-emerald-950/40 rounded disabled:opacity-50"
                        title={`Resume from epoch ${r.epoch}`}
                        aria-label={`Resume ${r.name}`}
                      >
                        {resuming === r.id ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                      </button>
                    )}
                    <button
                      onClick={async () => {
                        if (!confirm(`Delete run "${r.name}"?`)) return;
                        const files = confirm(`Also delete its folder on ${nodeName(r.node_id)} (weights, plots, predictions)?\n\n${r.output_dir}`);
                        await api.deleteMLRun(r.id, files).catch((e) => onError(e.message));
                        reload();
                      }}
                      className="p-1.5 text-rose-400 hover:bg-rose-950/40 rounded"
                      title="Delete"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};

// ---------------------------------------------------------------------------

export const MLStudio: React.FC<MLStudioProps> = ({ nodes }) => {
  const [section, setSection] = useState<Section>('plans');
  const [datasets, setDatasets] = useState<MLDataset[]>([]);
  const [plans, setPlans] = useState<MLPlan[]>([]);
  const [runs, setRuns] = useState<MLRun[]>([]);
  const [selectedPlan, setSelectedPlan] = useState<string | 'new'>('new');
  const [error, setError] = useState<string | null>(null);
  const [details, setDetails] = useState<MLRun | null>(null);
  const [logsRun, setLogsRun] = useState<MLRun | null>(null);

  const loadDatasets = useCallback(async () => setDatasets(await api.getMLDatasets()), []);
  const loadPlans = useCallback(async () => setPlans(await api.getMLPlans()), []);
  const loadRuns = useCallback(async () => {
    try {
      const fresh = await api.getMLRuns();
      setRuns(fresh);
      setDetails((d) => (d ? fresh.find((r) => r.id === d.id) || d : d));
    } catch (err: any) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    Promise.all([loadDatasets(), loadPlans(), loadRuns()]).catch((err) => setError(err.message));
  }, [loadDatasets, loadPlans, loadRuns]);

  // Poll while anything is running.
  const active = runs.some((r) => ['queued', 'pending', 'running'].includes(r.status));
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(loadRuns, 10000);
    return () => clearInterval(timer);
  }, [active, loadRuns]);

  const closeDetails = useCallback(() => setDetails(null), []);
  const closeLogs = useCallback(() => setLogsRun(null), []);
  const plan = plans.find((p) => p.id === selectedPlan) || null;
  const planRuns = plan ? runs.filter((r) => r.plan_id === plan.id) : [];
  const runningCount = runs.filter((r) => r.status === 'running').length;

  const tabs: { id: Section; label: string; icon: React.ElementType; count?: number }[] = [
    { id: 'plans', label: 'Plans', icon: ListChecks, count: plans.length },
    { id: 'datasets', label: 'Datasets', icon: Database, count: datasets.length },
    { id: 'runs', label: 'Runs', icon: BarChart3, count: runs.length },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center space-x-2">
            <Network className="w-5 h-5 text-violet-400" />
            <span>ML Studio</span>
          </h1>
          <p className="text-xs text-gray-400 mt-1">
            Plan, train, validate and test neural networks on your own machines, and run YOLO26 / YOLO11 detection with SAHI
            sliced inference. {runningCount > 0 && <span className="text-cyan-400">{runningCount} running.</span>}
          </p>
        </div>
        <div className="flex items-center gap-1 p-1 rounded-xl bg-dark-800 border border-dark-700 self-start">
          {tabs.map((t) => (
            <button
              key={t.id}
              onClick={() => setSection(t.id)}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold ${
                section === t.id ? 'bg-cyan-500/10 text-cyan-400' : 'text-gray-400 hover:text-gray-200'
              }`}
            >
              <t.icon className="w-3.5 h-3.5" />
              <span>{t.label}</span>
              <span className="text-gray-500">{t.count}</span>
            </button>
          ))}
          <button onClick={() => { loadDatasets(); loadPlans(); loadRuns(); }} className="p-1.5 text-gray-400 hover:text-white rounded-lg" title="Refresh">
            <RefreshCw className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      <ErrorBox error={error} onClose={() => setError(null)} />

      {section === 'datasets' && <DatasetsPanel nodes={nodes} datasets={datasets} reload={loadDatasets} />}

      {section === 'plans' && (
        <div className="space-y-6">
          <div className="flex flex-wrap gap-2">
            <button
              onClick={() => setSelectedPlan('new')}
              className={`${btnCls} border ${selectedPlan === 'new' ? 'border-violet-600 bg-violet-500/10 text-violet-300' : 'border-dark-600 text-gray-300 hover:bg-dark-700'}`}
            >
              <Plus className="w-3.5 h-3.5" />
              <span>New plan</span>
            </button>
            {plans.map((p) => (
              <button
                key={p.id}
                onClick={() => setSelectedPlan(p.id)}
                className={`${btnCls} border ${selectedPlan === p.id ? 'border-violet-600 bg-violet-500/10 text-violet-300' : 'border-dark-600 text-gray-300 hover:bg-dark-700'}`}
                title={p.description}
              >
                <span>{p.name}</span>
                <span className="text-[10px] text-gray-500 font-mono">{p.framework === 'ultralytics' ? p.base_model : `${p.layers.length} layers`}</span>
              </button>
            ))}
          </div>
          {datasets.length === 0 && (
            <div className="p-3 rounded-xl bg-dark-800 border border-dark-700 text-xs text-gray-400">
              Add a dataset first on the{' '}
              <button onClick={() => setSection('datasets')} className="text-cyan-400 underline">
                Datasets
              </button>{' '}
              tab so plans can be checked against it.
            </div>
          )}
          <PlanEditor
            key={plan?.id || 'new'}
            plan={plan}
            datasets={datasets}
            onSaved={(saved) => {
              loadPlans();
              setSelectedPlan(saved.id);
            }}
            onDeleted={() => {
              loadPlans();
              setSelectedPlan('new');
            }}
          />
          {plan && (
            <>
              <RunLauncher
                key={plan.id}
                plan={plan}
                nodes={nodes}
                datasets={datasets}
                runs={runs}
                onLaunched={(run) => {
                  loadRuns();
                  if (run.status !== 'failed') setDetails(run);
                }}
              />
              {planRuns.length > 0 && (
                <div className="space-y-2">
                  <div className="text-xs text-gray-400 font-semibold uppercase tracking-wider">Runs of this plan</div>
                  <RunsTable runs={planRuns} nodes={nodes} plans={plans} reload={loadRuns} onError={setError} onOpen={setDetails} onLogs={setLogsRun} />
                </div>
              )}
            </>
          )}
        </div>
      )}

      {section === 'runs' && (
        <RunsTable runs={runs} nodes={nodes} plans={plans} reload={loadRuns} onError={setError} onOpen={setDetails} onLogs={setLogsRun} />
      )}

      {details && <RunDetails run={details} nodeName={nodes.find((n) => n.id === details.node_id)?.name || details.node_id} onClose={closeDetails} />}
      {logsRun && <LogsModal run={logsRun} onClose={closeLogs} />}
    </div>
  );
};
