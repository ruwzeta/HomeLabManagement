import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  Check,
  Copy,
  Download,
  Globe,
  Loader2,
  Lock,
  LockOpen,
  Play,
  RefreshCw,
  Router,
  Save,
  ShieldCheck,
  X,
} from 'lucide-react';
import { api } from '../api';
import type {
  AccessRoute,
  AccessView,
  DnsPlan,
  ExposureReport,
  ExposureSeverity,
  LoginKind,
} from '../types';

const card = 'rounded-2xl bg-dark-800 border border-dark-700';
const btn =
  'flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
const btnPrimary = `${btn} bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20`;
const inputCls =
  'w-full px-3 py-1.5 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200 focus:outline-none focus:border-cyan-500';
const pill = 'text-[10px] px-1.5 py-0.5 rounded-full border whitespace-nowrap';

const SEVERITY: Record<ExposureSeverity, { label: string; cls: string }> = {
  critical: { label: 'Critical', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/40' },
  high: { label: 'High', cls: 'bg-orange-500/15 text-orange-300 border-orange-500/40' },
  medium: { label: 'Medium', cls: 'bg-amber-500/10 text-amber-300 border-amber-500/30' },
  low: { label: 'Low', cls: 'bg-sky-500/10 text-sky-300 border-sky-500/30' },
  info: { label: 'Info', cls: 'bg-dark-900 text-gray-400 border-dark-600' },
};

const LOGIN: Record<LoginKind, { label: string; cls: string }> = {
  yes: { label: 'Own login', cls: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30' },
  optional: { label: 'Login off', cls: 'bg-amber-500/10 text-amber-300 border-amber-500/30' },
  no: { label: 'No login', cls: 'bg-rose-500/10 text-rose-300 border-rose-500/30' },
  unknown: { label: 'Login ?', cls: 'bg-dark-900 text-gray-400 border-dark-600' },
};

type Section = 'exposure' | 'names' | 'dns';

const ago = (iso?: string | null) => {
  if (!iso) return '';
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 90) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
};

const Banner: React.FC<{ kind: 'error' | 'ok'; text: string; onClose: () => void }> = ({ kind, text, onClose }) => (
  <div
    className={`p-3 rounded-xl text-xs flex items-start gap-2 border ${
      kind === 'error'
        ? 'bg-rose-950/40 border-rose-800 text-rose-300'
        : 'bg-emerald-950/30 border-emerald-800/60 text-emerald-300'
    }`}
  >
    {kind === 'error' ? <AlertCircle className="w-4 h-4 shrink-0" /> : <Check className="w-4 h-4 shrink-0" />}
    <span className="flex-1 whitespace-pre-wrap">{text}</span>
    <button onClick={onClose} aria-label="Dismiss">
      <X className="w-3.5 h-3.5" />
    </button>
  </div>
);

export const Access: React.FC = () => {
  const [section, setSection] = useState<Section>('exposure');
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const tabs: { id: Section; label: string; icon: React.ElementType }[] = [
    { id: 'exposure', label: 'Exposure audit', icon: ShieldCheck },
    { id: 'names', label: 'Names & HTTPS', icon: Lock },
    { id: 'dns', label: 'DNS records', icon: Globe },
  ];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-white flex items-center gap-3">
          <ShieldCheck className="w-6 h-6 text-cyan-400" />
          Access
        </h1>
        <p className="text-sm text-gray-400 mt-1">
          What your machines answer on and who can reach it, plus a home name with HTTPS for every service.
        </p>
      </div>

      <div className="flex gap-1 p-1 rounded-xl bg-dark-800 border border-dark-700 w-full sm:w-fit overflow-x-auto">
        {tabs.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            onClick={() => setSection(id)}
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium whitespace-nowrap ${
              section === id ? 'bg-cyan-500/15 text-cyan-300' : 'text-gray-400 hover:text-gray-200'
            }`}
          >
            <Icon className="w-3.5 h-3.5" /> {label}
          </button>
        ))}
      </div>

      {error && <Banner kind="error" text={error} onClose={() => setError(null)} />}
      {notice && <Banner kind="ok" text={notice} onClose={() => setNotice(null)} />}

      {section === 'exposure' && <ExposurePanel onError={setError} />}
      {section === 'names' && <NamesPanel onError={setError} onNotice={setNotice} />}
      {section === 'dns' && <DnsPanel onError={setError} onNotice={setNotice} />}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Exposure audit
// ---------------------------------------------------------------------------

const ExposurePanel: React.FC<{ onError: (e: string) => void }> = ({ onError }) => {
  const [report, setReport] = useState<ExposureReport | null>(null);
  const [running, setRunning] = useState(false);
  const [routerCheck, setRouterCheck] = useState(true);
  const [showPorts, setShowPorts] = useState(false);
  const [hideInfo, setHideInfo] = useState(true);

  useEffect(() => {
    api.getExposure().then(setReport).catch((e) => onError(e.message));
  }, [onError]);

  const run = async () => {
    setRunning(true);
    try {
      setReport(await api.runExposure(routerCheck));
    } catch (e: any) {
      onError(e.message);
    } finally {
      setRunning(false);
    }
  };

  const findings = (report?.findings || []).filter((f) => !hideInfo || f.severity !== 'info');
  const infoCount = report?.counts.info || 0;

  return (
    <div className="space-y-4">
      <div className={`${card} p-4 flex flex-col md:flex-row md:items-center gap-3`}>
        <div className="flex-1 text-xs text-gray-400">
          {report ? (
            <>
              Last checked {ago(report.checked_at)}. Reads every machine's published ports and listening sockets, and
              asks the router which ports it forwards.
            </>
          ) : (
            <>No audit yet. It reads every machine's published ports and listening sockets, and asks the router which ports it forwards.</>
          )}
        </div>
        <label className="flex items-center gap-1.5 text-xs text-gray-400 whitespace-nowrap">
          <input type="checkbox" checked={routerCheck} onChange={(e) => setRouterCheck(e.target.checked)} />
          Ask the router too
        </label>
        <button onClick={run} disabled={running} className={btnPrimary}>
          {running ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />} Run audit
        </button>
      </div>

      {report && (
        <>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            {(['critical', 'high', 'medium', 'low'] as ExposureSeverity[]).map((s) => (
              <span key={s} className={`${pill} text-xs px-2.5 py-1 ${SEVERITY[s].cls}`}>
                {report.counts[s] || 0} {SEVERITY[s].label.toLowerCase()}
              </span>
            ))}
            {infoCount > 0 && (
              <label className="flex items-center gap-1.5 text-gray-400 ml-1">
                <input type="checkbox" checked={hideInfo} onChange={(e) => setHideInfo(e.target.checked)} />
                Hide {infoCount} note{infoCount === 1 ? '' : 's'}
              </label>
            )}
          </div>

          <div className={`${card} p-4 flex items-start gap-3`}>
            <Router className={`w-5 h-5 shrink-0 ${report.router.reachable ? 'text-amber-300' : 'text-gray-500'}`} />
            <div className="text-xs">
              <div className="text-gray-200 font-medium">Router</div>
              <div className="text-gray-400 mt-0.5">{report.router.detail}</div>
            </div>
          </div>

          {findings.length === 0 ? (
            <div className={`${card} p-6 text-center text-sm text-emerald-300`}>Nothing to fix.</div>
          ) : (
            <div className="space-y-2">
              {findings.map((f, i) => (
                <div key={i} className={`${card} p-4`}>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={`${pill} ${SEVERITY[f.severity].cls}`}>{SEVERITY[f.severity].label}</span>
                    <span className="text-sm text-gray-100 font-medium">{f.title}</span>
                    <span className="text-[11px] text-gray-500 ml-auto">
                      {[f.node_name, f.port ? `port ${f.port}` : '', f.bind === 'internet' ? 'internet' : '']
                        .filter(Boolean)
                        .join(' · ')}
                    </span>
                  </div>
                  <p className="text-xs text-gray-400 mt-1.5">{f.detail}</p>
                  {f.fix && <p className="text-xs text-cyan-300/90 mt-1">{f.fix}</p>}
                </div>
              ))}
            </div>
          )}

          <div className={card}>
            <button
              onClick={() => setShowPorts((v) => !v)}
              className="w-full flex items-center justify-between p-4 text-xs text-gray-300"
            >
              <span>Everything that answers on the network ({report.ports.length} ports)</span>
              <span className="text-gray-500">{showPorts ? 'Hide' : 'Show'}</span>
            </button>
            {showPorts && (
              <div className="overflow-x-auto border-t border-dark-700">
                <table className="w-full text-xs">
                  <thead className="text-gray-500 text-left">
                    <tr>
                      <th className="px-4 py-2 font-medium">Machine</th>
                      <th className="px-4 py-2 font-medium">Port</th>
                      <th className="px-4 py-2 font-medium">Reachable from</th>
                      <th className="px-4 py-2 font-medium">What</th>
                      <th className="px-4 py-2 font-medium">Login</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.ports.map((p, i) => (
                      <tr key={i} className="border-t border-dark-700/60 text-gray-300">
                        <td className="px-4 py-2">{p.node_name}</td>
                        <td className="px-4 py-2 font-mono">
                          {p.port}/{p.protocol}
                        </td>
                        <td className="px-4 py-2">
                          {p.bind === 'internet' ? (
                            <span className="text-rose-300">Internet (router)</span>
                          ) : p.bind === '0.0.0.0' ? (
                            'Whole network'
                          ) : (
                            p.bind
                          )}
                        </td>
                        <td className="px-4 py-2">
                          {p.owner || <span className="text-gray-500">unknown</span>}
                          {p.proxied && <span className={`${pill} ml-2 ${LOGIN.yes.cls}`}>HTTPS name</span>}
                        </td>
                        <td className="px-4 py-2">
                          {p.source === 'host' && !p.service_id ? (
                            <span className="text-gray-500">n/a</span>
                          ) : (
                            <span className={`${pill} ${LOGIN[p.login].cls}`}>{LOGIN[p.login].label}</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Names & HTTPS
// ---------------------------------------------------------------------------

const label = (route: AccessRoute, domain: string) => route.name.slice(0, route.name.length - domain.length - 1);

const NamesPanel: React.FC<{ onError: (e: string) => void; onNotice: (n: string) => void }> = ({ onError, onNotice }) => {
  const [view, setView] = useState<AccessView | null>(null);
  const [domain, setDomain] = useState('');
  const [tls, setTls] = useState<'internal' | 'off'>('internal');
  const [homeorch, setHomeorch] = useState('');
  const [names, setNames] = useState<Record<string, string>>({});
  const [hidden, setHidden] = useState<string[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [show, setShow] = useState<'caddyfile' | 'hosts' | null>(null);

  const load = useCallback(async () => {
    try {
      const v = await api.getAccess();
      setView(v);
      setDomain(v.config.domain);
      setTls(v.config.tls);
      setHomeorch(v.config.homeorch_upstream);
      setHidden(v.config.hidden);
      setNames(Object.fromEntries(v.routes.map((r) => [r.service_id, label(r, v.config.domain)])));
    } catch (e: any) {
      onError(e.message);
    }
  }, [onError]);

  useEffect(() => {
    load();
  }, [load]);

  const dirty = useMemo(() => {
    if (!view) return false;
    const c = view.config;
    const namesChanged = view.routes.some((r) => (names[r.service_id] || '') !== label(r, c.domain));
    return (
      namesChanged ||
      domain !== c.domain ||
      tls !== c.tls ||
      homeorch !== c.homeorch_upstream ||
      hidden.slice().sort().join() !== c.hidden.slice().sort().join()
    );
  }, [view, names, domain, tls, homeorch, hidden]);

  const save = async () => {
    setBusy('save');
    try {
      await api.saveAccessConfig({ domain: domain.trim().toLowerCase(), tls, homeorch_upstream: homeorch.trim(), names, hidden });
      await load();
      onNotice('Saved. Apply to Caddy to put the names to work.');
    } catch (e: any) {
      onError(e.message);
    } finally {
      setBusy(null);
    }
  };

  const apply = async () => {
    setBusy('apply');
    try {
      onNotice((await api.applyAccess()).message);
    } catch (e: any) {
      onError(e.message);
    } finally {
      setBusy(null);
    }
  };

  const copy = (text: string) => {
    navigator.clipboard?.writeText(text).then(() => onNotice('Copied.'));
  };

  if (!view) {
    return (
      <div className="flex items-center gap-2 text-sm text-gray-400">
        <Loader2 className="w-4 h-4 animate-spin" /> Loading…
      </div>
    );
  }

  const enabled = view.routes.filter((r) => !hidden.includes(r.service_id)).length;

  return (
    <div className="space-y-4">
      {view.warnings.map((w) => (
        <div key={w} className="p-3 rounded-xl bg-amber-950/30 border border-amber-800/60 text-amber-200 text-xs flex gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" /> {w}
        </div>
      ))}

      <div className={`${card} p-4 grid grid-cols-1 md:grid-cols-3 gap-3`}>
        <label className="text-xs text-gray-400 space-y-1">
          <span>Domain</span>
          <input className={inputCls} value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="home.arpa" />
        </label>
        <label className="text-xs text-gray-400 space-y-1">
          <span>HTTPS</span>
          <select className={inputCls} value={tls} onChange={(e) => setTls(e.target.value as 'internal' | 'off')}>
            <option value="internal">On, with Caddy's own certificate authority</option>
            <option value="off">Off (plain http names)</option>
          </select>
        </label>
        <label className="text-xs text-gray-400 space-y-1">
          <span>HomeOrch's own address (optional)</span>
          <div className="flex gap-2">
            <input
              className={inputCls}
              value={homeorch}
              onChange={(e) => setHomeorch(e.target.value)}
              placeholder="10.0.0.93:8000"
            />
            <button className={btnNeutral} onClick={() => setHomeorch(window.location.host)} title="Use the address in your browser">
              This one
            </button>
          </div>
        </label>
      </div>

      <div className={`${card} p-4 flex flex-col md:flex-row md:items-center gap-3`}>
        <div className="flex-1 text-xs">
          {view.proxy ? (
            <span className="text-gray-300">
              Caddy runs on <span className="text-white font-medium">{view.proxy.node_name}</span> ({view.proxy.host}). Every
              name below points there.
            </span>
          ) : (
            <span className="text-amber-300">Caddy isn't placed yet, so nothing serves these names.</span>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          <button className={btnNeutral} onClick={save} disabled={!dirty || busy !== null}>
            {busy === 'save' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />} Save
          </button>
          <button className={btnPrimary} onClick={apply} disabled={!view.proxy || dirty || busy !== null}>
            {busy === 'apply' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}{' '}
            Apply to Caddy
          </button>
          {view.proxy && view.config.tls === 'internal' && (
            <a className={btnNeutral} href={api.accessRootCertUrl()} download>
              <Download className="w-3.5 h-3.5" /> Root certificate
            </a>
          )}
        </div>
      </div>

      <div className={`${card} overflow-x-auto`}>
        <table className="w-full text-xs">
          <thead className="text-gray-500 text-left">
            <tr>
              <th className="px-4 py-2 font-medium w-10">On</th>
              <th className="px-4 py-2 font-medium">Service</th>
              <th className="px-4 py-2 font-medium">Name</th>
              <th className="px-4 py-2 font-medium">Goes to</th>
              <th className="px-4 py-2 font-medium">Login</th>
            </tr>
          </thead>
          <tbody>
            {view.routes.map((r) => {
              const on = !hidden.includes(r.service_id);
              return (
                <tr key={r.service_id} className={`border-t border-dark-700/60 ${on ? 'text-gray-200' : 'text-gray-500'}`}>
                  <td className="px-4 py-2">
                    <input
                      type="checkbox"
                      checked={on}
                      onChange={(e) =>
                        setHidden((h) => (e.target.checked ? h.filter((x) => x !== r.service_id) : [...h, r.service_id]))
                      }
                      aria-label={`Serve ${r.service_name}`}
                    />
                  </td>
                  <td className="px-4 py-2">
                    <div>{r.service_name}</div>
                    {r.node_name && <div className="text-[11px] text-gray-500">{r.node_name}</div>}
                  </td>
                  <td className="px-4 py-2">
                    <div className="flex items-center gap-1 min-w-[220px]">
                      <input
                        className={`${inputCls} max-w-[140px] font-mono`}
                        value={names[r.service_id] ?? ''}
                        onChange={(e) => setNames((n) => ({ ...n, [r.service_id]: e.target.value }))}
                        disabled={!on}
                      />
                      <span className="text-gray-500 font-mono">.{view.config.domain}</span>
                    </div>
                    {on && !dirty && view.proxy && (
                      <a href={r.url} target="_blank" rel="noreferrer" className="text-[11px] text-cyan-400 hover:underline">
                        {r.url}
                      </a>
                    )}
                  </td>
                  <td className="px-4 py-2 font-mono text-gray-400">{r.upstream}</td>
                  <td className="px-4 py-2">
                    <span className={`${pill} ${LOGIN[r.login].cls}`} title={r.note || undefined}>
                      {r.login === 'yes' ? <Lock className="inline w-2.5 h-2.5 mr-0.5" /> : <LockOpen className="inline w-2.5 h-2.5 mr-0.5" />}
                      {LOGIN[r.login].label}
                    </span>
                  </td>
                </tr>
              );
            })}
            {view.routes.length === 0 && (
              <tr>
                <td colSpan={5} className="px-4 py-6 text-center text-gray-500">
                  No placed service has a web page yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <p className="text-[11px] text-gray-500">
        {enabled} name{enabled === 1 ? '' : 's'} on. Services marked No login or Login off are open to anyone who can reach the
        name; single sign-on will cover them later.
      </p>

      {view.config.tls === 'internal' && view.proxy && (
        <div className={`${card} p-4 text-xs text-gray-400 space-y-1`}>
          <div className="text-gray-200 font-medium">Trust the certificate once per device</div>
          <div>
            Windows: open the downloaded file, Install Certificate, Local Machine, "Trusted Root Certification Authorities".
          </div>
          <div>Android: Settings, Security, Encryption & credentials, Install a certificate, CA certificate.</div>
          <div>iPhone: open the file, install the profile, then turn it on in Settings, General, About, Certificate Trust Settings.</div>
        </div>
      )}

      <div className="flex flex-wrap gap-2">
        <button className={btnNeutral} onClick={() => setShow(show === 'caddyfile' ? null : 'caddyfile')}>
          {show === 'caddyfile' ? 'Hide' : 'Show'} Caddyfile
        </button>
        <button className={btnNeutral} onClick={() => setShow(show === 'hosts' ? null : 'hosts')} disabled={!view.hosts_file}>
          {show === 'hosts' ? 'Hide' : 'Show'} hosts-file lines
        </button>
      </div>
      {show && (
        <div className={`${card} p-4 relative`}>
          <button
            className={`${btnNeutral} absolute top-3 right-3`}
            onClick={() => copy(show === 'caddyfile' ? view.caddyfile : view.hosts_file)}
          >
            <Copy className="w-3.5 h-3.5" /> Copy
          </button>
          {show === 'hosts' && (
            <p className="text-xs text-gray-400 mb-2 pr-20">
              For a device that doesn't use your home DNS: add these to its hosts file.
            </p>
          )}
          <pre className="text-[11px] text-gray-300 font-mono whitespace-pre overflow-x-auto">
            {show === 'caddyfile' ? view.caddyfile : view.hosts_file}
          </pre>
        </div>
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// DNS records
// ---------------------------------------------------------------------------

const ACTION: Record<string, string> = {
  add: 'text-emerald-300',
  change: 'text-amber-300',
  remove: 'text-rose-300',
  keep: 'text-gray-500',
  conflict: 'text-orange-300',
};

const DnsPanel: React.FC<{ onError: (e: string) => void; onNotice: (n: string) => void }> = ({ onError, onNotice }) => {
  const [plan, setPlan] = useState<DnsPlan | null>(null);
  const [loading, setLoading] = useState(false);
  const [applying, setApplying] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setProblem(null);
    try {
      setPlan(await api.getDnsPlan());
    } catch (e: any) {
      setProblem(e.message);
      setPlan(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const apply = async () => {
    setApplying(true);
    try {
      const done = await api.applyDns();
      setPlan(done);
      onNotice(done.message);
      await load();
    } catch (e: any) {
      onError(e.message);
    } finally {
      setApplying(false);
    }
  };

  const pending = (plan?.changes || []).filter((c) => c.action !== 'keep' && c.action !== 'conflict').length;

  return (
    <div className="space-y-4">
      <div className={`${card} p-4 flex flex-col md:flex-row md:items-center gap-3`}>
        <p className="flex-1 text-xs text-gray-400">
          Adds each name to AdGuard Home as a DNS rewrite to Caddy's machine. HomeOrch only changes or removes records it
          added itself.
        </p>
        <div className="flex gap-2">
          <button className={btnNeutral} onClick={load} disabled={loading}>
            {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />} Compare
          </button>
          <button className={btnPrimary} onClick={apply} disabled={!pending || applying}>
            {applying ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Check className="w-3.5 h-3.5" />} Apply{' '}
            {pending ? `${pending} change${pending === 1 ? '' : 's'}` : ''}
          </button>
        </div>
      </div>
      {problem && (
        <div className="p-3 rounded-xl bg-amber-950/30 border border-amber-800/60 text-amber-200 text-xs flex gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" /> {problem}
        </div>
      )}
      {plan && (
        <div className={`${card} overflow-x-auto`}>
          <table className="w-full text-xs">
            <thead className="text-gray-500 text-left">
              <tr>
                <th className="px-4 py-2 font-medium">Change</th>
                <th className="px-4 py-2 font-medium">Name</th>
                <th className="px-4 py-2 font-medium">Answer</th>
              </tr>
            </thead>
            <tbody>
              {plan.changes.map((c) => (
                <tr key={`${c.action}-${c.domain}-${c.answer}`} className="border-t border-dark-700/60">
                  <td className={`px-4 py-2 capitalize ${ACTION[c.action]}`}>
                    {c.action === 'keep' ? 'Up to date' : c.action === 'conflict' ? 'Taken' : c.action}
                  </td>
                  <td className="px-4 py-2 font-mono text-gray-200">{c.domain}</td>
                  <td className="px-4 py-2 font-mono text-gray-400">
                    {c.action === 'conflict'
                      ? `${c.old_answer} (someone else's record; change it in AdGuard Home to ${c.answer})`
                      : `${c.old_answer ? `${c.old_answer} → ` : ''}${c.answer}`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {plan.other_records > 0 && (
            <p className="px-4 py-3 text-[11px] text-gray-500 border-t border-dark-700/60">
              {plan.other_records} other record{plan.other_records === 1 ? '' : 's'} under this domain weren't made by HomeOrch
              and stay as they are.
            </p>
          )}
        </div>
      )}
    </div>
  );
};
