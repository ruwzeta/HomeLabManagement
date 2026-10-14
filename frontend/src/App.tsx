import React, { useState, useEffect } from 'react';
import { Navbar } from './components/Navbar';
import { TopologyView } from './components/TopologyView';
import { PlannerBoard } from './components/PlannerBoard';
import { NodeManager } from './components/NodeManager';
import { ServiceCatalog } from './components/ServiceCatalog';
import { DeployManager } from './components/DeployManager';
import {
  Node,
  ServiceTemplate,
  ServiceAllocation,
  PlanValidation,
  PlanRecommendation,
  SSHTestResult
} from './types';
import { api } from './api';
import { Loader2 } from 'lucide-react';

export function App() {
  const [activeTab, setActiveTab] = useState<'topology' | 'planner' | 'nodes' | 'catalog' | 'deploy'>('topology');
  const [nodes, setNodes] = useState<Node[]>([]);
  const [catalog, setCatalog] = useState<ServiceTemplate[]>([]);
  const [allocations, setAllocations] = useState<ServiceAllocation[]>([]);
  const [validation, setValidation] = useState<PlanValidation | null>(null);
  const [recommendations, setRecommendations] = useState<PlanRecommendation[] | null>(null);
  const [isOptimizing, setIsOptimizing] = useState(false);
  const [deployTargetNodeId, setDeployTargetNodeId] = useState<string | undefined>();
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    loadAllData();
  }, []);

  const loadAllData = async () => {
    try {
      const [fetchedNodes, fetchedCatalog, fetchedAllocs, fetchedValidation] = await Promise.all([
        api.getNodes(),
        api.getCatalog(),
        api.getAllocations(),
        api.validatePlan(),
      ]);
      setNodes(fetchedNodes);
      setCatalog(fetchedCatalog);
      setAllocations(fetchedAllocs);
      setValidation(fetchedValidation);
    } catch (err) {
      console.error('Failed to load initial data:', err);
    } finally {
      setIsLoading(false);
    }
  };

  const handleUpdateAllocation = async (alloc: ServiceAllocation) => {
    try {
      await api.saveAllocation(alloc);
      setAllocations((prev) =>
        prev.map((a) => (a.service_id === alloc.service_id ? alloc : a))
      );
      const updatedValidation = await api.validatePlan();
      setValidation(updatedValidation);
    } catch (err) {
      console.error('Failed to update allocation:', err);
    }
  };

  const handleToggleService = async (serviceId: string) => {
    const existing = allocations.find((a) => a.service_id === serviceId);
    if (existing) {
      const updated = { ...existing, enabled: !existing.enabled };
      await handleUpdateAllocation(updated);
    } else {
      const newAlloc: ServiceAllocation = {
        service_id: serviceId,
        node_id: nodes[0]?.id || null,
        enabled: true,
        port_overrides: {},
        env_overrides: {},
        volume_overrides: {},
      };
      await handleUpdateAllocation(newAlloc);
    }
  };

  const handleAutoOptimize = async () => {
    setIsOptimizing(true);
    try {
      const recs = await api.autoOptimize();
      setRecommendations(recs);
    } catch (err) {
      console.error('Auto-optimization failed:', err);
    } finally {
      setIsOptimizing(false);
    }
  };

  const handleApplyRecommendations = async () => {
    if (!recommendations) return;
    try {
      await api.applyRecommendations(recommendations);
      setRecommendations(null);
      await loadAllData();
    } catch (err) {
      console.error('Failed to apply recommendations:', err);
    }
  };

  const handleSaveNode = async (nodeData: any, existingId?: string) => {
    if (existingId) {
      await api.updateNode(existingId, nodeData);
    } else {
      await api.createNode(nodeData);
    }
    await loadAllData();
  };

  const handleDeleteNode = async (nodeId: string) => {
    await api.deleteNode(nodeId);
    await loadAllData();
  };

  const handleTestSSH = async (nodeId: string): Promise<SSHTestResult> => {
    const res = await api.testSSH(nodeId);
    const updatedNodes = await api.getNodes();
    setNodes(updatedNodes);
    return res;
  };

  const handleGetContainers = async (nodeId: string) => {
    return await api.getContainers(nodeId);
  };

  const handleNavigateDeploy = (nodeId: string) => {
    setDeployTargetNodeId(nodeId);
    setActiveTab('deploy');
  };

  const activeServicesCount = allocations.filter((a) => a.enabled).length;
  const onlineCount = nodes.filter((n) => n.status === 'online').length;
  const hasErrors = (validation?.errors?.length || 0) > 0;

  if (isLoading) {
    return (
      <div className="min-h-screen bg-dark-900 flex flex-col items-center justify-center text-cyan-400 space-y-4">
        <Loader2 className="w-10 h-10 animate-spin" />
        <span className="text-sm font-semibold tracking-wider uppercase text-gray-300">
          Loading HomeOrch Fleet Manager...
        </span>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-dark-900 text-gray-100 flex flex-col font-sans">
      <Navbar
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        onlineCount={onlineCount}
        totalNodes={nodes.length}
        activeServicesCount={activeServicesCount}
        hasErrors={hasErrors}
      />

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-8">
        {activeTab === 'topology' && (
          <TopologyView
            nodes={nodes}
            catalog={catalog}
            allocations={allocations}
            validation={validation}
            onDeployNode={handleNavigateDeploy}
            onTestSSH={handleTestSSH}
            onSelectNode={() => setActiveTab('nodes')}
            onNavigateToPlanner={() => setActiveTab('planner')}
          />
        )}

        {activeTab === 'planner' && (
          <PlannerBoard
            nodes={nodes}
            catalog={catalog}
            allocations={allocations}
            validation={validation}
            onUpdateAllocation={handleUpdateAllocation}
            onAutoOptimize={handleAutoOptimize}
            recommendations={recommendations}
            onApplyRecommendations={handleApplyRecommendations}
            isOptimizing={isOptimizing}
          />
        )}

        {activeTab === 'nodes' && (
          <NodeManager
            nodes={nodes}
            onSaveNode={handleSaveNode}
            onDeleteNode={handleDeleteNode}
            onTestSSH={handleTestSSH}
            onGetContainers={handleGetContainers}
          />
        )}

        {activeTab === 'catalog' && (
          <ServiceCatalog
            catalog={catalog}
            allocations={allocations}
            onToggleService={handleToggleService}
          />
        )}

        {activeTab === 'deploy' && (
          <DeployManager
            nodes={nodes}
            initialNodeId={deployTargetNodeId}
          />
        )}
      </main>

      <footer className="border-t border-dark-800 py-6 text-center text-xs text-gray-500">
        HomeOrch Homelab Orchestration Platform • Multi-Node (Ubuntu, Pop!_OS, Windows WSL)
      </footer>
    </div>
  );
}

export default App;
