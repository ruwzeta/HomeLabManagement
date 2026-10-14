import React, { useState, useEffect, useRef } from 'react';
import {
  Rocket,
  Download,
  Terminal,
  Copy,
  Check,
  FileCode,
  Server,
  Play,
  RotateCcw,
  ExternalLink
} from 'lucide-react';
import { Node, StackPreview } from '../types';
import { api } from '../api';

interface DeployManagerProps {
  nodes: Node[];
  initialNodeId?: string;
}

export const DeployManager: React.FC<DeployManagerProps> = ({
  nodes,
  initialNodeId,
}) => {
  const [selectedNodeId, setSelectedNodeId] = useState<string>(
    initialNodeId || nodes[0]?.id || ''
  );
  const [preview, setPreview] = useState<StackPreview | null>(null);
  const [activeView, setActiveView] = useState<'compose' | 'env' | 'logs'>('compose');
  const [copied, setCopied] = useState(false);
  const [isDeploying, setIsDeploying] = useState(false);
  const [deployLogs, setDeployLogs] = useState<string>('');
  const logTerminalRef = useRef<HTMLPreElement>(null);

  const selectedNode = nodes.find((n) => n.id === selectedNodeId);

  useEffect(() => {
    if (selectedNodeId) {
      loadPreview(selectedNodeId);
    }
  }, [selectedNodeId]);

  useEffect(() => {
    if (logTerminalRef.current) {
      logTerminalRef.current.scrollTop = logTerminalRef.current.scrollHeight;
    }
  }, [deployLogs]);

  const loadPreview = async (nodeId: string) => {
    try {
      const data = await api.previewStack(nodeId);
      setPreview(data);
    } catch (err) {
      console.error('Failed to load stack preview', err);
    }
  };

  const handleCopy = () => {
    if (!preview) return;
    const content = activeView === 'compose' ? preview.compose_yaml : preview.env_content;
    navigator.clipboard.writeText(content);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleDeploySSH = async () => {
    if (!selectedNode) return;
    setIsDeploying(true);
    setActiveView('logs');
    setDeployLogs(`[CLIENT] Connecting to deployment stream for ${selectedNode.name}...\n`);

    try {
      const response = await fetch(`/api/deploy/execute/${selectedNode.id}/stream?pull=true`);
      if (!response.body) {
        setDeployLogs((prev) => prev + '[ERROR] No response body received from server.\n');
        setIsDeploying(false);
        return;
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        const chunk = decoder.decode(value, { stream: true });
        setDeployLogs((prev) => prev + chunk);
      }
    } catch (err: any) {
      setDeployLogs((prev) => prev + `\n[ERROR] Connection error: ${err.message}\n`);
    } finally {
      setIsDeploying(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center space-x-2">
            <Rocket className="w-5 h-5 text-emerald-400" />
            <span>Multi-Node Deployment & Stack Generator</span>
          </h1>
          <p className="text-xs text-gray-400 mt-1">
            Review auto-generated Docker Compose stacks, push via SSH, or export complete homelab bundles.
          </p>
        </div>

        <div className="flex items-center space-x-3">
          <a
            href={api.getExportAllUrl()}
            download="homelab-stacks.zip"
            className="flex items-center space-x-2 px-4 py-2 bg-dark-700 hover:bg-dark-600 text-gray-200 border border-dark-600 rounded-xl text-xs font-semibold transition-all shadow-md"
          >
            <Download className="w-4 h-4 text-cyan-400" />
            <span>Export All Stacks (.zip)</span>
          </a>
        </div>
      </div>

      {/* Node Selector Pills */}
      <div className="flex items-center space-x-2 border-b border-dark-700 pb-3 overflow-x-auto">
        {nodes.map((n) => (
          <button
            key={n.id}
            onClick={() => setSelectedNodeId(n.id)}
            className={`flex items-center space-x-2 px-3.5 py-2 rounded-xl text-xs font-semibold transition-all whitespace-nowrap ${
              selectedNodeId === n.id
                ? 'bg-emerald-500/20 text-emerald-400 border border-emerald-500/40 shadow-sm'
                : 'text-gray-400 hover:text-white hover:bg-dark-700'
            }`}
          >
            <Server className="w-3.5 h-3.5" />
            <span>{n.name}</span>
            <span className="text-[10px] font-mono text-gray-500 uppercase">({n.os_type})</span>
          </button>
        ))}
      </div>

      {/* Main Preview and Terminal Panel */}
      <div className="rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden shadow-2xl">
        {/* Top bar */}
        <div className="p-4 bg-dark-900/90 border-b border-dark-700 flex flex-col md:flex-row md:items-center md:justify-between gap-3">
          <div className="flex items-center space-x-2">
            <button
              onClick={() => setActiveView('compose')}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
                activeView === 'compose'
                  ? 'bg-dark-700 text-cyan-400'
                  : 'text-gray-400 hover:text-white'
              }`}
            >
              docker-compose.yml
            </button>
            <button
              onClick={() => setActiveView('env')}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
                activeView === 'env'
                  ? 'bg-dark-700 text-cyan-400'
                  : 'text-gray-400 hover:text-white'
              }`}
            >
              .env config
            </button>
            <button
              onClick={() => setActiveView('logs')}
              className={`flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
                activeView === 'logs'
                  ? 'bg-emerald-950 text-emerald-400 border border-emerald-800'
                  : 'text-gray-400 hover:text-white'
              }`}
            >
              <Terminal className="w-3.5 h-3.5" />
              <span>SSH Live Terminal</span>
              {isDeploying && <span className="w-2 h-2 rounded-full bg-emerald-400 animate-ping ml-1" />}
            </button>
          </div>

          <div className="flex items-center space-x-3">
            {activeView !== 'logs' && (
              <button
                onClick={handleCopy}
                className="flex items-center space-x-1.5 px-3 py-1.5 bg-dark-700 hover:bg-dark-600 text-gray-200 rounded-lg text-xs font-medium transition-colors"
              >
                {copied ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
                <span>{copied ? 'Copied!' : 'Copy Code'}</span>
              </button>
            )}

            <button
              onClick={handleDeploySSH}
              disabled={isDeploying || !selectedNode}
              className="flex items-center space-x-2 px-4 py-1.5 bg-gradient-to-r from-emerald-600 to-teal-600 hover:from-emerald-500 hover:to-teal-500 text-white rounded-lg text-xs font-semibold shadow-md shadow-emerald-600/20 transition-all disabled:opacity-50"
            >
              <Play className={`w-3.5 h-3.5 ${isDeploying ? 'animate-spin' : ''}`} />
              <span>{isDeploying ? 'Deploying...' : `Deploy via SSH to ${selectedNode?.name}`}</span>
            </button>
          </div>
        </div>

        {/* Content Area */}
        <div className="p-4 bg-dark-900/60 font-mono text-xs overflow-x-auto min-h-[400px] max-h-[600px]">
          {activeView === 'compose' && (
            <pre className="text-gray-300 leading-relaxed">
              {preview?.compose_yaml || '# Generating compose stack...'}
            </pre>
          )}

          {activeView === 'env' && (
            <pre className="text-emerald-300 leading-relaxed">
              {preview?.env_content || '# Generating environment variables...'}
            </pre>
          )}

          {activeView === 'logs' && (
            <pre
              ref={logTerminalRef}
              className="text-gray-200 leading-relaxed overflow-y-auto max-h-[550px] whitespace-pre-wrap"
            >
              {deployLogs ||
                `[TERMINAL READY]\nClick "Deploy via SSH to ${selectedNode?.name}" above to initiate remote push, SFTP transfer, and docker compose orchestration.\n`}
            </pre>
          )}
        </div>

        {/* Target Info Footer */}
        <div className="px-4 py-2.5 bg-dark-900 border-t border-dark-700/80 text-[11px] text-gray-400 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 font-mono">
          <div>
            Target Node: <span className="text-white font-semibold">{selectedNode?.name}</span> ({selectedNode?.hostname})
          </div>
          <div>
            Remote Deploy Directory: <span className="text-cyan-400">{selectedNode?.deploy_dir}</span>
          </div>
        </div>
      </div>
    </div>
  );
};
