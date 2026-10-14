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

export interface Node {
  id: string;
  name: string;
  hostname: string;
  os_type: 'ubuntu' | 'pop_os' | 'windows_wsl' | 'debian' | 'other';
  cpu_cores: number;
  ram_gb: number;
  disk_gb: number;
  has_gpu: boolean;
  gpu_info: string;
  ssh_user: string;
  ssh_port: number;
  ssh_auth_type: 'password' | 'key';
  ssh_key_path?: string;
  ssh_password?: string;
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
  category: 'media' | 'arr' | 'privacy' | 'ai' | 'database' | 'management' | 'proxy';
  description: string;
  image: string;
  default_ports: PortMapping[];
  min_ram_mb: number;
  min_cpu_cores: number;
  requires_gpu: boolean;
  preferred_gpu_type: 'any' | 'nvidia' | 'intel_quicksync' | 'none';
  storage_requirements: VolumeMapping[];
  env_variables: Record<string, string>;
  dependencies: string[];
  docs_url?: string;
  default_enabled: boolean;
}

export interface ServiceAllocation {
  service_id: string;
  node_id: string | null;
  enabled: boolean;
  port_overrides: Record<number, number>;
  env_overrides: Record<string, string>;
  volume_overrides: Record<string, string>;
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

export interface PlanRecommendation {
  service_id: string;
  recommended_node_id: string;
  reason: string;
  confidence: number;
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
}
