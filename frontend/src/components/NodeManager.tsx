import React, { useState } from 'react';
import {
  HardDrive,
  Plus,
  Terminal,
  Trash2,
  Edit2,
  CheckCircle2,
  XCircle,
  RefreshCw,
  Server,
  Box,
  Cpu,
  Zap,
  Activity
} from 'lucide-react';
import { Node, SSHTestResult } from '../types';
import { NodeModal } from './NodeModal';

interface NodeManagerProps {
  nodes: Node[];
  onSaveNode: (nodeData: any, existingId?: string) => Promise<void>;
  onDeleteNode: (nodeId: string) => Promise<void>;
  onTestSSH: (nodeId: string) => Promise<SSHTestResult>;
  onGetContainers: (nodeId: string) => Promise<{ containers: any[]; count: number }>;
}

export const NodeManager: React.FC<NodeManagerProps> = ({
  nodes,
  onSaveNode,
  onDeleteNode,
  onTestSSH,
  onGetContainers,
}) => {
  const [selectedNode, setSelectedNode] = useState<Node | null>(null);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<{ id: string; result: SSHTestResult } | null>(null);
  const [containersModal, setContainersModal] = useState<{ node: Node; containers: any[] } | null>(null);
  const [loadingContainers, setLoadingContainers] = useState(false);

  const handleTest = async (node: Node) => {
    setTestingId(node.id);
    setTestResult(null);
    try {
      const res = await onTestSSH(node.id);
      setTestResult({ id: node.id, result: res });
    } finally {
      setTestingId(null);
    }
  };

  const handleInspectContainers = async (node: Node) => {
    setLoadingContainers(true);
    try {
      const res = await onGetContainers(node.id);
      setContainersModal({ node, containers: res.containers });
    } finally {
      setLoadingContainers(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center space-x-2">
            <HardDrive className="w-5 h-5 text-cyan-400" />
            <span>Homelab Node Fleet Management</span>
          </h1>
          <p className="text-xs text-gray-400 mt-1">
            Manage your physical Linux hosts, Pop!_OS workstation, and Windows WSL instances.
          </p>
        </div>

        <button
          onClick={() => {
            setSelectedNode(null);
            setIsModalOpen(true);
          }}
          className="flex items-center space-x-2 px-4 py-2 bg-cyan-600 hover:bg-cyan-500 text-white rounded-xl text-sm font-semibold transition-all shadow-lg shadow-cyan-600/20"
        >
          <Plus className="w-4 h-4" />
          <span>Add Node</span>
        </button>
      </div>

      {/* SSH Diagnostics Banner */}
      {testResult && (
        <div
          className={`p-4 rounded-xl border flex items-start space-x-3 text-xs ${
            testResult.result.success
              ? 'bg-emerald-950/40 border-emerald-800 text-emerald-300'
              : 'bg-rose-950/40 border-rose-800 text-rose-300'
          }`}
        >
          {testResult.result.success ? (
            <CheckCircle2 className="w-5 h-5 text-emerald-400 flex-shrink-0" />
          ) : (
            <XCircle className="w-5 h-5 text-rose-400 flex-shrink-0" />
          )}
          <div className="space-y-1">
            <div className="font-semibold">{testResult.result.message}</div>
            {testResult.result.system_load && (
              <div className="font-mono text-gray-400">{testResult.result.system_load}</div>
            )}
          </div>
        </div>
      )}

      {/* Nodes List */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        {nodes.map((node) => (
          <div
            key={node.id}
            className="p-5 rounded-2xl bg-dark-800 border border-dark-700 hover:border-dark-600 transition-all flex flex-col justify-between"
          >
            <div>
              <div className="flex items-start justify-between">
                <div>
                  <h3 className="text-base font-bold text-white flex items-center space-x-2">
                    <span>{node.name}</span>
                    <span className="text-[10px] px-2 py-0.5 rounded bg-dark-900 border border-dark-700 text-cyan-400 uppercase font-mono">
                      {node.os_type}
                    </span>
                  </h3>
                  <div className="text-xs text-gray-400 font-mono mt-0.5">
                    {node.hostname}:{node.ssh_port} (via {node.ssh_user})
                  </div>
                </div>

                <span
                  className={`text-[10px] px-2.5 py-0.5 rounded-full font-mono uppercase border ${
                    node.status === 'online'
                      ? 'bg-emerald-950 text-emerald-400 border-emerald-800'
                      : node.status === 'offline'
                      ? 'bg-rose-950 text-rose-400 border-rose-800'
                      : 'bg-dark-700 text-gray-400 border-dark-600'
                  }`}
                >
                  {node.status}
                </span>
              </div>

              {node.notes && (
                <p className="text-xs text-gray-400 mt-3 p-2 rounded-lg bg-dark-900/60 border border-dark-700/60">
                  {node.notes}
                </p>
              )}

              {/* Hardware Grid */}
              <div className="mt-4 grid grid-cols-3 gap-2 text-xs">
                <div className="p-2.5 rounded-lg bg-dark-900 border border-dark-700">
                  <span className="text-gray-500 block text-[10px] uppercase">CPU Cores</span>
                  <span className="font-semibold text-gray-200">{node.cpu_cores} Cores</span>
                </div>
                <div className="p-2.5 rounded-lg bg-dark-900 border border-dark-700">
                  <span className="text-gray-500 block text-[10px] uppercase">Memory</span>
                  <span className="font-semibold text-gray-200">{node.ram_gb} GB</span>
                </div>
                <div className="p-2.5 rounded-lg bg-dark-900 border border-dark-700">
                  <span className="text-gray-500 block text-[10px] uppercase">Disk Space</span>
                  <span className="font-semibold text-gray-200">{node.disk_gb} GB</span>
                </div>
              </div>

              {/* GPU Badge */}
              <div className="mt-3 flex items-center justify-between text-xs px-3 py-2 rounded-lg bg-dark-900 border border-dark-700">
                <span className="text-gray-400 flex items-center space-x-1.5">
                  <Zap className="w-3.5 h-3.5 text-amber-400" />
                  <span>GPU Acceleration:</span>
                </span>
                <span className={`font-mono ${node.has_gpu ? 'text-amber-300 font-medium' : 'text-gray-500'}`}>
                  {node.has_gpu ? node.gpu_info : 'None'}
                </span>
              </div>
            </div>

            {/* Actions Bar */}
            <div className="mt-5 pt-4 border-t border-dark-700 flex items-center justify-between">
              <div className="flex items-center space-x-2">
                <button
                  onClick={() => handleTest(node)}
                  disabled={testingId === node.id}
                  className="flex items-center space-x-1.5 px-3 py-1.5 rounded-lg bg-dark-700 hover:bg-dark-600 text-xs font-semibold text-gray-200 transition-colors"
                >
                  <Terminal className={`w-3.5 h-3.5 ${testingId === node.id ? 'animate-spin' : ''}`} />
                  <span>{testingId === node.id ? 'Testing...' : 'Test SSH'}</span>
                </button>

                <button
                  onClick={() => handleInspectContainers(node)}
                  className="flex items-center space-x-1 px-3 py-1.5 rounded-lg bg-dark-700 hover:bg-dark-600 text-xs font-semibold text-gray-200 transition-colors"
                >
                  <Box className="w-3.5 h-3.5" />
                  <span>Containers</span>
                </button>
              </div>

              <div className="flex items-center space-x-2">
                <button
                  onClick={() => {
                    setSelectedNode(node);
                    setIsModalOpen(true);
                  }}
                  className="p-1.5 text-gray-400 hover:text-white rounded-lg hover:bg-dark-700 transition-colors"
                  title="Edit Node"
                >
                  <Edit2 className="w-4 h-4" />
                </button>

                <button
                  onClick={() => {
                    if (confirm(`Are you sure you want to delete ${node.name}?`)) {
                      onDeleteNode(node.id);
                    }
                  }}
                  className="p-1.5 text-rose-400 hover:text-rose-300 rounded-lg hover:bg-rose-950/40 transition-colors"
                  title="Delete Node"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* Node Modal */}
      <NodeModal
        isOpen={isModalOpen}
        node={selectedNode}
        onClose={() => setIsModalOpen(false)}
        onSave={async (data) => {
          await onSaveNode(data, selectedNode?.id);
          setIsModalOpen(false);
        }}
      />

      {/* Containers Modal */}
      {containersModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm">
          <div className="bg-dark-800 border border-dark-700 rounded-2xl max-w-2xl w-full p-6 shadow-2xl max-h-[80vh] flex flex-col">
            <div className="flex items-center justify-between pb-4 border-b border-dark-700">
              <div>
                <h3 className="text-lg font-bold text-white">
                  Live Containers on {containersModal.node.name}
                </h3>
                <span className="text-xs text-gray-400 font-mono">
                  {containersModal.containers.length} containers detected
                </span>
              </div>
              <button
                onClick={() => setContainersModal(null)}
                className="text-gray-400 hover:text-white text-sm px-3 py-1 rounded-lg bg-dark-700"
              >
                Close
              </button>
            </div>

            <div className="mt-4 flex-1 overflow-y-auto space-y-2">
              {containersModal.containers.length === 0 ? (
                <div className="p-8 text-center text-xs text-gray-500">
                  No Docker containers running or node unreachable.
                </div>
              ) : (
                containersModal.containers.map((c, i) => (
                  <div
                    key={i}
                    className="p-3 rounded-lg bg-dark-900 border border-dark-700 text-xs font-mono flex items-center justify-between"
                  >
                    <div>
                      <div className="font-semibold text-cyan-400">{c.Names || c.ID}</div>
                      <div className="text-[11px] text-gray-400">{c.Image}</div>
                    </div>
                    <span className="text-emerald-400 text-[10px] bg-emerald-950 px-2 py-0.5 rounded border border-emerald-800">
                      {c.Status || 'Up'}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
