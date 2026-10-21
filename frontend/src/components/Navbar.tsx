import React from 'react';
import { Server, Cpu, Box, LayoutGrid, Rocket, ShieldCheck, HardDrive, Container, BrainCircuit, SquareTerminal, House, PackageCheck } from 'lucide-react';
import type { Tab } from '../App';

interface NavbarProps {
  activeTab: Tab;
  setActiveTab: (tab: Tab) => void;
  onlineCount: number;
  totalNodes: number;
  activeServicesCount: number;
  hasErrors: boolean;
  securityUpdates: number;
}

export const Navbar: React.FC<NavbarProps> = ({
  activeTab,
  setActiveTab,
  onlineCount,
  totalNodes,
  activeServicesCount,
  hasErrors,
  securityUpdates,
}) => {
  return (
    <header className="bg-dark-800 border-b border-dark-700 sticky top-0 z-50">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center justify-between h-16">
          {/* Logo */}
          <div className="flex items-center space-x-3 cursor-pointer flex-shrink-0 mr-4" onClick={() => setActiveTab('topology')}>
            <div className="p-2 bg-gradient-to-tr from-cyan-600 to-emerald-500 rounded-lg text-white shadow-lg shadow-cyan-500/20">
              <Server className="w-6 h-6" />
            </div>
            <div>
              <div className="flex items-center space-x-2">
                <span className="text-xl font-bold tracking-tight text-white">HomeOrch</span>
                <span className="hidden xl:inline text-xs px-2 py-0.5 rounded-full bg-cyan-950 text-cyan-400 border border-cyan-800 whitespace-nowrap">
                  Fleet Manager
                </span>
              </div>
              <p className="text-xs text-gray-400 whitespace-nowrap hidden md:block">Homelab Orchestrator</p>
            </div>
          </div>

          {/* Navigation Tabs */}
          <nav className="flex space-x-1 overflow-x-auto">
            <button
              onClick={() => setActiveTab('topology')}
              className={`flex items-center space-x-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                activeTab === 'topology'
                  ? 'bg-cyan-500/10 text-cyan-400 border border-cyan-500/30'
                  : 'text-gray-400 hover:text-gray-200 hover:bg-dark-700'
              }`}
            >
              <LayoutGrid className="w-4 h-4" />
              <span className="hidden lg:inline whitespace-nowrap">Topology</span>
            </button>

            <button
              onClick={() => setActiveTab('planner')}
              className={`flex items-center space-x-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors relative ${
                activeTab === 'planner'
                  ? 'bg-cyan-500/10 text-cyan-400 border border-cyan-500/30'
                  : 'text-gray-400 hover:text-gray-200 hover:bg-dark-700'
              }`}
            >
              <Cpu className="w-4 h-4" />
              <span className="hidden lg:inline whitespace-nowrap">Smart Planner</span>
              {hasErrors && (
                <span className="w-2 h-2 rounded-full bg-rose-500 absolute top-1.5 right-1.5 animate-pulse" />
              )}
            </button>

            <button
              onClick={() => setActiveTab('nodes')}
              className={`flex items-center space-x-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                activeTab === 'nodes'
                  ? 'bg-cyan-500/10 text-cyan-400 border border-cyan-500/30'
                  : 'text-gray-400 hover:text-gray-200 hover:bg-dark-700'
              }`}
            >
              <HardDrive className="w-4 h-4" />
              <span className="hidden lg:inline whitespace-nowrap">Nodes ({totalNodes})</span>
            </button>

            <button
              onClick={() => setActiveTab('containers')}
              className={`flex items-center space-x-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                activeTab === 'containers'
                  ? 'bg-cyan-500/10 text-cyan-400 border border-cyan-500/30'
                  : 'text-gray-400 hover:text-gray-200 hover:bg-dark-700'
              }`}
            >
              <Container className="w-4 h-4" />
              <span className="hidden lg:inline whitespace-nowrap">Containers</span>
            </button>

            <button
              onClick={() => setActiveTab('devservers')}
              className={`flex items-center space-x-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                activeTab === 'devservers'
                  ? 'bg-cyan-500/10 text-cyan-400 border border-cyan-500/30'
                  : 'text-gray-400 hover:text-gray-200 hover:bg-dark-700'
              }`}
            >
              <SquareTerminal className="w-4 h-4" />
              <span className="hidden lg:inline whitespace-nowrap">Dev Servers</span>
            </button>

            <button
              onClick={() => setActiveTab('updates')}
              title={securityUpdates ? `${securityUpdates} security update(s) pending` : undefined}
              className={`flex items-center space-x-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors relative ${
                activeTab === 'updates'
                  ? 'bg-cyan-500/10 text-cyan-400 border border-cyan-500/30'
                  : 'text-gray-400 hover:text-gray-200 hover:bg-dark-700'
              }`}
            >
              <PackageCheck className="w-4 h-4" />
              <span className="hidden lg:inline whitespace-nowrap">Updates</span>
              {securityUpdates > 0 && (
                <span className="min-w-4 h-4 px-1 rounded-full bg-rose-500 text-white text-[10px] leading-4 text-center absolute -top-1 -right-1">
                  {securityUpdates}
                </span>
              )}
            </button>

            <button
              onClick={() => setActiveTab('ai')}
              className={`flex items-center space-x-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                activeTab === 'ai'
                  ? 'bg-cyan-500/10 text-cyan-400 border border-cyan-500/30'
                  : 'text-gray-400 hover:text-gray-200 hover:bg-dark-700'
              }`}
            >
              <BrainCircuit className="w-4 h-4" />
              <span className="hidden lg:inline whitespace-nowrap">AI Lab</span>
            </button>

            <button
              onClick={() => setActiveTab('homeassistant')}
              className={`flex items-center space-x-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                activeTab === 'homeassistant'
                  ? 'bg-cyan-500/10 text-cyan-400 border border-cyan-500/30'
                  : 'text-gray-400 hover:text-gray-200 hover:bg-dark-700'
              }`}
            >
              <House className="w-4 h-4" />
              <span className="hidden lg:inline whitespace-nowrap">Home Assistant</span>
            </button>

            <button
              onClick={() => setActiveTab('catalog')}
              className={`flex items-center space-x-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                activeTab === 'catalog'
                  ? 'bg-cyan-500/10 text-cyan-400 border border-cyan-500/30'
                  : 'text-gray-400 hover:text-gray-200 hover:bg-dark-700'
              }`}
            >
              <Box className="w-4 h-4" />
              <span className="hidden lg:inline whitespace-nowrap">Catalog</span>
            </button>

            <button
              onClick={() => setActiveTab('deploy')}
              className={`flex items-center space-x-2 px-3.5 py-2 rounded-lg text-sm font-medium transition-colors ${
                activeTab === 'deploy'
                  ? 'bg-gradient-to-r from-cyan-500 to-emerald-600 text-white shadow-md shadow-emerald-500/20'
                  : 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/30 hover:bg-emerald-500/20'
              }`}
            >
              <Rocket className="w-4 h-4" />
              <span className="hidden lg:inline whitespace-nowrap">Deploy</span>
            </button>
          </nav>

          {/* Status Badges */}
          <div className="hidden 2xl:flex items-center space-x-4 text-xs">
            <div className="flex items-center space-x-1.5 px-2.5 py-1 rounded-md bg-dark-900 border border-dark-700">
              <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse"></span>
              <span className="text-gray-400">Fleet:</span>
              <span className="text-gray-200 font-semibold">{totalNodes} nodes</span>
            </div>

            <div className="flex items-center space-x-1.5 px-2.5 py-1 rounded-md bg-dark-900 border border-dark-700">
              <ShieldCheck className="w-3.5 h-3.5 text-cyan-400" />
              <span className="text-gray-400">Active Services:</span>
              <span className="text-cyan-400 font-semibold">{activeServicesCount}</span>
            </div>
          </div>
        </div>
      </div>
    </header>
  );
};
