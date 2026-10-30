import React from 'react';
import {
  Server,
  Cpu,
  Layers,
  Database,
  Tv,
  Sparkles,
  Search,
  Key,
  Shield,
  Activity,
  Zap,
  Terminal,
  ExternalLink,
  CheckCircle2,
  AlertCircle
} from 'lucide-react';
import { Node, ServiceTemplate, ServiceAllocation, PlanValidation } from '../types';

interface TopologyViewProps {
  nodes: Node[];
  catalog: ServiceTemplate[];
  allocations: ServiceAllocation[];
  validation: PlanValidation | null;
  onDeployNode: (nodeId: string) => void;
  onTestSSH: (nodeId: string) => void;
  onSelectNode: (node: Node) => void;
  onNavigateToPlanner: () => void;
}

export const TopologyView: React.FC<TopologyViewProps> = ({
  nodes,
  catalog,
  allocations,
  validation,
  onDeployNode,
  onTestSSH,
  onSelectNode,
  onNavigateToPlanner,
}) => {
  const catalogMap = new Map(catalog.map((s) => [s.id, s]));
  const nodeNames = new Map(nodes.map((n) => [n.id, n.name]));
  const activeAllocs = new Map(
    allocations.filter((a) => a.enabled && a.node_id && nodeNames.has(a.node_id)).map((a) => [a.service_id, a])
  );
  const serviceLinks = Array.from(activeAllocs.values()).flatMap((a) => {
    const svc = catalogMap.get(a.service_id);
    if (!svc) return [];
    return svc.dependencies.map((dep) => {
      const target = activeAllocs.get(dep);
      return {
        from: svc.id,
        to: dep,
        fromName: svc.name,
        toName: catalogMap.get(dep)?.name || dep,
        category: svc.category,
        fromNode: nodeNames.get(a.node_id!) || '',
        toNode: target ? nodeNames.get(target.node_id!) || '' : '',
        crossNode: !!target && target.node_id !== a.node_id,
        missing: !target,
      };
    });
  });

  const getServiceIcon = (category: string) => {
    switch (category) {
      case 'media':
        return <Tv className="w-3.5 h-3.5 text-cyan-400" />;
      case 'arr':
        return <Layers className="w-3.5 h-3.5 text-blue-400" />;
      case 'ai':
      case 'llm':
        return <Sparkles className="w-3.5 h-3.5 text-violet-400" />;
      case 'ml':
        return <Zap className="w-3.5 h-3.5 text-amber-400" />;
      case 'privacy':
        return <Search className="w-3.5 h-3.5 text-emerald-400" />;
      case 'database':
        return <Database className="w-3.5 h-3.5 text-amber-400" />;
      case 'management':
        return <Server className="w-3.5 h-3.5 text-rose-400" />;
      default:
        return <Activity className="w-3.5 h-3.5 text-gray-400" />;
    }
  };

  const getOsBadge = (os: string) => {
    switch (os) {
      case 'ubuntu':
        return (
          <span className="px-2 py-0.5 rounded text-xs font-semibold bg-orange-950 text-orange-400 border border-orange-800">
            Ubuntu
          </span>
        );
      case 'pop_os':
        return (
          <span className="px-2 py-0.5 rounded text-xs font-semibold bg-teal-950 text-teal-400 border border-teal-800">
            Pop!_OS
          </span>
        );
      case 'windows_wsl':
        return (
          <span className="px-2 py-0.5 rounded text-xs font-semibold bg-blue-950 text-blue-400 border border-blue-800">
            Windows WSL2
          </span>
        );
      case 'windows':
        return (
          <span className="px-2 py-0.5 rounded text-xs font-semibold bg-blue-950 text-blue-400 border border-blue-800">
            Windows
          </span>
        );
      default:
        return (
          <span className="px-2 py-0.5 rounded text-xs font-semibold bg-gray-800 text-gray-300">
            {os}
          </span>
        );
    }
  };

  return (
    <div className="space-y-8">
      {/* Topology Header */}
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-white flex items-center space-x-2">
            <span>Homelab Fleet Topology</span>
            <span className="text-xs px-2.5 py-1 rounded-full bg-cyan-950 text-cyan-400 border border-cyan-800 font-mono">
              {nodes.length} Nodes Configured
            </span>
          </h1>
          <p className="text-sm text-gray-400 mt-1">
            Your servers, GPU workstations and WSL hosts with planned resource budgets and cross-node service routes.
          </p>
        </div>

        <button
          onClick={onNavigateToPlanner}
          className="flex items-center space-x-2 px-4 py-2 bg-dark-700 hover:bg-dark-600 text-cyan-400 rounded-lg border border-dark-600 text-sm font-medium transition-colors"
        >
          <Zap className="w-4 h-4 text-cyan-400" />
          <span>Launch Placement Optimizer</span>
        </button>
      </div>

      {/* Service links derived from the current plan */}
      <div className="p-5 rounded-2xl bg-dark-800/80 border border-dark-700 relative overflow-hidden">
        <div className="text-xs font-semibold uppercase tracking-wider text-gray-400 mb-4 flex items-center justify-between">
          <span>Service Dependencies & Cross-Node Routes</span>
          <span className="text-cyan-400 font-normal normal-case">Auto-linked by HomeOrch at deploy time</span>
        </div>
        {serviceLinks.length === 0 ? (
          <p className="text-xs text-gray-500">
            No linked services placed yet. Enable services in the planner (e.g. Ollama + Open WebUI, or LightRAG + PostgreSQL)
            and HomeOrch wires their addresses together automatically.
          </p>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
            {serviceLinks.map((l) => (
              <div
                key={`${l.from}-${l.to}`}
                className={`p-3 rounded-xl bg-dark-900 border text-xs ${
                  l.missing ? 'border-rose-800/70' : l.crossNode ? 'border-violet-800/60' : 'border-dark-700/80'
                }`}
              >
                <div className="flex items-center space-x-2 font-semibold text-gray-200">
                  {getServiceIcon(l.category)}
                  <span>{l.fromName}</span>
                  <span className="text-gray-500">➔</span>
                  <span>{l.toName}</span>
                </div>
                <div className="mt-1 font-mono text-[11px] text-gray-400">
                  {l.missing
                    ? 'dependency not deployed'
                    : l.crossNode
                    ? `${l.fromNode} ➔ ${l.toNode} (over LAN)`
                    : `same node: ${l.fromNode} (compose network)`}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Nodes Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {nodes.map((node) => {
          const usage = validation?.node_usage[node.id];
          const nodeAllocs = allocations.filter((a) => a.node_id === node.id && a.enabled);
          const ramUsagePct = usage ? usage.ram_usage_percent : 0;
          const cpuUsagePct = usage ? usage.cpu_usage_percent : 0;

          return (
            <div
              key={node.id}
              className="p-6 rounded-2xl bg-dark-800 border border-dark-700 hover:border-dark-600 transition-all shadow-lg flex flex-col justify-between"
            >
              <div>
                {/* Node Top Card */}
                <div className="flex items-start justify-between">
                  <div className="space-y-1">
                    <div className="flex items-center space-x-2">
                      <h2 className="text-lg font-bold text-white">{node.name}</h2>
                      {getOsBadge(node.os_type)}
                    </div>
                    <div className="flex items-center space-x-3 text-xs text-gray-400 font-mono">
                      <span>
                        {node.connection_type === 'local' ? `${node.hostname} (local)` : `${node.hostname}:${node.ssh_port}`}
                      </span>
                      {node.connection_type !== 'local' && (
                        <>
                          <span>•</span>
                          <span>User: {node.ssh_user}</span>
                        </>
                      )}
                      <span>•</span>
                      <span className="text-gray-300">{node.deploy_dir}</span>
                    </div>
                  </div>

                  <div className="flex items-center space-x-2">
                    <span
                      className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium border ${
                        node.status === 'online'
                          ? 'bg-emerald-950 text-emerald-400 border-emerald-800'
                          : node.status === 'offline'
                          ? 'bg-rose-950 text-rose-400 border-rose-800'
                          : 'bg-dark-700 text-gray-400 border-dark-600'
                      }`}
                    >
                      {node.status === 'online' && <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 mr-1.5"></span>}
                      {node.status.toUpperCase()}
                    </span>
                  </div>
                </div>

                {/* Hardware Specs & Resource Gauges */}
                <div className="mt-5 grid grid-cols-2 gap-3 p-3.5 bg-dark-900/90 rounded-xl border border-dark-700">
                  {/* RAM Allocation */}
                  <div>
                    <div className="flex justify-between text-xs text-gray-400 mb-1">
                      <span>RAM Allocation</span>
                      <span className="font-semibold text-gray-200">
                        {usage ? (usage.allocated_ram_mb / 1024).toFixed(1) : 0} / {node.ram_gb} GB
                      </span>
                    </div>
                    <div className="w-full h-2 rounded-full bg-dark-700 overflow-hidden">
                      <div
                        className={`h-full transition-all duration-500 ${
                          ramUsagePct > 90
                            ? 'bg-rose-500'
                            : ramUsagePct > 70
                            ? 'bg-amber-500'
                            : 'bg-cyan-500'
                        }`}
                        style={{ width: `${Math.min(ramUsagePct, 100)}%` }}
                      />
                    </div>
                    <div className="text-[11px] text-gray-500 mt-1">{ramUsagePct}% committed</div>
                  </div>

                  {/* CPU Allocation */}
                  <div>
                    <div className="flex justify-between text-xs text-gray-400 mb-1">
                      <span>CPU Cores</span>
                      <span className="font-semibold text-gray-200">
                        {usage ? usage.allocated_cpu_cores.toFixed(1) : 0} / {node.cpu_cores} Cores
                      </span>
                    </div>
                    <div className="w-full h-2 rounded-full bg-dark-700 overflow-hidden">
                      <div
                        className="h-full bg-emerald-500 transition-all duration-500"
                        style={{ width: `${Math.min(cpuUsagePct, 100)}%` }}
                      />
                    </div>
                    <div className="text-[11px] text-gray-500 mt-1">{cpuUsagePct}% committed</div>
                  </div>

                  {/* GPU Info */}
                  <div className="col-span-2 pt-2 border-t border-dark-800 flex items-center justify-between text-xs">
                    <span className="text-gray-400 flex items-center space-x-1.5">
                      <Zap className="w-3.5 h-3.5 text-amber-400" />
                      <span>GPU Hardware:</span>
                    </span>
                    <span className={`font-medium ${node.has_gpu ? 'text-amber-300' : 'text-gray-500'}`}>
                      {node.has_gpu ? node.gpu_info : 'No dedicated GPU'}
                    </span>
                  </div>
                </div>

                {/* Allocated Services */}
                <div className="mt-5">
                  <div className="flex items-center justify-between text-xs font-semibold text-gray-400 mb-2.5">
                    <span>Assigned Services ({nodeAllocs.length})</span>
                    {node.is_portainer_server && (
                      <span className="text-rose-400 text-[11px] font-mono">Portainer CE Host</span>
                    )}
                  </div>

                  {nodeAllocs.length === 0 ? (
                    <div className="p-3 text-center rounded-lg bg-dark-900/50 border border-dashed border-dark-700 text-xs text-gray-500">
                      No services currently assigned to this node.
                    </div>
                  ) : (
                    <div className="flex flex-wrap gap-2">
                      {nodeAllocs.map((alloc) => {
                        const svc = catalogMap.get(alloc.service_id);
                        if (!svc) return null;
                        return (
                          <div
                            key={alloc.service_id}
                            className="flex items-center space-x-1.5 px-2.5 py-1.5 rounded-lg bg-dark-900 border border-dark-700 text-xs text-gray-200 hover:border-dark-600 transition-colors"
                          >
                            {getServiceIcon(svc.category)}
                            <span className="font-medium">{svc.name}</span>
                            {svc.default_ports[0] && (
                              <span className="text-[10px] font-mono text-gray-400 bg-dark-800 px-1.5 py-0.5 rounded">
                                :{alloc.port_overrides[svc.default_ports[0].container] || svc.default_ports[0].host}
                              </span>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              </div>

              {/* Node Card Actions */}
              <div className="mt-6 pt-4 border-t border-dark-700/80 flex items-center justify-between">
                <div className="flex items-center space-x-2">
                  <button
                    onClick={() => onTestSSH(node.id)}
                    className="flex items-center space-x-1 px-3 py-1.5 rounded-lg bg-dark-700 hover:bg-dark-600 text-gray-300 text-xs font-medium transition-colors"
                  >
                    <Terminal className="w-3.5 h-3.5" />
                    <span>Test SSH</span>
                  </button>

                  <button
                    onClick={() => onSelectNode(node)}
                    className="flex items-center space-x-1 px-3 py-1.5 rounded-lg bg-dark-700 hover:bg-dark-600 text-gray-300 text-xs font-medium transition-colors"
                  >
                    <span>Config</span>
                  </button>
                </div>

                <button
                  onClick={() => onDeployNode(node.id)}
                  className="flex items-center space-x-1.5 px-3.5 py-1.5 rounded-lg bg-emerald-600/20 hover:bg-emerald-600/30 text-emerald-400 border border-emerald-500/30 text-xs font-medium transition-colors"
                >
                  <ExternalLink className="w-3.5 h-3.5" />
                  <span>Preview & Deploy Stack</span>
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
