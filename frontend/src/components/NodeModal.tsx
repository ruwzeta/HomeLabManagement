import React, { useState } from 'react';
import { Node } from '../types';

interface NodeModalProps {
  node: Node | null;
  isOpen: boolean;
  onClose: () => void;
  onSave: (nodeData: any) => void;
}

export const NodeModal: React.FC<NodeModalProps> = ({
  node,
  isOpen,
  onClose,
  onSave,
}) => {
  if (!isOpen) return null;

  const [formData, setFormData] = useState({
    name: node?.name || '',
    hostname: node?.hostname || '192.168.1.',
    os_type: node?.os_type || 'ubuntu',
    cpu_cores: node?.cpu_cores || 4,
    ram_gb: node?.ram_gb || 16,
    disk_gb: node?.disk_gb || 500,
    has_gpu: node?.has_gpu || false,
    gpu_info: node?.gpu_info || 'None',
    ssh_user: node?.ssh_user || 'root',
    ssh_port: node?.ssh_port || 22,
    ssh_auth_type: node?.ssh_auth_type || 'key',
    ssh_key_path: node?.ssh_key_path || '~/.ssh/id_rsa',
    ssh_password: node?.ssh_password || '',
    deploy_dir: node?.deploy_dir || '/opt/homelab',
    is_portainer_server: node?.is_portainer_server || false,
    notes: node?.notes || '',
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    onSave(formData);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
      <div className="bg-dark-800 border border-dark-700 rounded-2xl max-w-2xl w-full p-6 shadow-2xl max-h-[90vh] overflow-y-auto">
        <h2 className="text-xl font-bold text-white mb-2">
          {node ? `Edit Node: ${node.name}` : 'Add New Homelab Node'}
        </h2>
        <p className="text-xs text-gray-400 mb-6">
          Configure physical server or WSL instance connection details and hardware specifications.
        </p>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="text-xs text-gray-300 font-medium block mb-1">Friendly Name</label>
              <input
                type="text"
                required
                value={formData.name}
                onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                placeholder="e.g. Ubuntu Server 01"
                className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-cyan-500"
              />
            </div>

            <div>
              <label className="text-xs text-gray-300 font-medium block mb-1">Operating System</label>
              <select
                value={formData.os_type}
                onChange={(e) => setFormData({ ...formData, os_type: e.target.value as any })}
                className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-cyan-500"
              >
                <option value="ubuntu">Ubuntu Linux</option>
                <option value="pop_os">Pop!_OS Linux</option>
                <option value="windows_wsl">Windows WSL2</option>
                <option value="debian">Debian</option>
                <option value="other">Other Linux</option>
              </select>
            </div>

            <div>
              <label className="text-xs text-gray-300 font-medium block mb-1">IP Address / Hostname</label>
              <input
                type="text"
                required
                value={formData.hostname}
                onChange={(e) => setFormData({ ...formData, hostname: e.target.value })}
                placeholder="192.168.1.100"
                className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-cyan-500"
              />
            </div>

            <div>
              <label className="text-xs text-gray-300 font-medium block mb-1">Deployment Path</label>
              <input
                type="text"
                required
                value={formData.deploy_dir}
                onChange={(e) => setFormData({ ...formData, deploy_dir: e.target.value })}
                placeholder="/opt/homelab"
                className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-cyan-500"
              />
            </div>
          </div>

          {/* SSH Configuration */}
          <div className="pt-2 border-t border-dark-700">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-cyan-400 mb-3">
              SSH Access Credentials
            </h4>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div>
                <label className="text-xs text-gray-300 font-medium block mb-1">SSH Username</label>
                <input
                  type="text"
                  required
                  value={formData.ssh_user}
                  onChange={(e) => setFormData({ ...formData, ssh_user: e.target.value })}
                  placeholder="homelab"
                  className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-cyan-500"
                />
              </div>

              <div>
                <label className="text-xs text-gray-300 font-medium block mb-1">SSH Port</label>
                <input
                  type="number"
                  required
                  value={formData.ssh_port}
                  onChange={(e) => setFormData({ ...formData, ssh_port: parseInt(e.target.value, 10) || 22 })}
                  className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-cyan-500"
                />
              </div>

              <div>
                <label className="text-xs text-gray-300 font-medium block mb-1">Auth Type</label>
                <select
                  value={formData.ssh_auth_type}
                  onChange={(e) => setFormData({ ...formData, ssh_auth_type: e.target.value as any })}
                  className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-cyan-500"
                >
                  <option value="key">SSH Private Key</option>
                  <option value="password">Password</option>
                </select>
              </div>

              {formData.ssh_auth_type === 'key' ? (
                <div className="md:col-span-3">
                  <label className="text-xs text-gray-300 font-medium block mb-1">SSH Key Path</label>
                  <input
                    type="text"
                    value={formData.ssh_key_path}
                    onChange={(e) => setFormData({ ...formData, ssh_key_path: e.target.value })}
                    placeholder="~/.ssh/id_rsa or C:\Users\user\.ssh\id_rsa"
                    className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-cyan-500"
                  />
                </div>
              ) : (
                <div className="md:col-span-3">
                  <label className="text-xs text-gray-300 font-medium block mb-1">SSH Password</label>
                  <input
                    type="password"
                    value={formData.ssh_password}
                    onChange={(e) => setFormData({ ...formData, ssh_password: e.target.value })}
                    placeholder="••••••••"
                    className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-cyan-500"
                  />
                </div>
              )}
            </div>
          </div>

          {/* Hardware Resources */}
          <div className="pt-2 border-t border-dark-700">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-cyan-400 mb-3">
              Hardware Specifications
            </h4>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div>
                <label className="text-xs text-gray-300 font-medium block mb-1">CPU Physical Cores</label>
                <input
                  type="number"
                  value={formData.cpu_cores}
                  onChange={(e) => setFormData({ ...formData, cpu_cores: parseInt(e.target.value, 10) || 1 })}
                  className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white font-mono"
                />
              </div>

              <div>
                <label className="text-xs text-gray-300 font-medium block mb-1">Total RAM (GB)</label>
                <input
                  type="number"
                  step="0.5"
                  value={formData.ram_gb}
                  onChange={(e) => setFormData({ ...formData, ram_gb: parseFloat(e.target.value) || 1 })}
                  className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white font-mono"
                />
              </div>

              <div>
                <label className="text-xs text-gray-300 font-medium block mb-1">Storage Array (GB)</label>
                <input
                  type="number"
                  value={formData.disk_gb}
                  onChange={(e) => setFormData({ ...formData, disk_gb: parseFloat(e.target.value) || 100 })}
                  className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white font-mono"
                />
              </div>

              <div className="md:col-span-3 flex items-center space-x-3 pt-1">
                <input
                  type="checkbox"
                  id="has_gpu"
                  checked={formData.has_gpu}
                  onChange={(e) => setFormData({ ...formData, has_gpu: e.target.checked })}
                  className="w-4 h-4 text-cyan-500 rounded bg-dark-900 border-dark-600"
                />
                <label htmlFor="has_gpu" className="text-sm font-medium text-white cursor-pointer">
                  Equipped with Dedicated GPU / Intel QuickSync
                </label>
              </div>

              {formData.has_gpu && (
                <div className="md:col-span-3">
                  <label className="text-xs text-gray-300 font-medium block mb-1">GPU Model / Acceleration</label>
                  <input
                    type="text"
                    value={formData.gpu_info}
                    onChange={(e) => setFormData({ ...formData, gpu_info: e.target.value })}
                    placeholder="e.g. NVIDIA GeForce RTX 4070 (CUDA 12.x) or Intel UHD 770 (QuickSync)"
                    className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-cyan-500"
                  />
                </div>
              )}

              <div className="md:col-span-3 flex items-center space-x-3 pt-1">
                <input
                  type="checkbox"
                  id="is_portainer"
                  checked={formData.is_portainer_server}
                  onChange={(e) => setFormData({ ...formData, is_portainer_server: e.target.checked })}
                  className="w-4 h-4 text-rose-500 rounded bg-dark-900 border-dark-600"
                />
                <label htmlFor="is_portainer" className="text-sm font-medium text-white cursor-pointer">
                  Designate as Central Portainer CE Server (Other nodes will run Portainer Agents)
                </label>
              </div>
            </div>
          </div>

          <div className="pt-4 flex justify-end space-x-3 border-t border-dark-700">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 bg-dark-700 hover:bg-dark-600 rounded-lg text-xs font-semibold text-gray-300 transition-colors"
            >
              Cancel
            </button>
            <button
              type="submit"
              className="px-5 py-2 bg-gradient-to-r from-cyan-600 to-emerald-600 hover:from-cyan-500 hover:to-emerald-500 text-white rounded-lg text-xs font-semibold shadow-md shadow-cyan-600/20 transition-all"
            >
              {node ? 'Save Changes' : 'Create Node'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
