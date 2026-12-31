import React, { useEffect, useState } from 'react';
import {
  Server, Cpu, Box, LayoutGrid, Rocket, ShieldCheck, HardDrive, Container, BrainCircuit,
  SquareTerminal, House, Clapperboard, PackageCheck, Network, Menu, X, ChevronsLeft, ChevronsRight, ScrollText,
  BarChart3, BookOpen, Archive, FolderTree, Bot, HeartPulse, Gauge, Activity, Package, Lock,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import type { Tab } from '../App';

interface SidebarProps {
  activeTab: Tab;
  setActiveTab: (tab: Tab) => void;
  onlineCount: number;
  totalNodes: number;
  activeServicesCount: number;
  hasErrors: boolean;
  securityUpdates: number;
  backupProblems: number;
  openAlerts: number;
  dataProblems: number;
  serviceProblems: number;
}

interface NavItem {
  tab: Tab;
  label: string;
  icon: LucideIcon;
  count?: number;
  badge?: number;
  dot?: boolean;
  title?: string;
}

const COLLAPSED_KEY = 'homeorch:sidebar-collapsed';

const readCollapsed = () => {
  try {
    return localStorage.getItem(COLLAPSED_KEY) === '1';
  } catch {
    return false;
  }
};

export const Sidebar: React.FC<SidebarProps> = ({
  activeTab,
  setActiveTab,
  onlineCount,
  totalNodes,
  activeServicesCount,
  hasErrors,
  securityUpdates,
  backupProblems,
  openAlerts,
  dataProblems,
  serviceProblems,
}) => {
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    try {
      localStorage.setItem(COLLAPSED_KEY, collapsed ? '1' : '0');
    } catch {
      // Storage can be unavailable (private window); the toggle still works for this visit.
    }
  }, [collapsed]);

  // The drawer is a phone-only state; drop it if the window widens past md so the desktop collapse applies.
  useEffect(() => {
    const mq = window.matchMedia('(min-width: 768px)');
    const onChange = () => mq.matches && setMobileOpen(false);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  useEffect(() => {
    if (!mobileOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setMobileOpen(false);
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mobileOpen]);

  const sections: { heading: string; items: NavItem[] }[] = [
    {
      heading: 'Overview',
      items: [
        { tab: 'topology', label: 'Topology', icon: LayoutGrid },
        { tab: 'planner', label: 'Smart Planner', icon: Cpu, dot: hasErrors, title: hasErrors ? 'The plan has errors' : undefined },
        { tab: 'docs', label: 'Docs', icon: BookOpen },
      ],
    },
    {
      heading: 'Fleet',
      items: [
        { tab: 'nodes', label: 'Nodes', icon: HardDrive, count: totalNodes },
        { tab: 'containers', label: 'Containers', icon: Container },
        { tab: 'gpu', label: 'GPU', icon: Gauge },
        { tab: 'files', label: 'Files', icon: FolderTree },
        { tab: 'devservers', label: 'Dev Servers', icon: SquareTerminal },
        {
          tab: 'updates',
          label: 'Updates',
          icon: PackageCheck,
          badge: securityUpdates,
          title: securityUpdates ? `${securityUpdates} security update(s) pending` : undefined,
        },
        {
          tab: 'backups',
          label: 'Backups',
          icon: Archive,
          badge: backupProblems,
          title: backupProblems ? `${backupProblems} backup job(s) failing or overdue` : undefined,
        },
      ],
    },
    {
      heading: 'Insights',
      items: [
        {
          tab: 'analytics',
          label: 'Analytics',
          icon: BarChart3,
          badge: openAlerts,
          title: openAlerts ? `${openAlerts} open alert(s)` : undefined,
        },
        {
          tab: 'datahealth',
          label: 'Data Health',
          icon: HeartPulse,
          badge: dataProblems,
          title: dataProblems ? `${dataProblems} data source(s) failing checks` : undefined,
        },
        { tab: 'logs', label: 'Logs', icon: ScrollText },
      ],
    },
    {
      heading: 'Services',
      items: [
        {
          tab: 'services',
          label: 'Service Hub',
          icon: Activity,
          badge: serviceProblems,
          title: serviceProblems ? `${serviceProblems} service(s) down` : undefined,
        },
        { tab: 'packs', label: 'Packs', icon: Package },
        { tab: 'access', label: 'Access', icon: Lock },
        { tab: 'catalog', label: 'Catalog', icon: Box },
        { tab: 'deploy', label: 'Deploy', icon: Rocket },
      ],
    },
    {
      heading: 'Apps',
      items: [
        { tab: 'ai', label: 'AI Lab', icon: BrainCircuit },
        { tab: 'agents', label: 'Agents', icon: Bot },
        { tab: 'ml', label: 'ML Studio', icon: Network },
        { tab: 'homeassistant', label: 'Home Assistant', icon: House },
        { tab: 'media', label: 'Media', icon: Clapperboard },
      ],
    },
  ];

  const go = (tab: Tab) => {
    setActiveTab(tab);
    setMobileOpen(false);
  };

  // On small screens the drawer always shows labels; collapsing only applies from md up.
  const narrow = collapsed && !mobileOpen;

  const renderItem = (item: NavItem) => {
    const active = activeTab === item.tab;
    const Icon = item.icon;
    const isDeploy = item.tab === 'deploy';
    const stateClass = active
      ? isDeploy
        ? 'bg-gradient-to-r from-cyan-500 to-emerald-600 text-white shadow-md shadow-emerald-500/20'
        : 'bg-cyan-500/10 text-cyan-400 border-cyan-500/30'
      : isDeploy
        ? 'text-emerald-400 hover:bg-emerald-500/10'
        : 'text-gray-400 hover:text-gray-200 hover:bg-dark-700';

    return (
      <button
        key={item.tab}
        onClick={() => go(item.tab)}
        title={item.title ?? (narrow ? item.label : undefined)}
        aria-current={active ? 'page' : undefined}
        className={`relative w-full flex items-center gap-3 rounded-lg border border-transparent text-sm font-medium transition-colors ${
          narrow ? 'md:justify-center md:px-0' : ''
        } px-3 py-2 ${stateClass}`}
      >
        <Icon className="w-4 h-4 flex-shrink-0" />
        <span className={`flex-1 text-left whitespace-nowrap ${narrow ? 'md:hidden' : ''}`}>{item.label}</span>
        {item.count !== undefined && (
          <span className={`text-xs text-gray-500 ${narrow ? 'md:hidden' : ''}`}>{item.count}</span>
        )}
        {!!item.badge && item.badge > 0 && (
          <span
            className={`min-w-4 h-4 px-1 rounded-full bg-rose-500 text-white text-[10px] leading-4 text-center ${
              narrow ? 'md:absolute md:top-0.5 md:right-1' : ''
            }`}
          >
            {item.badge}
          </span>
        )}
        {item.dot && (
          <span
            className={`w-2 h-2 rounded-full bg-rose-500 animate-pulse ${narrow ? 'md:absolute md:top-1.5 md:right-2' : ''}`}
          />
        )}
      </button>
    );
  };

  return (
    <>
      {/* Mobile top bar */}
      <div className="md:hidden sticky top-0 z-40 flex items-center justify-between h-14 px-4 bg-dark-800 border-b border-dark-700">
        <button
          onClick={() => setMobileOpen(true)}
          className="p-2 -ml-2 rounded-lg text-gray-300 hover:bg-dark-700"
          aria-label="Open menu"
        >
          <Menu className="w-5 h-5" />
        </button>
        <span className="text-base font-bold tracking-tight text-white">HomeOrch</span>
        <span className="w-9" />
      </div>

      {/* Mobile backdrop */}
      {mobileOpen && (
        <div className="md:hidden fixed inset-0 z-40 bg-black/60" onClick={() => setMobileOpen(false)} />
      )}

      <aside
        className={`fixed md:sticky top-0 left-0 z-50 h-screen flex-shrink-0 flex flex-col bg-dark-800 border-r border-dark-700 transition-[width,transform] duration-200 w-64 ${
          mobileOpen ? 'translate-x-0' : '-translate-x-full'
        } md:translate-x-0 ${collapsed ? 'md:w-16' : 'md:w-60'}`}
      >
        {/* Logo */}
        <div className={`flex items-center h-16 px-3 border-b border-dark-700 ${narrow ? 'md:justify-center' : ''}`}>
          <button className="flex items-center gap-3 min-w-0" onClick={() => go('topology')}>
            <div className="p-2 bg-gradient-to-tr from-cyan-600 to-emerald-500 rounded-lg text-white shadow-lg shadow-cyan-500/20 flex-shrink-0">
              <Server className="w-5 h-5" />
            </div>
            <div className={`text-left min-w-0 ${narrow ? 'md:hidden' : ''}`}>
              <span className="block text-lg font-bold tracking-tight text-white leading-tight">HomeOrch</span>
              <span className="block text-xs text-gray-400 whitespace-nowrap">Homelab Orchestrator</span>
            </div>
          </button>
          <button
            onClick={() => setMobileOpen(false)}
            className="md:hidden ml-auto p-2 rounded-lg text-gray-400 hover:bg-dark-700"
            aria-label="Close menu"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Navigation */}
        <nav className="flex-1 overflow-y-auto px-2 py-4 space-y-5">
          {sections.map((section, i) => (
            <div key={section.heading} className="space-y-1">
              <div
                className={`px-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-gray-500 ${
                  narrow ? 'md:hidden' : ''
                }`}
              >
                {section.heading}
              </div>
              {narrow && i > 0 && <div className="hidden md:block mx-3 mb-2 border-t border-dark-700" />}
              {section.items.map(renderItem)}
            </div>
          ))}
        </nav>

        {/* Fleet status */}
        <div className={`px-3 py-3 border-t border-dark-700 space-y-1.5 text-xs ${narrow ? 'md:hidden' : ''}`}>
          <div className="flex items-center gap-2 text-gray-400">
            <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
            <span>Fleet</span>
            <span className="ml-auto text-gray-200 font-semibold">
              {onlineCount}/{totalNodes} online
            </span>
          </div>
          <div className="flex items-center gap-2 text-gray-400">
            <ShieldCheck className="w-3.5 h-3.5 text-cyan-400" />
            <span>Active services</span>
            <span className="ml-auto text-cyan-400 font-semibold">{activeServicesCount}</span>
          </div>
        </div>

        {/* Collapse toggle (desktop only) */}
        <button
          onClick={() => setCollapsed((c) => !c)}
          className="hidden md:flex items-center justify-center gap-2 h-10 border-t border-dark-700 text-xs text-gray-500 hover:text-gray-200 hover:bg-dark-700"
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        >
          {collapsed ? <ChevronsRight className="w-4 h-4" /> : <><ChevronsLeft className="w-4 h-4" /><span>Collapse</span></>}
        </button>
      </aside>
    </>
  );
};
