export interface PortMapping {
  host: number;
  container: number;
  protocol: string;
}

export interface VolumeMapping {
  host_path: string;
  container_path: string;
  mode: string;
}

export type GpuVendor = 'none' | 'nvidia' | 'intel' | 'amd';

export type ServiceCategory =
  | 'media'
  | 'arr'
  | 'privacy'
  | 'ai'
  | 'llm'
  | 'ml'
  | 'database'
  | 'management'
  | 'proxy'
  | 'monitoring'
  | 'home'
  | 'custom';

export interface Node {
  id: string;
  name: string;
  hostname: string;
  os_type: 'ubuntu' | 'pop_os' | 'windows_wsl' | 'windows' | 'debian' | 'fedora' | 'arch' | 'other';
  connection_type: 'ssh' | 'local';
  cpu_cores: number;
  ram_gb: number;
  disk_gb: number;
  has_gpu: boolean;
  gpu_info: string;
  gpu_vendor: GpuVendor;
  gpu_count: number;
  gpu_vram_gb: number;
  ssh_user: string;
  ssh_port: number;
  ssh_auth_type: 'password' | 'key';
  ssh_key_path?: string;
  ssh_password?: string | null;
  has_ssh_password?: boolean;
  deploy_dir: string;
  is_portainer_server: boolean;
  status: 'online' | 'offline' | 'untested' | 'error';
  docker_version?: string;
  containers_running: number;
  last_checked?: string;
  notes?: string;
}

export interface ServiceTemplate {
  id: string;
  name: string;
  category: ServiceCategory;
  description: string;
  image: string;
  default_ports: PortMapping[];
  min_ram_mb: number;
  min_cpu_cores: number;
  requires_gpu: boolean;
  preferred_gpu_type: 'any' | 'nvidia' | 'intel_quicksync' | 'amd' | 'none';
  gpu_count: number;
  min_vram_mb: number;
  storage_requirements: VolumeMapping[];
  env_variables: Record<string, string>;
  command?: string[] | null;
  shm_size?: string | null;
  ipc?: string | null;
  dependencies: string[];
  docs_url?: string | null;
  default_enabled: boolean;
  always_on: boolean;
  api_kind?: LLMApiKind | null;
  gpu_images?: Partial<Record<GpuVendor, string>>;
  network_via?: string | null;
  cap_add?: string[];
  devices?: string[];
  init?: boolean;
  connector?: ServiceConnector | null;
  builtin: boolean;
}

export interface ServiceAllocation {
  service_id: string;
  node_id: string | null;
  enabled: boolean;
  port_overrides: Record<number, number>;
  env_overrides: Record<string, string>;
  volume_overrides: Record<string, string>;
  managed?: boolean;
  container_name?: string | null;
}

export interface NodeResourceUsage {
  node_id: string;
  allocated_ram_mb: number;
  total_ram_mb: number;
  ram_usage_percent: number;
  allocated_cpu_cores: number;
  total_cpu_cores: number;
  cpu_usage_percent: number;
  services_count: number;
  service_names: string[];
}

export interface PlanValidation {
  is_valid: boolean;
  errors: string[];
  warnings: string[];
  node_usage: Record<string, NodeResourceUsage>;
  port_conflicts: Array<{
    node_id: string;
    port: number;
    protocol: string;
    service1: string;
    service2: string;
    message: string;
  }>;
}

export interface PlacementFactor {
  text: string;
  effect: 'good' | 'bad' | 'info';
}

export interface PlacementAlternative {
  node_id: string;
  node_name: string;
  score: number;
  summary: string;
}

export interface PlanRecommendation {
  service_id: string;
  recommended_node_id: string;
  reason: string;
  confidence: number;
  action?: 'keep' | 'place';
  current_node_id?: string | null;
  factors?: PlacementFactor[];
  alternatives?: PlacementAlternative[];
  warnings?: string[];
}

export interface NodePlacementSummary {
  node_id: string;
  node_name: string;
  reachable: boolean | null;
  source: 'metrics' | 'live' | 'spec';
  mem_used_mb: number | null;
  mem_total_mb: number | null;
  cpu_avg_percent: number | null;
  cpu_peak_percent: number | null;
  disk_free_gb: number | null;
  uptime_percent: number | null;
  containers: string[];
  unplanned_services: string[];
  ports_in_use: number[];
}

export interface AutoOptimizeResult {
  recommendations: PlanRecommendation[];
  nodes: NodePlacementSummary[];
  notes: string[];
}

export interface SSHTestResult {
  success: boolean;
  message: string;
  docker_installed: boolean;
  docker_compose_installed: boolean;
  docker_version?: string;
  os_release?: string;
  system_load?: string;
}

export interface StackPreview {
  node_id: string;
  node_name: string;
  os_type: string;
  deploy_dir: string;
  compose_yaml: string;
  env_content: string;
  warnings: string[];
}

export interface DiscoveredFacts {
  os_release?: string | null;
  cpu_cores?: number | null;
  ram_gb?: number | null;
  disk_gb?: number | null;
  gpu_vendor: GpuVendor;
  gpu_count: number;
  gpu_info: string;
  gpu_vram_gb: number;
  docker_version?: string | null;
  compose_version?: string | null;
}

export interface ContainerInfo {
  id: string;
  name: string;
  image: string;
  state: string;
  status: string;
  ports: string;
  created: string;
  compose_project?: string | null;
  compose_service?: string | null;
  job_id?: string | null;
}

export interface ContainerStats {
  id: string;
  name: string;
  cpu_percent?: number | null;
  mem_usage: string;
  mem_percent?: number | null;
  net_io: string;
  block_io: string;
  pids?: number | null;
}

export interface GpuMetrics {
  index: number;
  name: string;
  utilization_percent?: number | null;
  memory_used_mb?: number | null;
  memory_total_mb?: number | null;
  temperature_c?: number | null;
  power_w?: number | null;
}

export interface HostMetrics {
  node_id: string;
  reachable: boolean;
  error?: string | null;
  load_1?: number | null;
  load_5?: number | null;
  load_15?: number | null;
  cpu_cores?: number | null;
  mem_total_mb?: number | null;
  mem_used_mb?: number | null;
  disk_total_gb?: number | null;
  disk_used_gb?: number | null;
  uptime_seconds?: number | null;
  containers_running?: number | null;
  gpus: GpuMetrics[];
  gpu_error?: string | null;
}

export interface GpuContainer {
  name: string;
  image: string;
  service?: string | null;
}

export interface GamingJob {
  id: string;
  name: string;
  training: boolean;
  epoch?: number | null;
  epochs?: number | null;
}

export interface GamingState {
  node_id: string;
  phase: 'off' | 'freeing' | 'ready' | 'attention';
  started_at?: string | null;
  stopped_jobs: GamingJob[];
  stopped_containers: string[];
  unloaded_models: string[];
  free_mb?: number | null;
  total_mb?: number | null;
  problems: string[];
}

export interface GamingNode {
  node_id: string;
  node_name: string;
  gaming: GamingState;
}

export interface LoadedModel {
  service_id: string;
  service_name: string;
  name: string;
  vram_mb?: number | null;
  can_unload: boolean;
}

export interface GpuNode extends GamingNode {
  reachable: boolean;
  error?: string | null;
  gpus: GpuMetrics[];
  gpu_error?: string | null;
  jobs: GamingJob[];
  containers: GpuContainer[];
  models: LoadedModel[];
}

export interface DeploymentLog {
  id: string;
  node_id: string;
  created_at: string;
  status: string;
  action: string;
  log_output: string;
}

export type JobStatus = 'queued' | 'pending' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'unknown';

/** When a job on an NVIDIA GPU may start: as soon as the card has room, or in the overnight hours. */
export type QueueWhen = 'now' | 'overnight';

export interface QueueSettings {
  start: string;
  end: string;
  low_priority: Record<string, string[]>;
}

export interface QueueItem {
  id: string;
  name: string;
  node_id: string;
  node_name: string;
  training: boolean;
  ml: boolean;
  when: QueueWhen;
  status: JobStatus;
  epoch?: number | null;
  epochs?: number | null;
  vram_gb?: number | null;
  note: string;
}

export interface QueueView {
  settings: QueueSettings;
  overnight: boolean;
  clock: string;
  jobs: QueueItem[];
  stopped_services: Record<string, string[]>;
}

export interface JobCreate {
  name: string;
  node_id: string;
  image: string;
  command: string[];
  env: Record<string, string>;
  volumes: VolumeMapping[];
  gpus?: string | null;
  shm_size?: string | null;
  ipc_host: boolean;
  workdir?: string | null;
  when?: QueueWhen;
}

export interface Job extends JobCreate {
  id: string;
  status: JobStatus;
  container_name: string;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
  exit_code?: number | null;
  error?: string | null;
}

export type LLMApiKind = 'ollama' | 'openai' | 'llamacpp';

export interface LLMEndpoint {
  service_id: string;
  service_name: string;
  api_kind: LLMApiKind;
  node_id?: string | null;
  node_name: string;
  base_url: string;
  external: boolean;
}

export interface ExternalLLMEndpointInput {
  name: string;
  base_url: string;
  api_kind: LLMApiKind;
}

export interface LLMModel {
  name: string;
  size_bytes?: number | null;
  modified_at?: string | null;
  family?: string | null;
  parameter_size?: string | null;
  quantization?: string | null;
  status?: string | null;
}

// --- Dev servers on the host (via host-agent/agent.py) ---------------------
export interface HostAgentStatus {
  reachable: boolean;
  url: string;
  error: string | null;
  hostname?: string;
  platform?: string;
  version?: string;
}

export interface DevServerPort {
  port: number;
  addresses: string[];
  local_only: boolean;
}

export type DevServerKind = 'dev' | 'wsl' | 'other' | 'docker' | 'system';

export interface DevServer {
  pid: number;
  listener_pids: number[];
  name: string;
  process: string;
  framework: string;
  kind: DevServerKind;
  ports: DevServerPort[];
  command: string;
  listener_command: string;
  cwd: string | null;
  project: string | null;
  user: string | null;
  started_at: number | null;
  uptime_seconds: number | null;
  cpu_percent: number;
  memory_mb: number;
  managed: boolean;
  profile_id: string | null;
  has_logs: boolean;
  restartable: boolean;
  stoppable: boolean;
}

export interface DevServerProfileInput {
  name: string;
  cwd: string;
  command: string;
  port: number | null;
  env: Record<string, string>;
}

export interface DevServerProfile extends DevServerProfileInput {
  id: string;
  running: boolean;
  pid: number | null;
  managed: boolean;
  port_in_use: boolean;
}

export interface DevServersResponse {
  agent: HostAgentStatus;
  servers: DevServer[];
  profiles: DevServerProfile[];
}

// Home Assistant OS VM
export interface HomeAssistantBackupSchedule {
  enabled: boolean;
  days: Weekday[];
  time: string;
  keep_last: number;
  last_scheduled_at?: string | null;
}

export interface HomeAssistantBackup {
  slug: string;
  name: string;
  date: string;
  type: string;
  size_mb: number;
  compressed: boolean;
  protected: boolean;
}

export interface HomeAssistantAutomationPreset {
  id: string;
  alias: string;
  description: string;
  category: string;
  installed: boolean;
  entity_id: string | null;
  state: string | null;
}

export interface HomeAssistantConfig {
  node_id: string | null;
  vm_name: string;
  url: string;
  /** Write-only: send a new token to replace it, or leave empty to keep the saved one. */
  token?: string | null;
  has_token?: boolean;
  backup_schedule?: HomeAssistantBackupSchedule;
}

export type HomeAssistantVmAction = 'start' | 'shutdown' | 'reboot' | 'destroy';

export interface HomeAssistantUsbDevice {
  id: string; // vendor:product
  name: string;
  attached: boolean;
}

export interface HomeAssistantUpdate {
  entity_id: string;
  title: string;
  installed_version: string | null;
  latest_version: string | null;
  in_progress: boolean;
  release_url: string | null;
}

export interface HomeAssistantStatus {
  vm: {
    error: string | null;
    node_name?: string;
    state?: string;
    vcpus?: number | null;
    memory_mb?: number | null;
    autostart?: boolean;
  };
  ha: {
    reachable: boolean;
    error: string | null;
    version?: string;
    location_name?: string;
    state?: string;
    safe_mode?: boolean;
    updates?: HomeAssistantUpdate[];
  };
}

export interface MediaConfig {
  /** Empty: derived from where the planner placed the service. */
  jellyfin_url: string;
  jellyseerr_url: string;
  /** Write-only: send a new key to replace it, or leave empty to keep the saved one. */
  jellyfin_api_key?: string | null;
  jellyseerr_api_key?: string | null;
  has_jellyfin_api_key?: boolean;
  has_jellyseerr_api_key?: boolean;
}

export interface JellyfinSession {
  id: string;
  user: string | null;
  client: string | null;
  device: string | null;
  title: string | null;
  progress: number | null; // percent
  paused: boolean;
  play_method: 'DirectPlay' | 'DirectStream' | 'Transcode';
  hw_accel: string | null;
  transcode_reasons: string[];
}

export interface JellyfinLibrary {
  id: string;
  name: string;
  type: string;
  locations: string[];
  refreshing: boolean;
}

export interface MediaStatus {
  jellyfin: {
    url: string;
    reachable: boolean;
    error: string | null;
    server_name?: string;
    version?: string;
    pending_restart?: boolean;
    update_available?: boolean;
    counts?: { movies: number; series: number; episodes: number };
    libraries?: JellyfinLibrary[];
    sessions?: JellyfinSession[];
  };
  jellyseerr: {
    url: string;
    reachable: boolean;
    error: string | null;
    version?: string;
    update_available?: boolean;
    initialized: boolean | null;
    has_api_key?: boolean;
    counts: { pending: number; approved: number; processing?: number; available?: number; total: number } | null;
  };
}

export type MediaRequestFilter = 'pending' | 'approved' | 'processing' | 'available' | 'failed' | 'all';

export interface MediaRequest {
  id: number;
  type: 'movie' | 'tv';
  status: 'pending' | 'approved' | 'declined' | 'failed' | 'completed' | 'unknown';
  title: string;
  year: string | null;
  poster: string | null;
  requested_by: string | null;
  created_at: string | null;
  seasons: number[];
}

export interface MediaUser {
  id: string;
  name: string;
  admin: boolean;
  disabled: boolean;
  last_active: string | null;
  /** null when Jellyseerr could not be asked. */
  in_jellyseerr: boolean | null;
}

export interface HomeAssistantEntity {
  entity_id: string;
  domain: string;
  state: string;
  name: string;
  attributes: {
    brightness?: number; // 0-255
    unit_of_measurement?: string;
    device_class?: string;
    supported_features?: number;
    entity_picture?: string; // relative to the HA URL
    media_title?: string;
    media_artist?: string;
    app_name?: string;
    volume_level?: number; // 0-1
    is_volume_muted?: boolean;
    temperature?: number;
    temperature_unit?: string;
    humidity?: number;
    wind_speed?: number;
    wind_speed_unit?: string;
    last_triggered?: string | null;
    mode?: string;
  };
}

// OS package updates
export type Weekday = 'mon' | 'tue' | 'wed' | 'thu' | 'fri' | 'sat' | 'sun';

export interface UpdatePolicy {
  mode: 'manual' | 'check' | 'install';
  window_days: Weekday[];
  window_start: string;
  auto_reboot: 'never' | 'if_required';
  held_packages: string[];
}

export interface PackageUpdate {
  name: string;
  current_version: string | null;
  new_version: string | null;
  repo: string | null;
  security: boolean;
}

export interface NodeUpdateState {
  node_id: string;
  policy: UpdatePolicy;
  pkg_manager: 'apt' | 'dnf' | 'pacman' | null;
  os_release: string | null;
  kernel: string | null;
  helper_ready: boolean;
  helper_version: number | null;
  updates_pending: number;
  security_pending: number;
  reboot_required: boolean;
  packages: PackageUpdate[];
  last_check: string | null;
  last_check_error: string | null;
  last_apply: string | null;
  last_scheduled_apply: string | null;
  security_since: string | null;
}

export interface NodeUpdateOverview {
  node_id: string;
  node_name: string;
  hostname: string;
  os_type: Node['os_type'];
  eligible: boolean;
  reason: string | null;
  busy: boolean;
  state: NodeUpdateState;
}

export interface UpdateRun {
  id: string;
  node_id: string;
  kind: 'check' | 'apply' | 'reboot' | 'prepare';
  trigger: 'manual' | 'schedule';
  started_at: string;
  finished_at: string | null;
  status: 'success' | 'error';
  summary: string;
  packages: PackageUpdate[];
  log: string;
}

export interface StartedUpdateRun {
  run_id: string;
  node_id: string;
  kind: 'apply' | 'reboot';
}

// ---------------------------------------------------------------------------
// ML Studio
// ---------------------------------------------------------------------------

export type MLFramework = 'ultralytics' | 'pytorch';
export type MLTask = 'detect' | 'segment' | 'classify' | 'pose' | 'obb' | 'regress';
export type DatasetFormat = 'yolo' | 'imagefolder' | 'csv';
export type MLRunKind = 'train' | 'val' | 'test' | 'predict' | 'export';
export type LayerType =
  | 'linear' | 'conv2d' | 'maxpool2d' | 'avgpool2d' | 'adaptiveavgpool2d' | 'flatten' | 'relu' | 'leakyrelu'
  | 'gelu' | 'silu' | 'sigmoid' | 'tanh' | 'softmax' | 'dropout' | 'batchnorm1d' | 'batchnorm2d';

export interface MLDatasetInput {
  name: string;
  node_id: string;
  path: string;
  format: DatasetFormat;
  data_yaml: string;
  target_column?: string | null;
  description: string;
}

export interface DatasetInspection {
  ok: boolean;
  message: string;
  checked_at: string;
  classes: string[];
  splits: Record<string, number>;
  total: number;
  columns: string[];
}

export interface MLDataset extends MLDatasetInput {
  id: string;
  created_at: string;
  inspection?: DatasetInspection | null;
}

export interface LayerSpec {
  type: LayerType;
  out_features?: number | null;
  out_channels?: number | null;
  kernel_size: number;
  stride: number;
  padding: number;
  output_size: number;
  p: number;
}

export interface TrainParams {
  epochs: number;
  imgsz: number;
  batch: number;
  lr0: number;
  optimizer: 'auto' | 'SGD' | 'Adam' | 'AdamW';
  patience: number;
  workers: number;
  seed: number;
  cos_lr: boolean;
  amp: boolean;
  val_fraction: number;
  test_fraction: number;
  extra: Record<string, string | number | boolean>;
}

export interface MLPlanInput {
  name: string;
  description: string;
  framework: MLFramework;
  task: MLTask;
  base_model: string;
  layers: LayerSpec[];
  input_shape: number[];
  dataset_id?: string | null;
  params: TrainParams;
}

export interface MLPlan extends MLPlanInput {
  id: string;
  created_at: string;
  updated_at: string;
}

export interface NodeFit {
  node_id: string;
  node_name: string;
  device: 'cuda' | 'cpu';
  gpu: string;
  vram_gb: number;
  fits: boolean;
  score: number;
  reason: string;
}

export interface MLPlanCheck {
  ok: boolean;
  errors: string[];
  warnings: string[];
  params?: number | null;
  gflops?: number | null;
  est_train_vram_gb?: number | null;
  est_infer_vram_gb?: number | null;
  layers: { index: number; type: string; output_shape: number[]; params: number }[];
  node_fits: NodeFit[];
  recommended_node_id?: string | null;
}

export interface SahiParams {
  enabled: boolean;
  slice_height: number;
  slice_width: number;
  overlap_height_ratio: number;
  overlap_width_ratio: number;
  perform_standard_pred: boolean;
  postprocess_type: 'GREEDYNMM' | 'NMM' | 'NMS';
  postprocess_match_metric: 'IOS' | 'IOU';
  postprocess_match_threshold: number;
}

export interface MLRunInput {
  plan_id: string;
  kind: MLRunKind;
  node_id?: string | null;
  dataset_id?: string | null;
  weights?: string | null;
  source?: string | null;
  device: string;
  imgsz?: number | null;
  conf: number;
  iou: number;
  sahi: SahiParams;
  export_format: 'onnx' | 'torchscript' | 'openvino' | 'engine' | 'tflite' | 'coreml' | 'ncnn';
  image?: string | null;
  params: Record<string, string | number | boolean>;
  when?: QueueWhen | null;
}

export interface MLRun extends MLRunInput {
  id: string;
  name: string;
  framework: MLFramework;
  task: MLTask;
  node_id: string;
  job_id: string;
  status: JobStatus;
  created_at: string;
  finished_at?: string | null;
  output_dir: string;
  device_used: string;
  epoch?: number | null;
  epochs?: number | null;
  metrics: Record<string, number>;
  history: Record<string, number>[];
  per_class: Record<string, string | number>[];
  summary: string;
  error?: string | null;
  result_loaded: boolean;
}

export interface MLArtifact {
  path: string;
  size: number;
}

// ---------------------------------------------------------------------------
// Insights: metric history and alerts
// ---------------------------------------------------------------------------

export type MetricRange = '1h' | '24h' | '7d' | '30d';

export interface NodeMetricPoint {
  ts: number;
  reachable: number;
  cpu_percent: number | null;
  load_1: number | null;
  mem_used_mb: number | null;
  mem_total_mb: number | null;
  disk_used_gb: number | null;
  disk_total_gb: number | null;
  net_rx_bps: number | null;
  net_tx_bps: number | null;
  gpu_percent: number | null;
  gpu_mem_used_mb: number | null;
  gpu_temp_c: number | null;
  containers_running: number | null;
}

export interface NodeMetricSeries {
  node_id: string;
  range: MetricRange;
  bucket_seconds: number;
  points: NodeMetricPoint[];
}

export interface ContainerMetricPoint {
  ts: number;
  cpu_percent: number | null;
  mem_mb: number | null;
  net_rx_bps: number | null;
  net_tx_bps: number | null;
}

export interface ContainerMetricSeries {
  name: string;
  avg_cpu_percent: number | null;
  avg_mem_mb: number | null;
  restarts: number;
  points: ContainerMetricPoint[];
}

export interface NodeInsight {
  node_id: string;
  node_name: string;
  online: boolean | null;
  uptime_percent: number | null;
  avg_cpu_percent: number | null;
  peak_cpu_percent: number | null;
  avg_mem_percent: number | null;
  disk_percent: number | null;
  last_sample: number | null;
}

export interface ActivityStats {
  total: number;
  failed: number;
  avg_minutes: number | null;
}

export interface ActivityDay {
  day: string;
  deploys: number;
  updates: number;
  ml_runs: number;
  jobs: number;
  failures: number;
}

export interface InsightsSummary {
  days: number;
  sampling: boolean;
  nodes: NodeInsight[];
  deploys: ActivityStats;
  update_checks: ActivityStats;
  update_installs: ActivityStats;
  ml_runs: ActivityStats;
  jobs: ActivityStats;
  daily: ActivityDay[];
}

export interface AlertSettings {
  enabled: boolean;
  notify_home_assistant: boolean;
  offline_minutes: number;
  disk_percent: number;
  restart_count: number;
  restart_window_minutes: number;
  stale_sensors: boolean;
  disk_forecast_days: number;
  anomalies: boolean;
  anomaly_minutes: number;
  backup_overdue: boolean;
  service_down: boolean;
  service_down_minutes: number;
}

export type AlertKind = 'offline' | 'disk' | 'restarts' | 'stale' | 'forecast' | 'anomaly' | 'backup' | 'service';

export interface AlertEvent {
  id: string;
  key: string;
  kind: AlertKind;
  node_id: string;
  title: string;
  message: string;
  started_at: string;
  resolved_at: string | null;
  notified: boolean;
}

// ---------------------------------------------------------------------------
// Docs
// ---------------------------------------------------------------------------

export type DocKind =
  | 'router' | 'modem' | 'switch' | 'access_point' | 'firewall' | 'server' | 'nas' | 'desktop' | 'laptop'
  | 'vm' | 'phone' | 'tablet' | 'tv' | 'console' | 'iot' | 'printer' | 'ups' | 'other';
export type IpAssignment = 'static' | 'reserved' | 'dhcp' | 'unknown';
export type LinkType = 'ethernet' | 'wifi' | 'virtual' | 'other';

export interface DocFields {
  kind: DocKind;
  ip: string;
  mac: string;
  ip_assignment: IpAssignment;
  vlan: string;
  connected_to: string | null;
  link: LinkType;
  port: string;
  location: string;
  manufacturer: string;
  model: string;
  serial: string;
  purchase_date: string;
  warranty_until: string;
  specs: string;
  notes: string;
}

export interface DocDeviceInput extends DocFields {
  name: string;
}

export interface DocService {
  id: string;
  name: string;
  ports: string[];
  url: string | null;
}

export interface DocNodeFacts {
  hostname: string;
  os_type: string;
  status: string;
  cpu_cores: number;
  ram_gb: number;
  disk_gb: number;
  gpu: string;
  docker_version: string | null;
  last_checked: string | null;
  services: DocService[];
}

export interface DocEntry extends DocFields {
  id: string;
  source: 'node' | 'device';
  name: string;
  ip_source: 'docs' | 'node' | 'none';
  updated_at: string | null;
  node: DocNodeFacts | null;
}

export interface DocIssue {
  kind: 'duplicate_ip' | 'missing_link' | 'link_loop' | 'warranty';
  entry_ids: string[];
  message: string;
}

export interface DocsOverview {
  entries: DocEntry[];
  issues: DocIssue[];
}

export interface DocPageInput {
  title: string;
  body: string;
  entry_ids: string[];
  tags: string[];
}

export interface DocPage extends DocPageInput {
  id: string;
  created_at: string;
  updated_at: string;
}

// ---------------------------------------------------------------------------
// Backups (restic)
// ---------------------------------------------------------------------------

export type BackupTargetKind = 'node' | 'rest' | 's3';
export type BackupSourceKind = 'path' | 'volume' | 'homeorch';
export type BackupRunKind = 'backup' | 'restore' | 'check';
export type BackupRunStatus = 'running' | 'success' | 'warning' | 'error' | 'cancelled';

export interface BackupTargetInput {
  name: string;
  kind: BackupTargetKind;
  node_id: string;
  path: string;
  url: string;
  access_key_id?: string | null;
  secret_access_key?: string | null;
  password?: string | null;
}

export interface BackupTarget extends BackupTargetInput {
  id: string;
  created_at: string;
  updated_at: string;
  initialized: boolean;
  last_checked: string | null;
  last_error: string | null;
  snapshot_count: number | null;
  has_password: boolean;
  has_secret_access_key: boolean;
}

export interface BackupSource {
  kind: BackupSourceKind;
  value: string;
}

export interface BackupSchedule {
  enabled: boolean;
  days: Weekday[];
  time: string;
}

export interface BackupRetention {
  keep_last: number;
  keep_daily: number;
  keep_weekly: number;
  keep_monthly: number;
  keep_yearly: number;
  prune: boolean;
}

export interface BackupJobInput {
  name: string;
  node_id: string;
  target_id: string;
  sources: BackupSource[];
  excludes: string[];
  stop_containers: string[];
  schedule: BackupSchedule;
  retention: BackupRetention;
}

export interface BackupJob extends BackupJobInput {
  id: string;
  created_at: string;
  updated_at: string;
  last_run_id: string | null;
  last_run_at: string | null;
  last_status: BackupRunStatus | null;
  last_summary: string;
  last_success_at: string | null;
  last_snapshot_id: string | null;
  node_name: string;
  target_name: string;
  next_run: string | null;
  overdue: boolean;
  running_run_id: string | null;
}

export interface BackupStats {
  files_new: number;
  files_changed: number;
  files_unmodified: number;
  data_added: number;
  total_files_processed: number;
  total_bytes_processed: number;
  duration_seconds: number;
  errors: number;
}

export interface BackupRun {
  id: string;
  kind: BackupRunKind;
  trigger: 'manual' | 'schedule';
  job_id: string | null;
  target_id: string;
  node_id: string;
  started_at: string;
  finished_at: string | null;
  status: BackupRunStatus;
  summary: string;
  snapshot_id: string | null;
  stats: BackupStats | null;
  log: string;
}

export interface BackupSnapshot {
  id: string;
  short_id: string;
  time: string;
  hostname: string;
  node_id: string | null;
  job_id: string | null;
  paths: string[];
  tags: string[];
  files: number | null;
  size: number | null;
}

export interface BackupOverview {
  jobs: BackupJob[];
  targets: BackupTarget[];
  running: BackupRun[];
}

export interface RestoreRequest {
  snapshot_id: string;
  node_id?: string | null;
  mode: 'folder' | 'in_place';
  target_path: string;
  include: string;
}

export interface StartedBackupRun {
  run_id: string;
  node_id: string;
  kind: BackupRunKind;
}

// Files

export interface FileRoot {
  label: string;
  path: string;
}

export type FileRootAccess = 'root' | 'ready' | 'setup' | 'windows' | 'unsupported';

export interface FileNodeInfo {
  node_id: string;
  home: string;
  windows: boolean;
  roots: FileRoot[];
  root_access: FileRootAccess;
}

export interface FileEntry {
  name: string;
  path: string;
  kind: 'dir' | 'file' | 'link' | 'other';
  size: number | null;
  modified: string | null;
  mode: string | null;
  target_kind: 'dir' | 'file' | 'link' | 'other' | 'broken' | null;
  hidden: boolean;
}

export interface FileListing {
  path: string;
  parent: string | null;
  windows: boolean;
  entries: FileEntry[];
}

export interface FilePreview {
  path: string;
  size: number;
  truncated: boolean;
  binary: boolean;
  text: string;
}

export type FileConflictMode = 'skip' | 'overwrite' | 'rename';

export type FileTransferStatus = 'scanning' | 'running' | 'done' | 'done_with_errors' | 'failed' | 'cancelled';

export interface FileTransferRequest {
  src_node_id: string;
  sources: string[];
  dst_node_id: string;
  destination: string;
  mode: 'copy' | 'move';
  on_conflict: FileConflictMode;
  src_as_root: boolean;
  dst_as_root: boolean;
}

export interface FileTransfer {
  id: string;
  mode: 'copy' | 'move';
  status: FileTransferStatus;
  src_node_id: string;
  src_node_name: string;
  dst_node_id: string;
  dst_node_name: string;
  sources: string[];
  destination: string;
  on_conflict: FileConflictMode;
  label: string;
  files_total: number;
  files_done: number;
  skipped: number;
  bytes_total: number;
  bytes_done: number;
  current: string | null;
  errors: string[];
  started_at: string;
  finished_at: string | null;
  src_as_root: boolean;
  dst_as_root: boolean;
  /** Name each source gets in the destination ("Keep both" may have renamed it). */
  targets: Record<string, string>;
}

// AI agents (Hermes Agent, Pi coding agent)
export type AgentKind = 'hermes' | 'pi';

export interface AgentInfo {
  service_id: string;
  name: string;
  kind: AgentKind;
  placed: boolean;
  node_id?: string | null;
  node_name?: string | null;
  api_url?: string | null;
  dashboard_url?: string | null;
}

export interface AgentStatus {
  service_id: string;
  container?: string | null;
  healthy: boolean;
  detail?: string | null;
  version?: string | null;
  provider?: string | null;
  model?: string | null;
  base_url?: string | null;
  cloud_keys: CloudProvider[];
  chatgpt_signed_in?: boolean;
}

export type CloudProvider = 'anthropic' | 'openai' | 'gemini' | 'openrouter';

export interface AgentDashboardLogin {
  url?: string | null;
  username: string;
  password: string;
}

/** One NDJSON record of a streamed agent reply. */
export type AgentChatRecord =
  | { type: 'text'; text: string }
  | { type: 'tool'; name: string; detail: string }
  | { type: 'notice'; message: string }
  | { type: 'error'; message: string }
  | { type: 'done' };

/** One NDJSON record of Hermes' ChatGPT sign-in. */
export type ChatGPTLoginRecord =
  | { type: 'output'; text: string }
  | { type: 'error'; message: string }
  | { type: 'done'; message: string };

// ---------------------------------------------------------------------------
// Data Health
// ---------------------------------------------------------------------------

export interface TrackedSensor {
  entity_id: string;
  label: string;
  unit: string;
  min_value: number | null;
  max_value: number | null;
  stale_minutes: number;
  stuck_hours: number | null;
}

export type DigestLLMKind = 'none' | 'endpoint' | 'openai_compatible';

export interface DigestLLM {
  kind: DigestLLMKind;
  service_id: string | null;
  base_url: string;
  model: string;
  api_key?: string | null;
}

export interface DataHealthSettings {
  sensors: TrackedSensor[];
  digest_enabled: boolean;
  digest_weekday: number;
  digest_hour: number;
  digest_notify: boolean;
  digest_notify_service: string;
  llm: DigestLLM;
  has_api_key?: boolean;
}

export type HealthStatus = 'pass' | 'warn' | 'fail' | 'unknown';
export type SourceKind = 'node' | 'container' | 'sensor' | 'backup';
export type GapCause = 'homeorch_off' | 'offline' | 'unavailable' | 'missing';

export interface QualityIssue {
  kind: string;
  severity: 'warn' | 'fail';
  message: string;
  ts: number | null;
}

export interface DataGap {
  start: number;
  end: number;
  cause: GapCause;
}

export interface Anomaly {
  source_id: string;
  source_name: string;
  metric: string;
  label: string;
  unit: string;
  ts: number;
  value: number;
  expected: number;
  low: number;
  high: number;
  started: number;
  ongoing: boolean;
}

export interface SourceHealth {
  id: string;
  kind: SourceKind;
  name: string;
  node_id: string | null;
  status: HealthStatus;
  score: number | null;
  coverage_24h: number | null;
  coverage_7d: number | null;
  coverage_30d: number | null;
  last_seen: number | null;
  last_value: number | null;
  last_state: string | null;
  unit: string;
  issues: QualityIssue[];
  gaps: DataGap[];
}

export interface Digest {
  id: string;
  created_at: string;
  period_start: number;
  period_end: number;
  score: number | null;
  facts: string[];
  summary: string;
  model: string;
  llm_error: string;
  sent: boolean;
}

export interface DataHealthOverview {
  generated_at: number | null;
  sampling: boolean;
  score: number | null;
  status: HealthStatus;
  homeorch_uptime_24h: number | null;
  counts: Record<string, number>;
  sources: SourceHealth[];
  anomalies: Anomaly[];
  score_history: { day: string; score: number }[];
  latest_digest: Digest | null;
  sensors_configured: number;
  ha_error: string;
}

export interface Trend {
  source_id: string;
  source_name: string;
  metric: string;
  label: string;
  unit: string;
  current: number | null;
  slope_per_day: number | null;
  limit: number | null;
  days_to_limit: number | null;
  points: [number, number][];
}

export interface WeekComparison {
  source_id: string;
  source_name: string;
  metric: string;
  label: string;
  unit: string;
  this_week: number | null;
  last_week: number | null;
  change_percent: number | null;
}

export interface DataHealthTrends {
  trends: Trend[];
  comparisons: WeekComparison[];
}

export interface SourceSeries {
  source_id: string;
  name: string;
  bucket_seconds: number;
  ts: number[];
  lines: { label: string; unit: string; values: (number | null)[] }[];
  gaps: DataGap[];
  anomalies: Anomaly[];
}

export interface HAEntityOption {
  entity_id: string;
  name: string;
  state: string;
  unit: string;
  device_class: string;
}

// ---------------------------------------------------------------------------
// Service Hub (service connectors)
// ---------------------------------------------------------------------------

export interface ConnectorAction {
  id: string;
  label: string;
  method: 'POST' | 'PUT' | 'GET' | 'DELETE';
  path: string;
  body?: Record<string, unknown> | null;
  confirm: boolean;
}

export interface ServiceConnector {
  health: { kind: 'http' | 'tcp' | 'container'; port?: number | null; path: string; ok_status: number[]; with_credential: boolean };
  credential: { kind: 'none' | 'config_file' | 'paste' | 'media' | 'home_assistant'; help: string };
  widgets: { label: string; path: string; field: string; format: string }[];
  actions: ConnectorAction[];
  backup: { paths?: string[] | null; stop: boolean };
  web_port?: number | null;
  web_path: string;
  has_web: boolean;
}

export type ServiceHealthStatus = 'up' | 'down' | 'stopped' | 'missing' | 'unknown';

export interface ServiceHealth {
  status: ServiceHealthStatus;
  detail: string;
  latency_ms?: number | null;
  checked_at?: string | null;
  since?: string | null;
}

export interface WidgetValue {
  label: string;
  value?: number | null;
  text: string;
  error?: string | null;
}

export interface BackupCoverage {
  paths: string[];
  covered_by: string[];
  stop: boolean;
  volumes: string[];
}

export interface ServiceHubItem {
  id: string;
  name: string;
  category: string;
  kind: 'service' | 'external';
  node_id?: string | null;
  node_name: string;
  container?: string | null;
  adopted: boolean;
  web_url?: string | null;
  check: string;
  health: ServiceHealth;
  uptime_24h?: number | null;
  credential: 'none' | 'ok' | 'missing';
  credential_kind: string;
  credential_help: string;
  widgets: string[];
  actions: ConnectorAction[];
  can_restart: boolean;
  backup?: BackupCoverage | null;
  cpu_percent?: number | null;
  mem_mb?: number | null;
}

export interface ServiceHubView {
  items: ServiceHubItem[];
  counts: Partial<Record<ServiceHealthStatus, number>>;
  checks_enabled: boolean;
}

export interface UnmanagedContainer {
  node_id: string;
  node_name: string;
  name: string;
  image: string;
  state: string;
  ports: string;
  compose_project?: string | null;
  match_id?: string | null;
  match_name?: string | null;
  match_taken?: string | null;
}

export interface ComposeImportResult {
  templates: ServiceTemplate[];
  warnings: string[];
  conflicts: string[];
}

// Service packs: several catalog services installed together on one node
export interface PackInput {
  id: string;
  label: string;
  help: string;
  kind: 'path' | 'text';
  default: string;
  service_id: string;
  container_path: string;
  env: string;
}

export interface PackMemberStatus {
  service_id: string;
  name: string;
  role: string;
  optional: boolean;
  enabled: boolean;
  node_id?: string | null;
}

export interface PackView {
  id: string;
  name: string;
  tagline: string;
  description: string;
  main: string;
  inputs: PackInput[];
  next_steps: string[];
  docs_url?: string | null;
  gpu_note: string;
  state: 'available' | 'partial' | 'installed' | 'split';
  node_id?: string | null;
  member_status: PackMemberStatus[];
  values: Record<string, string>;
}

export interface PackInstallRequest {
  node_id: string;
  inputs: Record<string, string>;
  skip: string[];
}

export interface PackInstallResult {
  pack: PackView;
  allocations: ServiceAllocation[];
  warnings: string[];
}
// Access: home names through Caddy, DNS records in AdGuard Home, exposure audit
export type LoginKind = 'yes' | 'optional' | 'no' | 'unknown';

export interface AccessConfig {
  domain: string;
  tls: 'internal' | 'off';
  names: Record<string, string>;
  hidden: string[];
  homeorch_upstream: string;
  managed_records: string[][];
  applied_https: string[];
}

export interface AccessRoute {
  service_id: string;
  service_name: string;
  name: string;
  url: string;
  upstream: string;
  node_name: string;
  enabled: boolean;
  login: LoginKind;
  note: string;
}

export interface AccessView {
  config: AccessConfig;
  routes: AccessRoute[];
  proxy: { service_id: string; node_name: string; host: string; health: string } | null;
  caddyfile: string;
  hosts_file: string;
  dns: { service_id: string; node_name: string; answer: string | null } | null;
  warnings: string[];
}

export interface DnsChange {
  action: 'add' | 'change' | 'remove' | 'keep' | 'conflict';
  domain: string;
  answer: string;
  old_answer?: string | null;
}

export interface DnsPlan {
  changes: DnsChange[];
  other_records: number;
  applied: boolean;
  message: string;
}

export type ExposureSeverity = 'critical' | 'high' | 'medium' | 'low' | 'info';

export interface ExposureFinding {
  severity: ExposureSeverity;
  title: string;
  detail: string;
  fix: string;
  node_name: string;
  service_id?: string | null;
  port?: number | null;
  bind: string;
}

export interface ExposedPort {
  node_name: string;
  port: number;
  protocol: string;
  bind: string;
  source: 'container' | 'host' | 'router';
  owner: string;
  service_id?: string | null;
  login: LoginKind;
  proxied: boolean;
}

export interface ExposureReport {
  checked_at: string;
  findings: ExposureFinding[];
  ports: ExposedPort[];
  router: { checked?: boolean; reachable?: boolean; detail?: string; forwards?: number };
  unreachable_nodes: string[];
  counts: Record<string, number>;
}
