import type {
  Node,
  ServiceTemplate,
  ServiceAllocation,
  PlanValidation,
  PlanRecommendation,
  SSHTestResult,
  StackPreview
} from './types';

const API_BASE = '/api';

export const api = {
  // Nodes
  async getNodes(): Promise<Node[]> {
    const res = await fetch(`${API_BASE}/nodes`);
    if (!res.ok) throw new Error('Failed to fetch nodes');
    return res.json();
  },

  async createNode(node: Omit<Node, 'id' | 'status' | 'docker_version' | 'containers_running' | 'last_checked'>): Promise<Node> {
    const res = await fetch(`${API_BASE}/nodes`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(node),
    });
    if (!res.ok) throw new Error('Failed to create node');
    return res.json();
  },

  async updateNode(id: string, node: Partial<Node>): Promise<Node> {
    const res = await fetch(`${API_BASE}/nodes/${id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(node),
    });
    if (!res.ok) throw new Error('Failed to update node');
    return res.json();
  },

  async deleteNode(id: string): Promise<void> {
    const res = await fetch(`${API_BASE}/nodes/${id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('Failed to delete node');
  },

  async testSSH(id: string): Promise<SSHTestResult> {
    const res = await fetch(`${API_BASE}/nodes/${id}/test-ssh`, { method: 'POST' });
    if (!res.ok) throw new Error('SSH test failed');
    return res.json();
  },

  async getContainers(id: string): Promise<{ containers: any[]; count: number }> {
    const res = await fetch(`${API_BASE}/nodes/${id}/containers`);
    if (!res.ok) throw new Error('Failed to query containers');
    return res.json();
  },

  // Services & Allocations
  async getCatalog(): Promise<ServiceTemplate[]> {
    const res = await fetch(`${API_BASE}/services`);
    if (!res.ok) throw new Error('Failed to fetch catalog');
    return res.json();
  },

  async getAllocations(): Promise<ServiceAllocation[]> {
    const res = await fetch(`${API_BASE}/services/allocations`);
    if (!res.ok) throw new Error('Failed to fetch allocations');
    return res.json();
  },

  async saveAllocation(alloc: ServiceAllocation): Promise<ServiceAllocation> {
    const res = await fetch(`${API_BASE}/services/allocations`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(alloc),
    });
    if (!res.ok) throw new Error('Failed to save allocation');
    return res.json();
  },

  async saveAllocationsBatch(allocations: ServiceAllocation[]): Promise<void> {
    const res = await fetch(`${API_BASE}/services/allocations/batch`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(allocations),
    });
    if (!res.ok) throw new Error('Failed to save batch allocations');
  },

  // Planner
  async validatePlan(): Promise<PlanValidation> {
    const res = await fetch(`${API_BASE}/planner/validate`);
    if (!res.ok) throw new Error('Failed to validate plan');
    return res.json();
  },

  async autoOptimize(): Promise<PlanRecommendation[]> {
    const res = await fetch(`${API_BASE}/planner/auto-optimize`, { method: 'POST' });
    if (!res.ok) throw new Error('Failed to auto-optimize');
    return res.json();
  },

  async applyRecommendations(recommendations: PlanRecommendation[]): Promise<void> {
    const res = await fetch(`${API_BASE}/planner/apply-recommendations`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(recommendations),
    });
    if (!res.ok) throw new Error('Failed to apply recommendations');
  },

  // Deployment
  async previewStack(nodeId: string): Promise<StackPreview> {
    const res = await fetch(`${API_BASE}/deploy/preview/${nodeId}`);
    if (!res.ok) throw new Error('Failed to preview stack');
    return res.json();
  },

  getExportAllUrl(): string {
    return `${API_BASE}/deploy/export-all`;
  },
};
