import React, { useState } from 'react';
import {
  Sparkles,
  AlertCircle,
  CheckCircle2,
  RefreshCw,
  Cpu,
  Layers,
  ArrowRight,
  Settings,
  HardDrive
} from 'lucide-react';
import { Node, ServiceTemplate, ServiceAllocation, PlanValidation, PlanRecommendation } from '../types';
import { ConflictAlerts } from './ConflictAlerts';
import { CATEGORY_LABELS } from '../categories';
import type { ServiceCategory } from '../types';

interface PlannerBoardProps {
  nodes: Node[];
  catalog: ServiceTemplate[];
  allocations: ServiceAllocation[];
  validation: PlanValidation | null;
  onUpdateAllocation: (alloc: ServiceAllocation) => void;
  onAutoOptimize: () => void;
  recommendations: PlanRecommendation[] | null;
  onApplyRecommendations: () => void;
  isOptimizing: boolean;
}

export const PlannerBoard: React.FC<PlannerBoardProps> = ({
  nodes,
  catalog,
  allocations,
  validation,
  onUpdateAllocation,
  onAutoOptimize,
  recommendations,
  onApplyRecommendations,
  isOptimizing,
}) => {
  const [selectedCategory, setSelectedCategory] = useState<string>('all');
  const [editingAlloc, setEditingAlloc] = useState<ServiceAllocation | null>(null);

  const present = new Set(catalog.map((s) => s.category));
  const categories = [
    { id: 'all', label: 'All Services' },
    ...(Object.keys(CATEGORY_LABELS) as ServiceCategory[])
      .filter((c) => present.has(c))
      .map((c) => ({ id: c, label: CATEGORY_LABELS[c] })),
  ];

  const filteredCatalog = catalog.filter((svc) => {
    if (selectedCategory === 'all') return true;
    return svc.category === selectedCategory;
  });

  const getAlloc = (serviceId: string): ServiceAllocation => {
    return (
      allocations.find((a) => a.service_id === serviceId) || {
        service_id: serviceId,
        node_id: null,
        enabled: false,
        port_overrides: {},
        env_overrides: {},
        volume_overrides: {},
      }
    );
  };

  const handleNodeChange = (serviceId: string, nodeId: string) => {
    const current = getAlloc(serviceId);
    onUpdateAllocation({
      ...current,
      node_id: nodeId || null,
      // Picking a node signals intent to run the service there.
      enabled: nodeId ? true : current.enabled,
    });
  };

  const handleToggleEnable = (serviceId: string) => {
    const current = getAlloc(serviceId);
    onUpdateAllocation({
      ...current,
      enabled: !current.enabled,
      // Enabling an unplaced service on a single-node setup places it there.
      node_id: current.node_id || (nodes.length === 1 ? nodes[0].id : null),
    });
  };

  const nodeMap = new Map(nodes.map((n) => [n.id, n]));

  return (
    <div className="space-y-6">
      {/* Header and Auto-Optimizer Bar */}
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4 p-5 rounded-2xl bg-gradient-to-r from-dark-800 to-dark-700/80 border border-dark-600">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center space-x-2">
            <Cpu className="w-5 h-5 text-cyan-400" />
            <span>Intelligent Homelab Placement Planner</span>
          </h1>
          <p className="text-xs text-gray-300 mt-1">
            Enable services and assign them to nodes. The engine detects port collisions, balances RAM/CPU quotas, matches GPUs and VRAM, and checks dependencies.
          </p>
        </div>

        <div className="flex items-center space-x-3">
          <button
            onClick={onAutoOptimize}
            disabled={isOptimizing}
            className="flex items-center space-x-2 px-4 py-2.5 bg-gradient-to-r from-cyan-600 to-emerald-600 hover:from-cyan-500 hover:to-emerald-500 text-white font-medium rounded-xl text-sm shadow-lg shadow-cyan-600/20 transition-all disabled:opacity-50"
          >
            <Sparkles className={`w-4 h-4 ${isOptimizing ? 'animate-spin' : ''}`} />
            <span>{isOptimizing ? 'Optimizing...' : 'Auto-Optimize Placement'}</span>
          </button>
        </div>
      </div>

      {/* Recommendations Modal/Banner if available */}
      {recommendations && recommendations.length > 0 && (
        <div className="p-5 rounded-2xl bg-cyan-950/40 border border-cyan-800/60 shadow-lg">
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center space-x-2">
              <Sparkles className="w-5 h-5 text-cyan-400" />
              <h2 className="text-base font-bold text-white">Recommended Optimal Placement Layout</h2>
            </div>
            <button
              onClick={onApplyRecommendations}
              className="px-4 py-1.5 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-xs font-semibold transition-colors"
            >
              Apply All Recommendations
            </button>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 max-h-60 overflow-y-auto pr-1">
            {recommendations.map((rec) => {
              const svc = catalog.find((s) => s.id === rec.service_id);
              const node = nodeMap.get(rec.recommended_node_id);
              return (
                <div key={rec.service_id} className="p-3 rounded-lg bg-dark-900/90 border border-cyan-900/50 text-xs">
                  <div className="flex items-center justify-between mb-1">
                    <span className="font-semibold text-cyan-300">{svc?.name || rec.service_id}</span>
                    <span className="px-2 py-0.5 rounded bg-dark-800 text-gray-200 font-mono">
                      ➔ {node?.name}
                    </span>
                  </div>
                  <p className="text-gray-400">{rec.reason}</p>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Validation & Conflict Alerts */}
      <ConflictAlerts validation={validation} />

      {/* Node Budget Summary Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {nodes.map((node) => {
          const usage = validation?.node_usage[node.id];
          const ramPct = usage ? usage.ram_usage_percent : 0;
          const cpuPct = usage ? usage.cpu_usage_percent : 0;

          return (
            <div key={node.id} className="p-4 rounded-xl bg-dark-800 border border-dark-700 space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-sm font-bold text-white truncate" title={node.name}>
                  {node.name}
                </span>
                <span className="text-[10px] px-1.5 py-0.5 rounded bg-dark-700 text-gray-300 uppercase font-mono">
                  {node.os_type}
                </span>
              </div>

              {/* RAM Meter */}
              <div>
                <div className="flex justify-between text-[11px] text-gray-400 mb-1">
                  <span>RAM ({usage ? (usage.allocated_ram_mb / 1024).toFixed(1) : 0} GB)</span>
                  <span className={ramPct > 90 ? 'text-rose-400 font-bold' : 'text-gray-300'}>
                    {ramPct}%
                  </span>
                </div>
                <div className="w-full h-1.5 rounded-full bg-dark-900 overflow-hidden">
                  <div
                    className={`h-full ${
                      ramPct > 90 ? 'bg-rose-500' : ramPct > 75 ? 'bg-amber-500' : 'bg-cyan-500'
                    }`}
                    style={{ width: `${Math.min(ramPct, 100)}%` }}
                  />
                </div>
              </div>

              {/* Service Count */}
              <div className="flex items-center justify-between text-xs text-gray-400 pt-1 border-t border-dark-700/60">
                <span>Allocated Services</span>
                <span className="font-semibold text-white">{usage?.services_count || 0}</span>
              </div>
            </div>
          );
        })}
      </div>

      {/* Category Tabs */}
      <div className="flex items-center space-x-2 border-b border-dark-700 pb-3 overflow-x-auto">
        {categories.map((c) => (
          <button
            key={c.id}
            onClick={() => setSelectedCategory(c.id)}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors whitespace-nowrap ${
              selectedCategory === c.id
                ? 'bg-cyan-500/20 text-cyan-400 border border-cyan-500/30'
                : 'text-gray-400 hover:text-gray-200 hover:bg-dark-700'
            }`}
          >
            {c.label}
          </button>
        ))}
      </div>

      {/* Service Allocation Table */}
      <div className="rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm text-gray-300">
            <thead className="text-xs uppercase bg-dark-900/80 text-gray-400 border-b border-dark-700 font-mono">
              <tr>
                <th className="px-5 py-3.5">Service</th>
                <th className="px-5 py-3.5">Target Host Node</th>
                <th className="px-5 py-3.5">Default Ports</th>
                <th className="px-5 py-3.5">Min Hardware</th>
                <th className="px-5 py-3.5">Status</th>
                <th className="px-5 py-3.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-dark-700">
              {filteredCatalog.map((svc) => {
                const alloc = getAlloc(svc.id);
                const assignedNode = nodeMap.get(alloc.node_id || '');
                const hasPortConflict = validation?.port_conflicts.some(
                  (c) => c.service1 === svc.name || c.service2 === svc.name
                );

                return (
                  <tr
                    key={svc.id}
                    className={`hover:bg-dark-700/50 transition-colors ${
                      !alloc.enabled ? 'opacity-40 bg-dark-900/30' : ''
                    } ${hasPortConflict ? 'bg-rose-950/20' : ''}`}
                  >
                    {/* Service Info */}
                    <td className="px-5 py-4">
                      <div className="font-semibold text-white flex items-center space-x-2">
                        <span>{svc.name}</span>
                        {hasPortConflict && (
                          <span
                            className="text-rose-400 flex items-center"
                            title="Port collision detected on assigned node"
                          >
                            <AlertCircle className="w-4 h-4" />
                          </span>
                        )}
                      </div>
                      <div className="text-xs text-gray-400 truncate max-w-xs">{svc.description}</div>
                    </td>

                    {/* Target Node Dropdown */}
                    <td className="px-5 py-4">
                      <select
                        value={alloc.node_id || ''}
                        onChange={(e) => handleNodeChange(svc.id, e.target.value)}
                        className="bg-dark-900 border border-dark-600 rounded-lg px-3 py-1.5 text-xs text-white focus:outline-none focus:border-cyan-500 font-medium max-w-[240px]"
                      >
                        <option value="">— Unassigned —</option>
                        {nodes.map((n) => (
                          <option key={n.id} value={n.id}>
                            {n.name} ({n.os_type})
                          </option>
                        ))}
                      </select>
                    </td>

                    {/* Ports */}
                    <td className="px-5 py-4 font-mono text-xs text-cyan-400">
                      {svc.default_ports.map((p) => {
                        const effective = alloc.port_overrides[p.container] || p.host;
                        return (
                          <span key={p.container} className="mr-2 px-1.5 py-0.5 rounded bg-dark-900 border border-dark-700">
                            {effective}:{p.container}
                          </span>
                        );
                      })}
                    </td>

                    {/* Hardware Needs */}
                    <td className="px-5 py-4 text-xs">
                      <div className="flex items-center space-x-2">
                        <span className="px-2 py-0.5 rounded bg-dark-900 text-gray-300 font-mono">
                          {svc.min_ram_mb} MB RAM
                        </span>
                        {svc.preferred_gpu_type !== 'none' && (
                          <span className="px-2 py-0.5 rounded bg-amber-950 text-amber-400 border border-amber-800 text-[10px]">
                            GPU{svc.requires_gpu ? ' required' : ''}: {svc.preferred_gpu_type}
                          </span>
                        )}
                      </div>
                    </td>

                    {/* Enable / Disable */}
                    <td className="px-5 py-4">
                      <button
                        onClick={() => handleToggleEnable(svc.id)}
                        className={`text-xs px-2.5 py-1 rounded-full font-medium transition-colors ${
                          alloc.enabled
                            ? 'bg-emerald-950 text-emerald-400 border border-emerald-800'
                            : 'bg-dark-700 text-gray-400 border border-dark-600'
                        }`}
                      >
                        {alloc.enabled ? 'Active' : 'Disabled'}
                      </button>
                    </td>

                    {/* Quick Config Modal Trigger */}
                    <td className="px-5 py-4 text-right">
                      <button
                        onClick={() => setEditingAlloc(alloc)}
                        className="p-1.5 text-gray-400 hover:text-white rounded-lg hover:bg-dark-700 transition-colors"
                        title="Configure Ports and Volumes"
                      >
                        <Settings className="w-4 h-4" />
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Port Override Config Modal */}
      {editingAlloc && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
          <div className="bg-dark-800 border border-dark-700 rounded-2xl max-w-md w-full p-6 shadow-2xl">
            <h3 className="text-lg font-bold text-white mb-2">
              Configure {catalog.find((s) => s.id === editingAlloc.service_id)?.name}
            </h3>
            <p className="text-xs text-gray-400 mb-4">
              Customize host port bindings and volume mounts for this container.
            </p>

            <div className="space-y-4">
              <div>
                <label className="text-xs text-gray-300 font-medium block mb-1">Assigned Target Node</label>
                <select
                  value={editingAlloc.node_id || ''}
                  onChange={(e) => setEditingAlloc({ ...editingAlloc, node_id: e.target.value || null })}
                  className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white"
                >
                  <option value="">— Unassigned —</option>
                  {nodes.map((n) => (
                    <option key={n.id} value={n.id}>
                      {n.name} ({n.os_type})
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="text-xs text-gray-300 font-medium block mb-1">
                  Custom Host Port Mapping (e.g. avoid port 80/8080 collision)
                </label>
                {catalog
                  .find((s) => s.id === editingAlloc.service_id)
                  ?.default_ports.map((p) => (
                    <div key={p.container} className="flex items-center space-x-2 text-xs mb-2">
                      <span className="text-gray-400 font-mono w-28">Container :{p.container} ➔</span>
                      <input
                        type="number"
                        defaultValue={editingAlloc.port_overrides[p.container] || p.host}
                        onChange={(e) => {
                          const val = parseInt(e.target.value, 10);
                          setEditingAlloc({
                            ...editingAlloc,
                            port_overrides: {
                              ...editingAlloc.port_overrides,
                              [p.container]: val || p.host,
                            },
                          });
                        }}
                        className="bg-dark-900 border border-dark-600 rounded px-2.5 py-1 text-white font-mono w-24 text-center"
                      />
                      <span className="text-gray-400 font-mono">/ {p.protocol}</span>
                    </div>
                  ))}
              </div>
            </div>

            <div className="mt-6 flex justify-end space-x-3">
              <button
                onClick={() => setEditingAlloc(null)}
                className="px-4 py-2 bg-dark-700 hover:bg-dark-600 rounded-lg text-xs font-semibold text-gray-300"
              >
                Cancel
              </button>
              <button
                onClick={() => {
                  onUpdateAllocation(editingAlloc);
                  setEditingAlloc(null);
                }}
                className="px-4 py-2 bg-cyan-600 hover:bg-cyan-500 rounded-lg text-xs font-semibold text-white"
              >
                Save Changes
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
