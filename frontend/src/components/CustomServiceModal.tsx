import React, { useState } from 'react';
import { ServiceTemplate, ServiceCategory, PortMapping, VolumeMapping } from '../types';

interface CustomServiceModalProps {
  existingIds: Set<string>;
  onClose: () => void;
  onSave: (svc: Partial<ServiceTemplate>) => Promise<void>;
}

const inputCls =
  'w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-cyan-500';

const slugify = (s: string) =>
  s
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 63);

/** "8080:80" or "53:53/udp" per line */
const parsePorts = (text: string): PortMapping[] =>
  text
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean)
    .map((l) => {
      const [mapping, protocol = 'tcp'] = l.split('/');
      const [host, container] = mapping.split(':').map((x) => parseInt(x, 10));
      return { host, container: container || host, protocol };
    })
    .filter((p) => !Number.isNaN(p.host));

/** "./data:/data" or "/media/movies:/movies:ro" per line */
const parseVolumes = (text: string): VolumeMapping[] =>
  text
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean)
    .map((l) => {
      const [host_path, container_path, mode] = l.split(':');
      return { host_path, container_path: container_path || host_path, mode: mode === 'ro' ? 'ro' : 'rw' };
    });

const parseEnv = (text: string): Record<string, string> =>
  Object.fromEntries(
    text
      .split('\n')
      .map((l) => l.trim())
      .filter((l) => l && l.includes('='))
      .map((l) => [l.slice(0, l.indexOf('=')).trim(), l.slice(l.indexOf('=') + 1)])
  );

export const CustomServiceModal: React.FC<CustomServiceModalProps> = ({ existingIds, onClose, onSave }) => {
  const [form, setForm] = useState({
    name: '',
    image: '',
    category: 'custom' as ServiceCategory,
    description: '',
    ports: '',
    volumes: '',
    env: '',
    command: '',
    min_ram_mb: 512,
    min_cpu_cores: 0.5,
    gpu: 'none' as ServiceTemplate['preferred_gpu_type'],
    requires_gpu: false,
    always_on: false,
  });
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const id = slugify(form.name);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!id) return setError('Name is required');
    if (existingIds.has(id)) return setError(`A service with id "${id}" already exists`);
    setSaving(true);
    setError(null);
    try {
      await onSave({
        id,
        name: form.name,
        image: form.image.trim(),
        category: form.category,
        description: form.description,
        default_ports: parsePorts(form.ports),
        storage_requirements: parseVolumes(form.volumes),
        env_variables: parseEnv(form.env),
        command: form.command.trim() ? form.command.trim().split(/\s+/) : null,
        min_ram_mb: form.min_ram_mb,
        min_cpu_cores: form.min_cpu_cores,
        preferred_gpu_type: form.gpu,
        requires_gpu: form.requires_gpu && form.gpu !== 'none',
        always_on: form.always_on,
        default_enabled: true,
      });
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
      <form
        onSubmit={submit}
        className="bg-dark-800 border border-dark-700 rounded-2xl max-w-2xl w-full p-6 shadow-2xl max-h-[90vh] overflow-y-auto space-y-4"
      >
        <div>
          <h2 className="text-lg font-bold text-white">Add custom service</h2>
          <p className="text-xs text-gray-400 mt-1">
            Any Docker image can be planned, linked and deployed like the built-ins. Env values may use{' '}
            <code className="text-cyan-400">{'{{service:postgresql:host}}'}</code>,{' '}
            <code className="text-cyan-400">{'{{service:ollama:url}}'}</code> or{' '}
            <code className="text-cyan-400">{'{{secret:my_password}}'}</code>.
          </p>
        </div>

        {error && <div className="p-2.5 rounded-lg bg-rose-950/40 border border-rose-800 text-rose-300 text-xs">{error}</div>}

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div>
            <label className="text-[11px] text-gray-400 block mb-1">Name</label>
            <input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} className={inputCls} />
            {id && <span className="text-[10px] text-gray-500 font-mono">id: {id}</span>}
          </div>
          <div>
            <label className="text-[11px] text-gray-400 block mb-1">Image</label>
            <input
              required
              value={form.image}
              onChange={(e) => setForm({ ...form, image: e.target.value })}
              placeholder="ghcr.io/owner/app:latest"
              className={inputCls}
            />
          </div>
          <div>
            <label className="text-[11px] text-gray-400 block mb-1">Category</label>
            <select
              value={form.category}
              onChange={(e) => setForm({ ...form, category: e.target.value as ServiceCategory })}
              className={inputCls}
            >
              {['custom', 'llm', 'ai', 'ml', 'media', 'arr', 'privacy', 'database', 'monitoring', 'management', 'proxy', 'home'].map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-[11px] text-gray-400 block mb-1">Description</label>
            <input value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} className={inputCls} />
          </div>
          <div>
            <label className="text-[11px] text-gray-400 block mb-1">Ports (host:container[/udp] per line)</label>
            <textarea rows={3} value={form.ports} onChange={(e) => setForm({ ...form, ports: e.target.value })} placeholder="8090:80" className={inputCls} />
          </div>
          <div>
            <label className="text-[11px] text-gray-400 block mb-1">Volumes (host:container[:ro] per line)</label>
            <textarea
              rows={3}
              value={form.volumes}
              onChange={(e) => setForm({ ...form, volumes: e.target.value })}
              placeholder="./myapp/data:/data"
              className={inputCls}
            />
          </div>
          <div>
            <label className="text-[11px] text-gray-400 block mb-1">Environment (KEY=value per line)</label>
            <textarea rows={3} value={form.env} onChange={(e) => setForm({ ...form, env: e.target.value })} className={inputCls} />
          </div>
          <div className="space-y-3">
            <div>
              <label className="text-[11px] text-gray-400 block mb-1">Command override (optional)</label>
              <input value={form.command} onChange={(e) => setForm({ ...form, command: e.target.value })} className={inputCls} />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="text-[11px] text-gray-400 block mb-1">Min RAM (MB)</label>
                <input
                  type="number"
                  value={form.min_ram_mb}
                  onChange={(e) => setForm({ ...form, min_ram_mb: parseInt(e.target.value, 10) || 0 })}
                  className={inputCls}
                />
              </div>
              <div>
                <label className="text-[11px] text-gray-400 block mb-1">Min CPU cores</label>
                <input
                  type="number"
                  step="0.25"
                  value={form.min_cpu_cores}
                  onChange={(e) => setForm({ ...form, min_cpu_cores: parseFloat(e.target.value) || 0 })}
                  className={inputCls}
                />
              </div>
            </div>
          </div>
          <div>
            <label className="text-[11px] text-gray-400 block mb-1">GPU acceleration</label>
            <select value={form.gpu} onChange={(e) => setForm({ ...form, gpu: e.target.value as any })} className={inputCls}>
              <option value="none">None</option>
              <option value="nvidia">NVIDIA (CUDA)</option>
              <option value="intel_quicksync">Intel QuickSync</option>
              <option value="amd">AMD</option>
              <option value="any">Any GPU</option>
            </select>
          </div>
          <div className="flex flex-col justify-end space-y-2 text-xs text-gray-300">
            <label className="flex items-center space-x-2">
              <input
                type="checkbox"
                checked={form.requires_gpu}
                disabled={form.gpu === 'none'}
                onChange={(e) => setForm({ ...form, requires_gpu: e.target.checked })}
              />
              <span>GPU is required (won't run on CPU)</span>
            </label>
            <label className="flex items-center space-x-2">
              <input type="checkbox" checked={form.always_on} onChange={(e) => setForm({ ...form, always_on: e.target.checked })} />
              <span>Needs an always-on host</span>
            </label>
          </div>
        </div>

        <div className="pt-3 flex justify-end space-x-3 border-t border-dark-700">
          <button type="button" onClick={onClose} className="px-4 py-2 bg-dark-700 hover:bg-dark-600 rounded-lg text-xs font-semibold text-gray-300">
            Cancel
          </button>
          <button
            type="submit"
            disabled={saving}
            className="px-5 py-2 bg-gradient-to-r from-cyan-600 to-emerald-600 text-white rounded-lg text-xs font-semibold disabled:opacity-50"
          >
            {saving ? 'Saving...' : 'Add to catalog'}
          </button>
        </div>
      </form>
    </div>
  );
};
