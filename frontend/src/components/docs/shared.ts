import {
  Router, RadioTower, Network, Wifi, Shield, Server, HardDrive, Monitor, Laptop, Boxes, Smartphone, Tablet, Tv,
  Gamepad2, Lightbulb, Printer, BatteryCharging, CircleHelp,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import type { DocDeviceInput, DocEntry, DocFields, DocKind, IpAssignment, LinkType } from '../../types';

export const card = 'rounded-2xl bg-dark-800 border border-dark-700';
const btn =
  'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
export const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
export const btnPrimary = `${btn} bg-cyan-600 border-cyan-500 text-white hover:bg-cyan-500`;
export const btnDanger = `${btn} bg-dark-900 border-rose-800 text-rose-300 hover:bg-rose-950/40`;
export const inputCls =
  'w-full px-3 py-1.5 rounded-lg bg-dark-900 border border-dark-600 text-sm text-gray-200 placeholder-gray-600 focus:outline-none focus:border-cyan-500';
export const labelCls = 'block text-[11px] font-semibold uppercase tracking-wider text-gray-500 mb-1';

export const KINDS: { id: DocKind; label: string; icon: LucideIcon }[] = [
  { id: 'router', label: 'Router', icon: Router },
  { id: 'modem', label: 'Modem', icon: RadioTower },
  { id: 'switch', label: 'Switch', icon: Network },
  { id: 'access_point', label: 'Access point', icon: Wifi },
  { id: 'firewall', label: 'Firewall', icon: Shield },
  { id: 'server', label: 'Server', icon: Server },
  { id: 'nas', label: 'NAS', icon: HardDrive },
  { id: 'desktop', label: 'Desktop', icon: Monitor },
  { id: 'laptop', label: 'Laptop', icon: Laptop },
  { id: 'vm', label: 'Virtual machine', icon: Boxes },
  { id: 'phone', label: 'Phone', icon: Smartphone },
  { id: 'tablet', label: 'Tablet', icon: Tablet },
  { id: 'tv', label: 'TV', icon: Tv },
  { id: 'console', label: 'Console', icon: Gamepad2 },
  { id: 'iot', label: 'Smart home', icon: Lightbulb },
  { id: 'printer', label: 'Printer', icon: Printer },
  { id: 'ups', label: 'UPS', icon: BatteryCharging },
  { id: 'other', label: 'Other', icon: CircleHelp },
];
const KIND_BY_ID = Object.fromEntries(KINDS.map((k) => [k.id, k]));
export const kindOf = (kind: DocKind) => KIND_BY_ID[kind] ?? KIND_BY_ID.other;

export const ASSIGNMENTS: { id: IpAssignment; label: string }[] = [
  { id: 'static', label: 'Static' },
  { id: 'reserved', label: 'DHCP reservation' },
  { id: 'dhcp', label: 'DHCP (changes)' },
  { id: 'unknown', label: 'Not sure' },
];
export const assignmentLabel = (id: IpAssignment) => ASSIGNMENTS.find((a) => a.id === id)?.label ?? id;

export const LINKS: { id: LinkType; label: string }[] = [
  { id: 'ethernet', label: 'Ethernet' },
  { id: 'wifi', label: 'Wi-Fi' },
  { id: 'virtual', label: 'Virtual' },
  { id: 'other', label: 'Other' },
];

export const EMPTY_FIELDS: DocFields = {
  kind: 'other',
  ip: '',
  mac: '',
  ip_assignment: 'unknown',
  vlan: '',
  connected_to: null,
  link: 'ethernet',
  port: '',
  location: '',
  manufacturer: '',
  model: '',
  serial: '',
  purchase_date: '',
  warranty_until: '',
  specs: '',
  notes: '',
};

const FIELD_KEYS = Object.keys(EMPTY_FIELDS) as (keyof DocFields)[];

export function fieldsOf(entry: DocEntry): DocFields {
  const out = { ...EMPTY_FIELDS } as Record<keyof DocFields, unknown>;
  for (const k of FIELD_KEYS) out[k] = entry[k];
  // An IP borrowed from the node's SSH hostname isn't saved in the docs until it is edited.
  if (entry.ip_source !== 'docs') out.ip = '';
  return out as unknown as DocFields;
}

export function deviceInput(name: string, fields: DocFields): DocDeviceInput {
  return { name, ...fields };
}

export const STATUS_DOT: Record<string, string> = {
  online: 'bg-emerald-500',
  offline: 'bg-rose-500',
  error: 'bg-amber-500',
  untested: 'bg-gray-500',
};

export function makeModel(e: DocEntry): string {
  return [e.manufacturer, e.model].filter(Boolean).join(' ');
}

/** Numeric IPv4 sort key; anything else sorts after. */
export function ipKey(ip: string): number {
  const parts = ip.split('.');
  if (parts.length !== 4) return Number.MAX_SAFE_INTEGER;
  return parts.reduce((acc, p) => acc * 256 + (Number(p) || 0), 0);
}

export function subnetOf(ip: string): string {
  const parts = ip.split('.');
  return parts.length === 4 ? `${parts.slice(0, 3).join('.')}.0/24` : ip.includes(':') ? 'IPv6' : 'Other';
}
