import type { ServiceCategory } from './types';

export const CATEGORY_LABELS: Record<ServiceCategory, string> = {
  media: 'Media & Streaming',
  arr: '*arr Automation',
  llm: 'Local LLMs',
  ai: 'AI Apps & RAG',
  ml: 'ML Training',
  privacy: 'Privacy & Search',
  database: 'Databases',
  monitoring: 'Monitoring',
  management: 'Management',
  proxy: 'Proxy',
  home: 'Home Automation',
  custom: 'Custom',
};
