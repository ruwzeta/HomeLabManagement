import React, { useState, useEffect } from 'react';
import { Sidebar } from './components/Sidebar';
import { TopologyView } from './components/TopologyView';
import { PlannerBoard } from './components/PlannerBoard';
import { NodeManager } from './components/NodeManager';
import { ServiceCatalog } from './components/ServiceCatalog';
import { ServicePacks } from './components/ServicePacks';
import { DeployManager } from './components/DeployManager';
import { ContainerManager } from './components/ContainerManager';
import { AILab } from './components/AILab';
import { Agents } from './components/Agents';
import { MLStudio } from './components/MLStudio';
import { DevServers } from './components/DevServers';
import { HomeAssistant } from './components/HomeAssistant';
import { Media } from './components/Media';
import { OsUpdates } from './components/OsUpdates';
import { Backups } from './components/Backups';
import { Analytics } from './components/Analytics';
import { DataHealth } from './components/DataHealth';
import { Logs } from './components/Logs';
import { Docs } from './components/Docs';
import { Files } from './components/Files';
import { ServiceHub } from './components/ServiceHub';
import { Access } from './components/Access';
import { Gpu } from './components/Gpu';
import { GamingBar } from './components/GamingBar';
import { useGaming } from './components/useGaming';
import { TokenPrompt } from './components/TokenPrompt';
import {
  Node,
  ServiceTemplate,
  ServiceAllocation,
  PlanValidation,
  AutoOptimizeResult,
  SSHTestResult
} from './types';
import { api, AuthRequiredError } from './api';
import { Loader2 } from 'lucide-react';

export type Tab = 'topology' | 'planner' | 'nodes' | 'containers' | 'gpu' | 'devservers' | 'updates' | 'ai' | 'agents' | 'ml' | 'homeassistant' | 'media' | 'catalog' | 'deploy' | 'analytics' | 'datahealth' | 'logs' | 'docs' | 'backups' | 'files' | 'services' | 'packs' | 'access';

export function App() {
  const [activeTab, setActiveTab] = useState<Tab>('topology');
  const [needsToken, setNeedsToken] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [containersNodeId, setContainersNodeId] = useState<string | undefined>();
  const [nodes, setNodes] = useState<Node[]>([]);
  const [catalog, setCatalog] = useState<ServiceTemplate[]>([]);
  const [allocations, setAllocations] = useState<ServiceAllocation[]>([]);
  const [validation, setValidation] = useState<PlanValidation | null>(null);
  const [optimization, setOptimization] = useState<AutoOptimizeResult | null>(null);
  const [isOptimizing, setIsOptimizing] = useState(false);
  const [deployTargetNodeId, setDeployTargetNodeId] = useState<string | undefined>();
  const [isLoading, setIsLoading] = useState(true);
  const [securityUpdates, setSecurityUpdates] = useState(0);
  const [openAlerts, setOpenAlerts] = useState(0);
  const [backupProblems, setBackupProblems] = useState(0);
  const [dataProblems, setDataProblems] = useState(0);
  const [serviceProblems, setServiceProblems] = useState(0);
  const [logsTarget, setLogsTarget] = useState<{ nodeId: string; container: string; key: number } | null>(null);

  const gaming = useGaming(!needsToken && !isLoading);

  useEffect(() => {
    const onAuthRequired = () => setNeedsToken(true);
    window.addEventListener('homeorch:auth-required', onAuthRequired);
    loadAllData();
    const pollAlerts = () =>
      api
        .getAlerts(100)
        .then((alerts) => setOpenAlerts(alerts.filter((a) => !a.resolved_at).length))
        .catch(() => undefined);
    const pollServices = () =>
      api
        .getServiceHub()
        .then((v) => setServiceProblems(v.items.filter((i) => i.health.status === 'down' || i.health.status === 'stopped').length))
        .catch(() => undefined);
    pollAlerts();
    pollServices();
    const serviceTimer = setInterval(pollServices, 60000);
    const alertTimer = setInterval(pollAlerts, 60000);
    return () => {
      window.removeEventListener('homeorch:auth-required', onAuthRequired);
      clearInterval(alertTimer);
      clearInterval(serviceTimer);
    };
  }, []);

  const loadAllData = async () => {
    setLoadError(null);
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
      setNeedsToken(false);
      api
        .getUpdatesOverview()
        .then((rows) => setSecurityUpdates(rows.reduce((sum, r) => sum + (r.eligible ? r.state.security_pending : 0), 0)))
        .catch(() => undefined);
      api
        .getBackups()
        .then((o) => setBackupProblems(o.jobs.filter((j) => j.last_status === 'error' || j.overdue).length))
        .catch(() => undefined);
    } catch (err: any) {
      if (!(err instanceof AuthRequiredError)) {
        console.error('Failed to load initial data:', err);
        setLoadError(err.message || 'Failed to reach the HomeOrch API');
      }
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
      const enabling = !existing.enabled;
      const updated = {
        ...existing,
        enabled: enabling,
        node_id: existing.node_id || (enabling && nodes.length === 1 ? nodes[0].id : null),
      };
      await handleUpdateAllocation(updated);
    } else {
      const newAlloc: ServiceAllocation = {
        service_id: serviceId,
        node_id: nodes.length === 1 ? nodes[0].id : null,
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
      setOptimization(await api.autoOptimize());
    } catch (err) {
      console.error('Auto-optimization failed:', err);
    } finally {
      setIsOptimizing(false);
    }
  };

  const handleApplyRecommendations = async () => {
    if (!optimization) return;
    try {
      await api.applyRecommendations(optimization.recommendations);
      setOptimization(null);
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

  const handleDiscover = async (nodeId: string) => {
    const res = await api.discoverNode(nodeId);
    await loadAllData();
    return res;
  };

  const handleOpenContainers = (nodeId: string) => {
    setContainersNodeId(nodeId);
    setActiveTab('containers');
  };

  const handleCreateCustomService = async (svc: Partial<ServiceTemplate>) => {
    await api.createCustomService(svc);
    await loadAllData();
  };

  const handleDeleteCustomService = async (serviceId: string) => {
    await api.deleteCustomService(serviceId);
    await loadAllData();
  };

  const handleNavigateDeploy = (nodeId: string) => {
    setDeployTargetNodeId(nodeId);
    setActiveTab('deploy');
  };

  const activeServicesCount = allocations.filter((a) => a.enabled).length;
  const onlineCount = nodes.filter((n) => n.status === 'online').length;
  const hasErrors = (validation?.errors?.length || 0) > 0;

  if (needsToken) {
    return <TokenPrompt onSubmit={async () => { setIsLoading(true); await loadAllData(); }} />;
  }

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
    <div className="min-h-screen bg-dark-900 text-gray-100 md:flex font-sans">
      <Sidebar
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        onlineCount={onlineCount}
        totalNodes={nodes.length}
        activeServicesCount={activeServicesCount}
        hasErrors={hasErrors}
        securityUpdates={securityUpdates}
        backupProblems={backupProblems}
        openAlerts={openAlerts}
        dataProblems={dataProblems}
        serviceProblems={serviceProblems}
      />

      <div className="flex-1 min-w-0 flex flex-col min-h-screen">
        <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-8">
          {loadError && (
            <div className="mb-6 p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-center justify-between">
              <span>Could not load data from the HomeOrch API: {loadError}</span>
              <button onClick={loadAllData} className="px-3 py-1 rounded-lg bg-dark-700 text-gray-200">
                Retry
              </button>
            </div>
          )}

          <GamingBar gaming={gaming} onOpenGpu={() => setActiveTab('gpu')} />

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
              optimization={optimization}
              onApplyRecommendations={handleApplyRecommendations}
              onDismissRecommendations={() => setOptimization(null)}
              isOptimizing={isOptimizing}
            />
          )}

          {activeTab === 'nodes' && (
            <NodeManager
              nodes={nodes}
              onSaveNode={handleSaveNode}
              onDeleteNode={handleDeleteNode}
              onTestSSH={handleTestSSH}
              onDiscover={handleDiscover}
              onOpenContainers={handleOpenContainers}
            />
          )}

          {activeTab === 'containers' && <ContainerManager nodes={nodes} initialNodeId={containersNodeId} />}

          {activeTab === 'gpu' && <Gpu gaming={gaming} />}

          {activeTab === 'devservers' && <DevServers />}

          {activeTab === 'updates' && <OsUpdates onSecurityCount={setSecurityUpdates} />}

          {activeTab === 'backups' && <Backups nodes={nodes} onProblemCount={setBackupProblems} />}

          {activeTab === 'files' && <Files nodes={nodes} />}

          {activeTab === 'ai' && <AILab nodes={nodes} onNavigateToPlanner={() => setActiveTab('planner')} />}

          {activeTab === 'agents' && <Agents nodes={nodes} onNavigateToDeploy={() => setActiveTab('deploy')} />}

          {activeTab === 'ml' && <MLStudio nodes={nodes} />}

          {activeTab === 'analytics' && (
            <Analytics
              nodes={nodes}
              onAlertCount={setOpenAlerts}
              onOpenLogs={(nodeId, container) => {
                setLogsTarget({ nodeId, container, key: Date.now() });
                setActiveTab('logs');
              }}
            />
          )}

          {activeTab === 'datahealth' && <DataHealth onProblemCount={setDataProblems} />}

          {activeTab === 'logs' && (
            <Logs
              key={logsTarget?.key ?? 0}
              nodes={nodes}
              initialNodeId={logsTarget?.nodeId}
              initialContainer={logsTarget?.container}
            />
          )}

          {activeTab === 'docs' && <Docs />}

          {activeTab === 'homeassistant' && <HomeAssistant nodes={nodes} />}

          {activeTab === 'media' && <Media />}

          {activeTab === 'services' && (
            <ServiceHub
              onProblemCount={setServiceProblems}
              onDataChanged={loadAllData}
              onOpenLogs={(nodeId, container) => {
                setLogsTarget({ nodeId, container, key: Date.now() });
                setActiveTab('logs');
              }}
            />
          )}

          {activeTab === 'packs' && (
            <ServicePacks
              nodes={nodes}
              catalog={catalog}
              allocations={allocations}
              onDataChanged={loadAllData}
              onNavigateDeploy={handleNavigateDeploy}
            />
          )}
          {activeTab === 'access' && <Access />}

          {activeTab === 'catalog' && (
            <ServiceCatalog
              catalog={catalog}
              allocations={allocations}
              onToggleService={handleToggleService}
              onCreateCustomService={handleCreateCustomService}
              onDeleteCustomService={handleDeleteCustomService}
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
          HomeOrch Homelab Orchestration Platform • Containers, local LLMs & GPU jobs across your fleet
        </footer>
      </div>
    </div>
  );
}

export default App;
