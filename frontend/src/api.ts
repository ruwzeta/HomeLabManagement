import type {
  AccessConfig,
  AccessView,
  DnsPlan,
  ExposureReport,
  Node,
  ServiceTemplate,
  ServiceAllocation,
  PlanValidation,
  PlanRecommendation,
  AutoOptimizeResult,
  SSHTestResult,
  StackPreview,
  ContainerInfo,
  ContainerStats,
  DiscoveredFacts,
  HostMetrics,
  GamingNode,
  GamingState,
  GpuNode,
  QueueSettings,
  QueueView,
  QueueWhen,
  DeploymentLog,
  Job,
  JobCreate,
  LLMEndpoint,
  LLMModel,
  ExternalLLMEndpointInput,
  DevServersResponse,
  DevServerProfile,
  DevServerProfileInput,
  HomeAssistantConfig,
  HomeAssistantBackup,
  HomeAssistantBackupSchedule,
  HomeAssistantAutomationPreset,
  HomeAssistantStatus,
  HomeAssistantVmAction,
  HomeAssistantUsbDevice,
  HomeAssistantEntity,
  MediaConfig,
  MediaStatus,
  MediaRequest,
  MediaRequestFilter,
  MediaUser,
  NodeUpdateOverview,
  NodeUpdateState,
  UpdatePolicy,
  UpdateRun,
  StartedUpdateRun,
  MLDataset,
  MLDatasetInput,
  MLPlan,
  MLPlanInput,
  MLPlanCheck,
  MLRun,
  MLRunInput,
  MLArtifact,
  MetricRange,
  NodeMetricSeries,
  ContainerMetricSeries,
  InsightsSummary,
  DataHealthOverview,
  DataHealthSettings,
  DataHealthTrends,
  Digest,
  HAEntityOption,
  SourceSeries,
  AlertSettings,
  AlertEvent,
  DocsOverview,
  DocFields,
  DocDeviceInput,
  DocPage,
  DocPageInput,
  BackupOverview,
  BackupTarget,
  BackupTargetInput,
  BackupJob,
  BackupJobInput,
  BackupRun,
  BackupSnapshot,
  RestoreRequest,
  StartedBackupRun,
  FileNodeInfo,
  FileListing,
  FilePreview,
  FileTransfer,
  FileTransferRequest,
  AgentInfo,
  AgentStatus,
  AgentDashboardLogin,
  CloudProvider,
  ServiceHubView,
  PackView,
  PackInstallRequest,
  PackInstallResult,
  WidgetValue,
  UnmanagedContainer,
  ComposeImportResult,
} from './types';

const API_BASE = '/api';
const TOKEN_KEY = 'homeorch_api_token';

export class AuthRequiredError extends Error {
  constructor() {
    super('API token required');
  }
}

export function getToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) || '';
  } catch {
    return '';
  }
}

export function setToken(token: string) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    // storage unavailable (private mode); token lasts for this page only
  }
}

/** fetch() with the API token attached and errors turned into exceptions. */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  const token = getToken();
  if (token) headers.set('Authorization', `Bearer ${token}`);
  if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');

  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (res.status === 401) {
    window.dispatchEvent(new Event('homeorch:auth-required'));
    throw new AuthRequiredError();
  }
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body?.detail) detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
    } catch {
      // non-JSON error body
    }
    throw new Error(detail);
  }
  return res;
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await apiFetch(path, init);
  return res.json();
}

/** Streams a plain-text response chunk by chunk (deploy logs, `docker logs -f`, model pulls). */
export async function streamText(
  path: string,
  onChunk: (chunk: string) => void,
  init: RequestInit = {},
  signal?: AbortSignal
): Promise<void> {
  const res = await apiFetch(path, { ...init, signal });
  if (!res.body) {
    onChunk(await res.text());
    return;
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    onChunk(decoder.decode(value, { stream: true }));
  }
}

const enc = encodeURIComponent;

export const api = {
  async health(): Promise<{ status: string; version: string; auth_required: boolean }> {
    const res = await fetch(`${API_BASE}/health`);
    return res.json();
  },

  // Nodes
  getNodes: () => json<Node[]>('/nodes'),
  createNode: (node: Partial<Node>) => json<Node>('/nodes', { method: 'POST', body: JSON.stringify(node) }),
  updateNode: (id: string, node: Partial<Node>) =>
    json<Node>(`/nodes/${enc(id)}`, { method: 'PUT', body: JSON.stringify(node) }),
  deleteNode: async (id: string) => {
    await apiFetch(`/nodes/${enc(id)}`, { method: 'DELETE' });
  },
  testSSH: (id: string) => json<SSHTestResult>(`/nodes/${enc(id)}/test-ssh`, { method: 'POST' }),
  discoverNode: (id: string) =>
    json<{ node: Node; facts: DiscoveredFacts }>(`/nodes/${enc(id)}/discover`, { method: 'POST' }),
  getNodeMetrics: (id: string) => json<HostMetrics>(`/nodes/${enc(id)}/metrics`),
  getFleetMetrics: () => json<HostMetrics[]>('/fleet/metrics'),

  // GPUs & Gaming mode
  getGpus: (retry = false) => json<GpuNode[]>(`/gpu${retry ? '?retry=true' : ''}`),
  getGaming: () => json<GamingNode[]>('/gpu/gaming'),
  gamingAction: (nodeId: string, action: 'start' | 'end' | 'dismiss') =>
    json<GamingState>(`/gpu/${enc(nodeId)}/gaming/${action}`, { method: 'POST' }),
  getGpuQueue: () => json<QueueView>('/gpu/queue'),
  setGpuQueueSettings: (value: QueueSettings) =>
    json<QueueSettings>('/gpu/queue/settings', { method: 'PUT', body: JSON.stringify(value) }),
  setQueueWhen: (jobId: string, when: QueueWhen) =>
    json<QueueView>(`/gpu/queue/${enc(jobId)}/when`, { method: 'POST', body: JSON.stringify({ when }) }),

  // Containers
  getContainers: (id: string, all = true) =>
    json<{ containers: ContainerInfo[]; count: number; running: number }>(`/nodes/${enc(id)}/containers?all=${all}`),
  containerAction: (nodeId: string, ref: string, action: string) =>
    json<{ message: string }>(`/nodes/${enc(nodeId)}/containers/${enc(ref)}/${enc(action)}`, { method: 'POST' }),
  removeContainer: async (nodeId: string, ref: string, force = false) => {
    await apiFetch(`/nodes/${enc(nodeId)}/containers/${enc(ref)}?force=${force}`, { method: 'DELETE' });
  },
  getContainerLogs: async (nodeId: string, ref: string, tail = 300) =>
    (await apiFetch(`/nodes/${enc(nodeId)}/containers/${enc(ref)}/logs?tail=${tail}`)).text(),
  followContainerLogsPath: (nodeId: string, ref: string, tail = 300) =>
    `/nodes/${enc(nodeId)}/containers/${enc(ref)}/logs?tail=${tail}&follow=true`,
  getContainerStats: (nodeId: string) => json<ContainerStats[]>(`/nodes/${enc(nodeId)}/stats`),

  // Services & Allocations
  getCatalog: () => json<ServiceTemplate[]>('/services'),
  createCustomService: (svc: Partial<ServiceTemplate>) =>
    json<ServiceTemplate>('/services/custom', { method: 'POST', body: JSON.stringify(svc) }),
  deleteCustomService: async (id: string) => {
    await apiFetch(`/services/custom/${enc(id)}`, { method: 'DELETE' });
  },
  getAllocations: () => json<ServiceAllocation[]>('/services/allocations'),
  saveAllocation: (alloc: ServiceAllocation) =>
    json<ServiceAllocation>('/services/allocations', { method: 'POST', body: JSON.stringify(alloc) }),
  saveAllocationsBatch: async (allocations: ServiceAllocation[]) => {
    await apiFetch('/services/allocations/batch', { method: 'POST', body: JSON.stringify(allocations) });
  },

  // Service packs
  getPacks: () => json<PackView[]>('/packs'),
  installPack: (id: string, body: PackInstallRequest) =>
    json<PackInstallResult>(`/packs/${enc(id)}/install`, { method: 'POST', body: JSON.stringify(body) }),
  removePack: (id: string) => json<PackView>(`/packs/${enc(id)}/remove`, { method: 'POST' }),

  // Planner
  validatePlan: () => json<PlanValidation>('/planner/validate'),
  autoOptimize: () => json<AutoOptimizeResult>('/planner/auto-optimize', { method: 'POST' }),
  applyRecommendations: async (recommendations: PlanRecommendation[]) => {
    await apiFetch('/planner/apply-recommendations', { method: 'POST', body: JSON.stringify(recommendations) });
  },

  // Deployment
  previewStack: (nodeId: string) => json<StackPreview>(`/deploy/preview/${enc(nodeId)}`),
  deployStreamPath: (nodeId: string, pull = true) => `/deploy/execute/${enc(nodeId)}/stream?pull=${pull}`,
  stopStreamPath: (nodeId: string) => `/deploy/stop/${enc(nodeId)}/stream`,
  getDeployHistory: (nodeId?: string) =>
    json<DeploymentLog[]>(`/deploy/history${nodeId ? `?node_id=${enc(nodeId)}` : ''}`),
  getExportAllUrl(): string {
    const token = getToken();
    return `${API_BASE}/deploy/export-all${token ? `?token=${enc(token)}` : ''}`;
  },

  // Jobs
  getJobs: () => json<Job[]>('/jobs'),
  createJob: (job: JobCreate) => json<Job>('/jobs', { method: 'POST', body: JSON.stringify(job) }),
  cancelJob: (id: string) => json<Job>(`/jobs/${enc(id)}/cancel`, { method: 'POST' }),
  deleteJob: async (id: string) => {
    await apiFetch(`/jobs/${enc(id)}`, { method: 'DELETE' });
  },
  getJobLogs: async (id: string, tail = 500) => (await apiFetch(`/jobs/${enc(id)}/logs?tail=${tail}`)).text(),
  followJobLogsPath: (id: string, tail = 500) => `/jobs/${enc(id)}/logs?tail=${tail}&follow=true`,

  // ML Studio
  getMLDatasets: () => json<MLDataset[]>('/ml/datasets'),
  createMLDataset: (d: MLDatasetInput) => json<MLDataset>('/ml/datasets', { method: 'POST', body: JSON.stringify(d) }),
  updateMLDataset: (id: string, d: MLDatasetInput) =>
    json<MLDataset>(`/ml/datasets/${enc(id)}`, { method: 'PUT', body: JSON.stringify(d) }),
  deleteMLDataset: async (id: string) => {
    await apiFetch(`/ml/datasets/${enc(id)}`, { method: 'DELETE' });
  },
  inspectMLDataset: (id: string) => json<MLDataset>(`/ml/datasets/${enc(id)}/inspect`, { method: 'POST' }),
  getMLPlans: () => json<MLPlan[]>('/ml/plans'),
  createMLPlan: (p: MLPlanInput) => json<MLPlan>('/ml/plans', { method: 'POST', body: JSON.stringify(p) }),
  updateMLPlan: (id: string, p: MLPlanInput) => json<MLPlan>(`/ml/plans/${enc(id)}`, { method: 'PUT', body: JSON.stringify(p) }),
  deleteMLPlan: async (id: string) => {
    await apiFetch(`/ml/plans/${enc(id)}`, { method: 'DELETE' });
  },
  checkMLPlan: (p: MLPlanInput, signal?: AbortSignal) =>
    json<MLPlanCheck>('/ml/plans/check', { method: 'POST', body: JSON.stringify(p), signal }),
  getMLRuns: (refresh = true) => json<MLRun[]>(`/ml/runs?refresh=${refresh}`),
  getMLRun: (id: string) => json<MLRun>(`/ml/runs/${enc(id)}`),
  createMLRun: (r: MLRunInput) => json<MLRun>('/ml/runs', { method: 'POST', body: JSON.stringify(r) }),
  cancelMLRun: (id: string) => json<MLRun>(`/ml/runs/${enc(id)}/cancel`, { method: 'POST' }),
  resumeMLRun: (id: string) => json<MLRun>(`/ml/runs/${enc(id)}/resume`, { method: 'POST' }),
  deleteMLRun: async (id: string, deleteFiles: boolean) => {
    await apiFetch(`/ml/runs/${enc(id)}?delete_files=${deleteFiles}`, { method: 'DELETE' });
  },
  getMLRunLogs: async (id: string, tail = 500) => (await apiFetch(`/ml/runs/${enc(id)}/logs?tail=${tail}`)).text(),
  followMLRunLogsPath: (id: string, tail = 300) => `/ml/runs/${enc(id)}/logs?tail=${tail}&follow=true`,
  getMLArtifacts: (id: string) => json<MLArtifact[]>(`/ml/runs/${enc(id)}/artifacts`),
  mlFileUrl(id: string, path: string, download = false): string {
    const token = getToken();
    const query = [download ? 'download=true' : '', token ? `token=${enc(token)}` : ''].filter(Boolean).join('&');
    return `${API_BASE}/ml/runs/${enc(id)}/files/${path.split('/').map(enc).join('/')}${query ? `?${query}` : ''}`;
  },

  // Dev servers on the host machine (proxied to host-agent/agent.py)
  getDevServers: (all = false) => json<DevServersResponse>(`/devservers?all=${all}`),
  devServerAction: (pid: number, action: 'stop' | 'restart') =>
    json<{ message: string; pid?: number }>(`/devservers/servers/${pid}/${action}`, { method: 'POST' }),
  getDevServerLogs: async (pid: number, tail = 400) =>
    (await apiFetch(`/devservers/servers/${pid}/logs?tail=${tail}`)).text(),
  createDevProfile: (p: DevServerProfileInput) =>
    json<DevServerProfile>('/devservers/profiles', { method: 'POST', body: JSON.stringify(p) }),
  updateDevProfile: (id: string, p: DevServerProfileInput) =>
    json<DevServerProfile>(`/devservers/profiles/${enc(id)}`, { method: 'PUT', body: JSON.stringify(p) }),
  deleteDevProfile: async (id: string) => {
    await apiFetch(`/devservers/profiles/${enc(id)}`, { method: 'DELETE' });
  },
  devProfileAction: (id: string, action: 'start' | 'stop') =>
    json<{ message: string; pid?: number }>(`/devservers/profiles/${enc(id)}/${action}`, { method: 'POST' }),
  getDevProfileLogs: async (id: string, tail = 400) =>
    (await apiFetch(`/devservers/profiles/${enc(id)}/logs?tail=${tail}`)).text(),

  // Local LLMs
  getLLMEndpoints: () => json<LLMEndpoint[]>('/llm/endpoints'),
  getLLMModels: (serviceId: string) => json<LLMModel[]>(`/llm/${enc(serviceId)}/models`),
  getLLMRunning: (serviceId: string) => json<any[]>(`/llm/${enc(serviceId)}/running`),
  pullModelPath: (serviceId: string) => `/llm/${enc(serviceId)}/models/pull`,
  deleteLLMModel: async (serviceId: string, name: string) => {
    await apiFetch(`/llm/${enc(serviceId)}/models/${name.split('/').map(enc).join('/')}`, { method: 'DELETE' });
  },

  // OS package updates
  getUpdatesOverview: () => json<NodeUpdateOverview[]>('/updates'),
  checkAllUpdates: () => json<NodeUpdateOverview[]>('/updates/check-all', { method: 'POST' }),
  checkNodeUpdates: (nodeId: string) => json<NodeUpdateState>(`/updates/nodes/${enc(nodeId)}/check`, { method: 'POST' }),
  setUpdatePolicy: (nodeId: string, policy: UpdatePolicy) =>
    json<NodeUpdateState>(`/updates/nodes/${enc(nodeId)}/policy`, { method: 'PUT', body: JSON.stringify(policy) }),
  prepareNodeUpdates: (nodeId: string, sudoPassword: string) =>
    json<NodeUpdateState>(`/updates/nodes/${enc(nodeId)}/prepare`, {
      method: 'POST',
      body: JSON.stringify({ sudo_password: sudoPassword || null }),
    }),
  applyNodeUpdates: (nodeId: string, reboot: boolean) =>
    json<StartedUpdateRun>(`/updates/nodes/${enc(nodeId)}/apply?reboot=${reboot}`, { method: 'POST' }),
  rebootNode: (nodeId: string) => json<StartedUpdateRun>(`/updates/nodes/${enc(nodeId)}/reboot`, { method: 'POST' }),
  updateRunStreamPath: (runId: string) => `/updates/runs/${enc(runId)}/stream`,
  getUpdateHistory: (nodeId?: string, limit = 20) =>
    json<UpdateRun[]>(`/updates/history?limit=${limit}${nodeId ? `&node_id=${enc(nodeId)}` : ''}`),

  // Home Assistant OS VM
  getHomeAssistantConfig: () => json<HomeAssistantConfig>('/homeassistant/config'),
  saveHomeAssistantConfig: (cfg: HomeAssistantConfig) =>
    json<HomeAssistantConfig>('/homeassistant/config', { method: 'PUT', body: JSON.stringify(cfg) }),
  getHomeAssistantStatus: () => json<HomeAssistantStatus>('/homeassistant/status'),
  homeAssistantVmAction: (action: HomeAssistantVmAction) =>
    json<{ message: string }>(`/homeassistant/vm/${action}`, { method: 'POST' }),
  installHomeAssistantUpdate: (entityId: string) =>
    json<{ message: string }>(`/homeassistant/updates/${enc(entityId)}/install`, { method: 'POST' }),
  getHomeAssistantUsb: () => json<{ devices: HomeAssistantUsbDevice[] }>('/homeassistant/usb'),
  homeAssistantUsbAction: (usbId: string, action: 'attach' | 'detach') =>
    json<{ message: string }>(`/homeassistant/usb/${enc(usbId)}/${action}`, { method: 'POST' }),
  getHomeAssistantBackups: () => json<{ backups: HomeAssistantBackup[] }>('/homeassistant/backups'),
  createHomeAssistantBackup: (name = '') =>
    json<{ message: string }>('/homeassistant/backups', {
      method: 'POST',
      body: JSON.stringify(name ? { name } : {}),
    }),
  deleteHomeAssistantBackup: (slug: string) =>
    json<{ message: string }>(`/homeassistant/backups/${enc(slug)}`, { method: 'DELETE' }),
  pruneHomeAssistantBackups: (keepLast: number) =>
    json<{ deleted: string[]; kept: number; message: string }>('/homeassistant/backups/prune', {
      method: 'POST',
      body: JSON.stringify({ keep_last: keepLast }),
    }),
  saveHomeAssistantBackupSchedule: (schedule: HomeAssistantBackupSchedule) =>
    json<HomeAssistantConfig>('/homeassistant/backups/schedule', {
      method: 'PUT',
      body: JSON.stringify(schedule),
    }),
  homeAssistantBackupDownloadUrl(slug: string): string {
    const token = getToken();
    return `${API_BASE}/homeassistant/backups/${enc(slug)}/download${token ? `?token=${enc(token)}` : ''}`;
  },
  getHomeAssistantAutomationPresets: () =>
    json<{ presets: HomeAssistantAutomationPreset[] }>('/homeassistant/automations/presets'),
  installHomeAssistantAutomationPresets: (presetIds: string[] = []) =>
    json<{ installed: string[]; message: string }>('/homeassistant/automations/presets', {
      method: 'POST',
      body: JSON.stringify({ preset_ids: presetIds }),
    }),
  getHomeAssistantEntities: () => json<{ entities: HomeAssistantEntity[] }>('/homeassistant/entities'),
  callHomeAssistantService: (domain: string, service: string, data: Record<string, unknown>) =>
    json<{ message: string }>(`/homeassistant/services/${enc(domain)}/${enc(service)}`, { method: 'POST', body: JSON.stringify(data) }),
  setupHomeAssistantCast: (knownHosts: string[]) =>
    json<{ message: string }>('/homeassistant/cast/setup', { method: 'POST', body: JSON.stringify({ known_hosts: knownHosts }) }),
  setupHomeAssistantWeather: () => json<{ message: string }>('/homeassistant/weather/setup', { method: 'POST' }),

  // Service Hub: connectors, adopting containers, importing compose files
  getServiceHub: () => json<ServiceHubView>('/connectors'),
  checkServicesNow: () => json<ServiceHubView>('/connectors/check', { method: 'POST' }),
  getServiceWidgets: (id: string) => json<WidgetValue[]>(`/connectors/${enc(id)}/widgets`),
  runServiceAction: (id: string, actionId: string) =>
    json<{ message: string }>(`/connectors/${enc(id)}/actions/${enc(actionId)}`, { method: 'POST' }),
  saveServiceCredential: (id: string, value: string) =>
    json<{ message: string }>(`/connectors/${enc(id)}/credential`, { method: 'PUT', body: JSON.stringify({ value }) }),
  getUnmanagedContainers: () => json<{ containers: UnmanagedContainer[]; unreachable: string[] }>('/connectors/unmanaged'),
  adoptContainer: (body: { node_id: string; container: string; service_id?: string | null; new_id?: string | null }) =>
    json<{ service_id: string; message: string }>('/connectors/adopt', { method: 'POST', body: JSON.stringify(body) }),
  releaseService: (id: string) => json<{ message: string }>(`/connectors/${enc(id)}/release`, { method: 'POST' }),
  // Access: home names, DNS records, exposure audit
  getAccess: () => json<AccessView>('/access'),
  saveAccessConfig: (body: Partial<Omit<AccessConfig, 'managed_records' | 'applied_https'>>) =>
    json<AccessConfig>('/access/config', { method: 'PUT', body: JSON.stringify(body) }),
  applyAccess: () => json<{ message: string }>('/access/apply', { method: 'POST' }),
  accessRootCertUrl(): string {
    const token = getToken();
    return `${API_BASE}/access/root-certificate${token ? `?token=${enc(token)}` : ''}`;
  },
  getDnsPlan: () => json<DnsPlan>('/access/dns'),
  applyDns: () => json<DnsPlan>('/access/dns/apply', { method: 'POST' }),
  getExposure: () => json<ExposureReport | null>('/access/exposure'),
  runExposure: (routerCheck = true) =>
    json<ExposureReport>(`/access/exposure?router_check=${routerCheck}`, { method: 'POST' }),
  importCompose: (body: { yaml?: string; url?: string }) =>
    json<ComposeImportResult>('/services/import-compose', { method: 'POST', body: JSON.stringify(body) }),

  // Media: Jellyfin + Jellyseerr
  getMediaConfig: () => json<MediaConfig>('/media/config'),
  saveMediaConfig: (cfg: MediaConfig) => json<MediaConfig>('/media/config', { method: 'PUT', body: JSON.stringify(cfg) }),
  getMediaStatus: () => json<MediaStatus>('/media/status'),
  scanJellyfinLibrary: (libraryId?: string) =>
    json<{ message: string }>(`/media/jellyfin/scan${libraryId ? `?library_id=${enc(libraryId)}` : ''}`, { method: 'POST' }),
  setupJellyfinTranscoding: () => json<{ message: string }>('/media/jellyfin/transcoding', { method: 'POST' }),
  getMediaUsers: () => json<{ users: MediaUser[]; jellyseerr_error: string | null }>('/media/users'),
  createMediaUser: (name: string, password: string) =>
    json<{ message: string }>('/media/users', { method: 'POST', body: JSON.stringify({ name, password }) }),
  mediaUserAction: (userId: string, action: 'enable' | 'disable') =>
    json<{ message: string }>(`/media/users/${enc(userId)}/${action}`, { method: 'POST' }),
  importMediaUsers: (ids: string[]) =>
    json<{ message: string }>('/media/users/import', { method: 'POST', body: JSON.stringify({ ids }) }),
  getMediaRequests: (filter: MediaRequestFilter) => json<{ requests: MediaRequest[] }>(`/media/requests?filter=${filter}`),
  mediaRequestAction: (id: number, action: 'approve' | 'decline') =>
    json<{ message: string }>(`/media/requests/${id}/${action}`, { method: 'POST' }),
  wireMedia: (username: string, password: string) =>
    json<{ message: string }>('/media/wire', { method: 'POST', body: JSON.stringify({ username, password }) }),
  setLLMModelLoaded: (serviceId: string, name: string, loaded: boolean) =>
    json<{ message: string }>(`/llm/${enc(serviceId)}/models/${loaded ? 'load' : 'unload'}`, {
      method: 'POST',
      body: JSON.stringify({ name }),
    }),
  // AI agents
  getAgents: () => json<AgentInfo[]>('/agents'),
  getAgentStatus: (serviceId: string) => json<AgentStatus>(`/agents/${enc(serviceId)}/status`),
  setAgentModel: (serviceId: string, endpointId: string, model: string) =>
    json<{ message: string; base_url: string }>(`/agents/${enc(serviceId)}/model`, {
      method: 'PUT',
      body: JSON.stringify({ endpoint_id: endpointId, model }),
    }),
  setAgentCloudModel: (serviceId: string, provider: CloudProvider, model: string, apiKey: string) =>
    json<{ message: string; redeploy_node_id: string | null; node_name: string }>(
      `/agents/${enc(serviceId)}/cloud-model`,
      { method: 'PUT', body: JSON.stringify({ provider, model, api_key: apiKey }) }
    ),
  getAgentDashboardLogin: (serviceId: string) =>
    json<AgentDashboardLogin>(`/agents/${enc(serviceId)}/dashboard-login`),
  agentChatPath: (serviceId: string) => `/agents/${enc(serviceId)}/chat`,
  chatgptLoginPath: (serviceId: string) => `/agents/${enc(serviceId)}/chatgpt-login`,
  setAgentChatGPTModel: (serviceId: string, model: string) =>
    json<{ message: string }>(`/agents/${enc(serviceId)}/chatgpt-model`, {
      method: 'PUT',
      body: JSON.stringify({ model }),
    }),

  registerLLMEndpoint: (ep: ExternalLLMEndpointInput) =>
    json<LLMEndpoint>('/llm/external', { method: 'POST', body: JSON.stringify(ep) }),
  removeLLMEndpoint: async (serviceId: string) => {
    await apiFetch(`/llm/external/${enc(serviceId)}`, { method: 'DELETE' });
  },
  getInsightsSummary: (days = 30) => json<InsightsSummary>(`/insights/summary?days=${days}`),
  getNodeHistory: (nodeId: string, range: MetricRange) =>
    json<NodeMetricSeries>(`/insights/nodes/${enc(nodeId)}/metrics?range=${range}`),
  getContainerHistory: (nodeId: string, range: MetricRange, limit = 12) =>
    json<ContainerMetricSeries[]>(`/insights/nodes/${enc(nodeId)}/containers?range=${range}&limit=${limit}`),
  getAlerts: (limit = 50) => json<AlertEvent[]>(`/insights/alerts?limit=${limit}`),
  getAlertSettings: () => json<AlertSettings>('/insights/alert-settings'),
  saveAlertSettings: (cfg: AlertSettings) =>
    json<AlertSettings>('/insights/alert-settings', { method: 'PUT', body: JSON.stringify(cfg) }),
  getDataHealth: () => json<DataHealthOverview>('/datahealth/overview'),
  refreshDataHealth: () => json<DataHealthOverview>('/datahealth/refresh', { method: 'POST' }),
  getDataHealthSeries: (source: string, range: '24h' | '7d' | '30d') =>
    json<SourceSeries>(`/datahealth/series?source=${enc(source)}&range=${range}`),
  getDataHealthTrends: () => json<DataHealthTrends>('/datahealth/trends'),
  getDataHealthSettings: () => json<DataHealthSettings>('/datahealth/settings'),
  saveDataHealthSettings: (cfg: DataHealthSettings) =>
    json<DataHealthSettings>('/datahealth/settings', { method: 'PUT', body: JSON.stringify(cfg) }),
  getHAEntityOptions: () => json<HAEntityOption[]>('/datahealth/ha-entities'),
  getDigests: (limit = 12) => json<Digest[]>(`/datahealth/digests?limit=${limit}`),
  createDigest: (send = false) => json<Digest>(`/datahealth/digests?send=${send}`, { method: 'POST' }),
  getDocs: () => json<DocsOverview>('/docs'),
  saveNodeDocs: (nodeId: string, fields: DocFields) =>
    json<unknown>(`/docs/nodes/${enc(nodeId)}`, { method: 'PUT', body: JSON.stringify(fields) }),
  createDocDevice: (device: DocDeviceInput) =>
    json<unknown>('/docs/devices', { method: 'POST', body: JSON.stringify(device) }),
  updateDocDevice: (id: string, device: DocDeviceInput) =>
    json<unknown>(`/docs/devices/${enc(id)}`, { method: 'PUT', body: JSON.stringify(device) }),
  deleteDocDevice: async (id: string) => {
    await apiFetch(`/docs/devices/${enc(id)}`, { method: 'DELETE' });
  },
  getDocPages: () => json<DocPage[]>('/docs/pages'),
  createDocPage: (page: DocPageInput) =>
    json<DocPage>('/docs/pages', { method: 'POST', body: JSON.stringify(page) }),
  updateDocPage: (id: string, page: DocPageInput) =>
    json<DocPage>(`/docs/pages/${enc(id)}`, { method: 'PUT', body: JSON.stringify(page) }),
  deleteDocPage: async (id: string) => {
    await apiFetch(`/docs/pages/${enc(id)}`, { method: 'DELETE' });
  },
  // Backups
  getBackups: () => json<BackupOverview>('/backups'),
  createBackupTarget: (t: BackupTargetInput) =>
    json<BackupTarget>('/backups/targets', { method: 'POST', body: JSON.stringify(t) }),
  updateBackupTarget: (id: string, t: BackupTargetInput) =>
    json<BackupTarget>(`/backups/targets/${enc(id)}`, { method: 'PUT', body: JSON.stringify(t) }),
  deleteBackupTarget: (id: string) => json<{ message: string }>(`/backups/targets/${enc(id)}`, { method: 'DELETE' }),
  getBackupTargetPassword: (id: string) => json<{ password: string }>(`/backups/targets/${enc(id)}/password`),
  getBackupSnapshots: (id: string) => json<BackupSnapshot[]>(`/backups/targets/${enc(id)}/snapshots`),
  checkBackupTarget: (id: string, readDataPercent = 0) =>
    json<StartedBackupRun>(`/backups/targets/${enc(id)}/check?read_data_percent=${readDataPercent}`, { method: 'POST' }),
  restoreBackup: (targetId: string, req: RestoreRequest) =>
    json<StartedBackupRun>(`/backups/targets/${enc(targetId)}/restore`, { method: 'POST', body: JSON.stringify(req) }),
  createBackupJob: (j: BackupJobInput) => json<BackupJob>('/backups/jobs', { method: 'POST', body: JSON.stringify(j) }),
  updateBackupJob: (id: string, j: BackupJobInput) =>
    json<BackupJob>(`/backups/jobs/${enc(id)}`, { method: 'PUT', body: JSON.stringify(j) }),
  deleteBackupJob: (id: string) => json<{ message: string }>(`/backups/jobs/${enc(id)}`, { method: 'DELETE' }),
  runBackupJob: (id: string) => json<StartedBackupRun>(`/backups/jobs/${enc(id)}/run`, { method: 'POST' }),
  getBackupRuns: (limit = 50) => json<BackupRun[]>(`/backups/runs?limit=${limit}`),
  getBackupRun: (id: string) => json<BackupRun>(`/backups/runs/${enc(id)}`),
  cancelBackupRun: (id: string) => json<{ message: string }>(`/backups/runs/${enc(id)}/cancel`, { method: 'POST' }),
  backupRunStreamPath: (runId: string) => `/backups/runs/${enc(runId)}/stream`,
  // Files
  getFileNodeInfo: (nodeId: string) => json<FileNodeInfo>(`/files/nodes/${enc(nodeId)}`),
  listFiles: (nodeId: string, path: string, asRoot = false) =>
    json<FileListing>(`/files/nodes/${enc(nodeId)}/list?path=${enc(path)}&as_root=${asRoot}`),
  previewFile: (nodeId: string, path: string, asRoot = false) =>
    json<FilePreview>(`/files/nodes/${enc(nodeId)}/preview?path=${enc(path)}&as_root=${asRoot}`),
  makeFolder: (nodeId: string, path: string, asRoot = false) =>
    json<{ path: string }>(`/files/nodes/${enc(nodeId)}/mkdir`, { method: 'POST', body: JSON.stringify({ path, as_root: asRoot }) }),
  renameFile: (nodeId: string, source: string, destination: string, asRoot = false) =>
    json<{ path: string }>(`/files/nodes/${enc(nodeId)}/rename`, {
      method: 'POST',
      body: JSON.stringify({ source, destination, as_root: asRoot }),
    }),
  deleteFiles: (nodeId: string, paths: string[], asRoot = false) =>
    json<{ removed: number }>(`/files/nodes/${enc(nodeId)}/delete`, { method: 'POST', body: JSON.stringify({ paths, as_root: asRoot }) }),
  saveTextFile: (nodeId: string, path: string, text: string, asRoot = false) =>
    json<{ path: string; size: number }>(`/files/nodes/${enc(nodeId)}/upload?path=${enc(path)}&overwrite=true&as_root=${asRoot}`, {
      method: 'PUT',
      body: text,
      headers: { 'Content-Type': 'application/octet-stream' },
    }),
  /** Uploads one file with progress (fetch can't report upload progress). */
  uploadFile(
    nodeId: string,
    path: string,
    file: Blob,
    opts: { overwrite: boolean; mkdirs: boolean; asRoot: boolean; onProgress: (sent: number) => void; signal?: AbortSignal }
  ): Promise<void> {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      const q = `path=${enc(path)}&overwrite=${opts.overwrite}&mkdirs=${opts.mkdirs}&as_root=${opts.asRoot}`;
      xhr.open('PUT', `${API_BASE}/files/nodes/${enc(nodeId)}/upload?${q}`);
      const token = getToken();
      if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
      xhr.setRequestHeader('Content-Type', 'application/octet-stream');
      xhr.upload.onprogress = (e) => opts.onProgress(e.loaded);
      xhr.onload = () => {
        if (xhr.status === 401) {
          window.dispatchEvent(new Event('homeorch:auth-required'));
          reject(new AuthRequiredError());
        } else if (xhr.status >= 200 && xhr.status < 300) {
          resolve();
        } else {
          let detail = `${xhr.status} ${xhr.statusText}`;
          try {
            const body = JSON.parse(xhr.responseText);
            if (body?.detail) detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
          } catch {
            // non-JSON error body
          }
          reject(new Error(detail));
        }
      };
      xhr.onerror = () => reject(new Error('Upload failed: network error'));
      xhr.onabort = () => reject(new Error('Upload cancelled'));
      opts.signal?.addEventListener('abort', () => xhr.abort());
      xhr.send(file);
    });
  },
  retryFileTransfer: (id: string) => json<FileTransfer>(`/files/transfers/${enc(id)}/retry`, { method: 'POST' }),
  fileDownloadUrl(nodeId: string, path: string, asRoot = false): string {
    const token = getToken();
    return `${API_BASE}/files/nodes/${enc(nodeId)}/download?path=${enc(path)}&as_root=${asRoot}${token ? `&token=${enc(token)}` : ''}`;
  },
  enableRootFiles: (nodeId: string, sudoPassword: string) =>
    json<FileNodeInfo>(`/files/nodes/${enc(nodeId)}/root-access`, {
      method: 'POST',
      body: JSON.stringify({ sudo_password: sudoPassword || null }),
    }),
  disableRootFiles: (nodeId: string) => json<FileNodeInfo>(`/files/nodes/${enc(nodeId)}/root-access`, { method: 'DELETE' }),
  getFileTransfers: () => json<FileTransfer[]>('/files/transfers'),
  startFileTransfer: (req: FileTransferRequest) =>
    json<FileTransfer>('/files/transfers', { method: 'POST', body: JSON.stringify(req) }),
  cancelFileTransfer: (id: string) => json<{ cancelled: boolean }>(`/files/transfers/${enc(id)}/cancel`, { method: 'POST' }),
  clearFileTransfers: () => json<{ message: string }>('/files/transfers', { method: 'DELETE' }),
  homeorchDatabaseUrl(): string {
    const token = getToken();
    return `${API_BASE}/backups/homeorch.db${token ? `?token=${enc(token)}` : ''}`;
  },
  docsExportUrl(): string {
    const token = getToken();
    return `${API_BASE}/docs/export.md${token ? `?token=${enc(token)}` : ''}`;
  },
};
