import React, { useState } from 'react';
import {
  Box,
  Bot,
  FlaskConical,
  Activity,
  Plus,
  Trash2,
  Tv,
  Layers,
  Sparkles,
  Search,
  Database,
  Server,
  ExternalLink,
  Cpu,
  Zap,
  HardDrive,
  FileCode2
} from 'lucide-react';
import { ServiceTemplate, ServiceAllocation, ServiceCategory } from '../types';
import { CATEGORY_LABELS } from '../categories';
import { CustomServiceModal } from './CustomServiceModal';
import { ComposeImportModal } from './ComposeImportModal';

interface ServiceCatalogProps {
  catalog: ServiceTemplate[];
  allocations: ServiceAllocation[];
  onToggleService: (serviceId: string) => void;
  onCreateCustomService: (svc: Partial<ServiceTemplate>) => Promise<void>;
  onDeleteCustomService: (serviceId: string) => Promise<void>;
}


export const ServiceCatalog: React.FC<ServiceCatalogProps> = ({
  catalog,
  allocations,
  onToggleService,
  onCreateCustomService,
  onDeleteCustomService,
}) => {
  const [selectedCategory, setSelectedCategory] = useState<string>('all');
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [showCustomModal, setShowCustomModal] = useState(false);
  const [showImport, setShowImport] = useState(false);

  const present = new Set(catalog.map((s) => s.category));
  const categories = [
    { id: 'all', label: 'All Catalog' },
    ...(Object.keys(CATEGORY_LABELS) as ServiceCategory[])
      .filter((c) => present.has(c))
      .map((c) => ({ id: c, label: CATEGORY_LABELS[c] })),
  ];

  const filtered = catalog.filter((svc) => {
    const matchesCat = selectedCategory === 'all' || svc.category === selectedCategory;
    const matchesSearch =
      svc.name.toLowerCase().includes(searchQuery.toLowerCase()) ||
      svc.description.toLowerCase().includes(searchQuery.toLowerCase()) ||
      svc.image.toLowerCase().includes(searchQuery.toLowerCase());
    return matchesCat && matchesSearch;
  });

  const isEnabled = (serviceId: string) => {
    const alloc = allocations.find((a) => a.service_id === serviceId);
    return alloc ? alloc.enabled : false;
  };

  const getCategoryIcon = (category: string) => {
    switch (category) {
      case 'media':
        return <Tv className="w-4 h-4 text-cyan-400" />;
      case 'arr':
        return <Layers className="w-4 h-4 text-blue-400" />;
      case 'ai':
        return <Sparkles className="w-4 h-4 text-violet-400" />;
      case 'llm':
        return <Bot className="w-4 h-4 text-violet-400" />;
      case 'ml':
        return <FlaskConical className="w-4 h-4 text-amber-400" />;
      case 'monitoring':
        return <Activity className="w-4 h-4 text-emerald-400" />;
      case 'privacy':
        return <Search className="w-4 h-4 text-emerald-400" />;
      case 'database':
        return <Database className="w-4 h-4 text-amber-400" />;
      case 'management':
        return <Server className="w-4 h-4 text-rose-400" />;
      default:
        return <Box className="w-4 h-4 text-gray-400" />;
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold text-white flex items-center space-x-2">
            <Box className="w-5 h-5 text-cyan-400" />
            <span>Homelab Service Catalog</span>
          </h1>
          <p className="text-xs text-gray-400 mt-1">
            Container definitions for media, local LLMs, ML training, privacy and infrastructure — plus your own.
          </p>
        </div>

        <div className="flex items-center gap-2">
        <button
          onClick={() => setShowCustomModal(true)}
          className="flex items-center space-x-1.5 px-3 py-2 bg-cyan-600 hover:bg-cyan-500 text-white rounded-xl text-xs font-semibold whitespace-nowrap"
        >
          <Plus className="w-4 h-4" />
          <span>Add custom service</span>
        </button>
        <button
          onClick={() => setShowImport(true)}
          className="flex items-center space-x-1.5 px-3 py-2 bg-dark-800 border border-dark-700 hover:bg-dark-700 text-gray-200 rounded-xl text-xs font-semibold whitespace-nowrap"
        >
          <FileCode2 className="w-4 h-4" />
          <span>Import compose</span>
        </button>
        {/* Search */}
        <input
          type="text"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder="Search services or images..."
          className="bg-dark-800 border border-dark-700 rounded-xl px-4 py-2 text-xs text-white placeholder-gray-500 focus:outline-none focus:border-cyan-500 w-full sm:w-64"
        />
        </div>
      </div>

      {/* Category Pills */}
      <div className="flex items-center space-x-2 border-b border-dark-700 pb-3 overflow-x-auto">
        {categories.map((c) => (
          <button
            key={c.id}
            onClick={() => setSelectedCategory(c.id)}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors whitespace-nowrap ${
              selectedCategory === c.id
                ? 'bg-cyan-500/20 text-cyan-400 border border-cyan-500/30'
                : 'text-gray-400 hover:text-gray-200 hover:bg-dark-700'
            }`}
          >
            {c.label}
          </button>
        ))}
      </div>

      {/* Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
        {filtered.map((svc) => {
          const enabled = isEnabled(svc.id);

          return (
            <div
              key={svc.id}
              className={`p-5 rounded-2xl bg-dark-800 border transition-all flex flex-col justify-between ${
                enabled
                  ? 'border-dark-700 hover:border-dark-600'
                  : 'border-dark-800 opacity-50 bg-dark-900/50'
              }`}
            >
              <div>
                <div className="flex items-start justify-between">
                  <div className="flex items-center space-x-2.5">
                    <div className="p-2 rounded-lg bg-dark-900 border border-dark-700">
                      {getCategoryIcon(svc.category)}
                    </div>
                    <div>
                      <h3 className="text-base font-bold text-white">{svc.name}</h3>
                      <span className="text-[10px] font-mono text-cyan-400 uppercase tracking-wider">
                        {svc.category}
                      </span>
                    </div>
                  </div>

                  <button
                    onClick={() => onToggleService(svc.id)}
                    className={`text-[11px] px-2.5 py-1 rounded-full font-medium transition-colors ${
                      enabled
                        ? 'bg-emerald-950 text-emerald-400 border border-emerald-800'
                        : 'bg-dark-700 text-gray-400 border border-dark-600'
                    }`}
                  >
                    {enabled ? 'Enabled' : 'Disabled'}
                  </button>
                </div>

                <p className="text-xs text-gray-400 mt-3 line-clamp-2">{svc.description}</p>

                {/* Container Image */}
                <div className="mt-3 text-[11px] font-mono text-gray-300 bg-dark-900 px-2.5 py-1.5 rounded-lg border border-dark-700 truncate">
                  image: <span className="text-emerald-400">{svc.image}</span>
                </div>

                {/* Ports & Hardware */}
                <div className="mt-4 space-y-2 text-xs">
                  <div className="flex items-center justify-between text-gray-400">
                    <span className="text-[11px]">Default Ports:</span>
                    <span className="font-mono text-cyan-400">
                      {svc.default_ports.map((p) => `${p.host}:${p.container}`).join(', ') || 'None'}
                    </span>
                  </div>

                  <div className="flex items-center justify-between text-gray-400">
                    <span className="text-[11px]">Hardware Requirements:</span>
                    <span className="font-mono text-gray-300">
                      {svc.min_ram_mb} MB RAM • {svc.min_cpu_cores} Cores
                    </span>
                  </div>

                  {svc.preferred_gpu_type !== 'none' && (
                    <div className="flex items-center justify-between text-amber-400 text-[11px]">
                      <span className="flex items-center space-x-1">
                        <Zap className="w-3 h-3" />
                        <span>GPU Acceleration:</span>
                      </span>
                      <span className="font-mono uppercase font-semibold">
                        {svc.preferred_gpu_type}
                      </span>
                    </div>
                  )}

                  {/* Volume Mounts */}
                  <div className="pt-2 border-t border-dark-700/60">
                    <span className="text-[10px] text-gray-500 block uppercase mb-1">Key Storage Mounts</span>
                    <div className="space-y-1">
                      {svc.storage_requirements.slice(0, 2).map((v, i) => (
                        <div key={i} className="text-[10px] font-mono text-gray-400 truncate">
                          {v.host_path} ➔ {v.container_path}
                        </div>
                      ))}
                      {svc.storage_requirements.length > 2 && (
                        <div className="text-[10px] text-gray-500 italic">
                          +{svc.storage_requirements.length - 2} more mounts...
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </div>

              {/* Footer */}
              <div className="mt-5 pt-3 border-t border-dark-700/60 flex items-center justify-between text-xs">
                {svc.docs_url ? (
                  <a
                    href={svc.docs_url}
                    target="_blank"
                    rel="noreferrer"
                    className="flex items-center space-x-1 text-gray-400 hover:text-cyan-400 transition-colors"
                  >
                    <span>Official Docs</span>
                    <ExternalLink className="w-3 h-3" />
                  </a>
                ) : (
                  <span />
                )}

                <span className="flex items-center space-x-2">
                  <span className="text-[10px] font-mono text-gray-500">id: {svc.id}</span>
                  {!svc.builtin && (
                    <button
                      onClick={() => {
                        if (confirm(`Delete custom service ${svc.name}? Deployed containers keep running until the next deploy.`)) {
                          onDeleteCustomService(svc.id);
                        }
                      }}
                      className="p-1 text-rose-400 hover:bg-rose-950/40 rounded"
                      title="Delete custom service"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </span>
              </div>
            </div>
          );
        })}
      </div>
      {showCustomModal && (
        <CustomServiceModal
          existingIds={new Set(catalog.map((c) => c.id))}
          onClose={() => setShowCustomModal(false)}
          onSave={async (svc) => {
            await onCreateCustomService(svc);
            setShowCustomModal(false);
          }}
        />
      )}
      {showImport && (
        <ComposeImportModal
          existingIds={new Set(catalog.map((c) => c.id))}
          onClose={() => setShowImport(false)}
          onSave={onCreateCustomService}
        />
      )}
    </div>
  );
};
