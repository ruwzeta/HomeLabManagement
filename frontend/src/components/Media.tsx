import React, { useCallback, useEffect, useState } from 'react';
import {
  Clapperboard,
  RefreshCw,
  ExternalLink,
  Settings2,
  Loader2,
  AlertCircle,
  X,
  ScanSearch,
  Cpu,
  Cable,
  Check,
  Ban,
  UserPlus,
  Film,
  Tv,
  Pause,
  Play,
} from 'lucide-react';
import { api } from '../api';
import type { MediaConfig, MediaRequest, MediaRequestFilter, MediaStatus, MediaUser } from '../types';

const REFRESH_MS = 15000;

const card = 'rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden';
const cardHeader = 'px-5 py-3 border-b border-dark-700 flex items-center justify-between gap-3';
const cardTitle = 'text-xs font-semibold tracking-wider uppercase text-gray-400';
const btn =
  'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
const btnPrimary = `${btn} bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20`;
const btnDanger = `${btn} bg-rose-500/10 text-rose-300 border-rose-500/30 hover:bg-rose-500/20`;
const inputCls =
  'w-full px-3 py-2 rounded-lg bg-dark-900 border border-dark-600 text-sm text-gray-200 focus:outline-none focus:border-cyan-500';
const row = 'flex items-center gap-3 p-3 rounded-xl bg-dark-900 border border-dark-700';
const pill = 'text-[11px] px-2 py-0.5 rounded-full border';

type Run = (key: string, fn: () => Promise<{ message?: string }>, confirmText?: string) => Promise<void>;

const Spin: React.FC<{ on: boolean; icon: React.ElementType }> = ({ on, icon: Icon }) =>
  on ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Icon className="w-3.5 h-3.5" />;

export const Media: React.FC = () => {
  const [cfg, setCfg] = useState<MediaConfig | null>(null);
  const [status, setStatus] = useState<MediaStatus | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      setStatus(await api.getMediaStatus());
    } catch (err: any) {
      setError(err.message || 'Failed to load media status');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    api
      .getMediaConfig()
      .then((c) => {
        setCfg(c);
        if (!c.has_jellyfin_api_key) setShowSettings(true);
      })
      .catch((err) => setError(err.message));
    refresh();
    const t = setInterval(refresh, REFRESH_MS);
    return () => clearInterval(t);
  }, [refresh]);

  const run: Run = async (key, fn, confirmText) => {
    if (confirmText && !confirm(confirmText)) return;
    setBusy(key);
    setError(null);
    try {
      setNotice((await fn()).message || null);
      await refresh();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(null);
    }
  };

  const jf = status?.jellyfin;
  const js = status?.jellyseerr;
  const seerrReady = !!(js?.reachable && js.initialized && js.has_api_key);

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-3">
            <Clapperboard className="w-6 h-6 text-cyan-400" />
            Media
          </h1>
          <p className="text-sm text-gray-400 mt-1">
            Jellyfin and Jellyseerr: libraries, what is playing, requests, users, and wiring Jellyseerr to Radarr and Sonarr.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {jf?.url && (
            <a href={jf.url} target="_blank" rel="noreferrer" className={btnPrimary}>
              <ExternalLink className="w-3.5 h-3.5" /> Jellyfin
            </a>
          )}
          {js?.url && (
            <a href={js.url} target="_blank" rel="noreferrer" className={btnPrimary}>
              <ExternalLink className="w-3.5 h-3.5" /> Jellyseerr
            </a>
          )}
          <button onClick={() => setShowSettings((v) => !v)} className={btnNeutral}>
            <Settings2 className="w-3.5 h-3.5" /> Settings
          </button>
          <button onClick={refresh} className="p-2 rounded-lg bg-dark-800 border border-dark-700 text-gray-300 hover:bg-dark-700" title="Refresh">
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-start gap-2">
          <AlertCircle className="w-4 h-4 flex-shrink-0 mt-px" />
          <span className="flex-1">{error}</span>
          <button onClick={() => setError(null)}>
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}
      {notice && !error && (
        <div className="p-3 rounded-xl bg-emerald-950/30 border border-emerald-800/60 text-emerald-300 text-xs flex items-center gap-2">
          <span className="flex-1">{notice}</span>
          <button onClick={() => setNotice(null)}>
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {showSettings && cfg && (
        <SettingsCard
          initial={cfg}
          status={status}
          onSave={async (value) => {
            setCfg(await api.saveMediaConfig(value));
            setShowSettings(false);
            setNotice('Saved media settings');
            await refresh();
          }}
        />
      )}

      {!status && !error && (
        <div className="flex items-center gap-2 text-gray-400 text-sm py-12 justify-center">
          <Loader2 className="w-4 h-4 animate-spin" /> Checking Jellyfin and Jellyseerr…
        </div>
      )}

      {status && jf && js && (
        <div className="grid gap-6 lg:grid-cols-2">
          <section className={card}>
            <div className={cardHeader}>
              <h2 className={cardTitle}>Jellyfin{jf.server_name ? ` · ${jf.server_name}` : ''}</h2>
              {jf.reachable && <span className={`${pill} font-mono bg-cyan-950 text-cyan-400 border-cyan-800`}>{jf.version}</span>}
            </div>
            <div className="p-5 space-y-4">
              {!jf.reachable ? (
                <p className="text-sm text-amber-300">{jf.error}</p>
              ) : (
                <>
                  <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm text-gray-300">
                    <span>{jf.counts?.movies} movies</span>
                    <span>{jf.counts?.series} series</span>
                    <span>{jf.counts?.episodes} episodes</span>
                    {jf.update_available && <span className="text-amber-300">Update available</span>}
                    {jf.pending_restart && <span className="text-amber-300">Restart pending</span>}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button disabled={!!busy} onClick={() => run('scan', () => api.scanJellyfinLibrary())} className={btnPrimary}>
                      <Spin on={busy === 'scan'} icon={ScanSearch} /> Scan all libraries
                    </button>
                    <button
                      disabled={!!busy}
                      onClick={() =>
                        run(
                          'transcode',
                          api.setupJellyfinTranscoding,
                          "Turn on hardware transcoding for this node's GPU? This replaces Jellyfin's hardware acceleration settings."
                        )
                      }
                      className={btnNeutral}
                    >
                      <Spin on={busy === 'transcode'} icon={Cpu} /> Use the node's GPU for transcoding
                    </button>
                  </div>
                  {jf.libraries?.length === 0 && <p className="text-sm text-gray-400">No libraries yet. Add them in Jellyfin's dashboard.</p>}
                  {jf.libraries?.map((lib) => (
                    <div key={lib.id} className={row}>
                      {lib.type === 'tvshows' ? <Tv className="w-4 h-4 text-gray-500" /> : <Film className="w-4 h-4 text-gray-500" />}
                      <div className="flex-1 min-w-0">
                        <div className="text-sm text-gray-200 truncate">{lib.name}</div>
                        <div className="text-xs text-gray-500 font-mono truncate">{lib.locations.join(', ')}</div>
                      </div>
                      <button
                        disabled={!!busy || lib.refreshing}
                        onClick={() => run(`scan:${lib.id}`, () => api.scanJellyfinLibrary(lib.id))}
                        className={btnNeutral}
                      >
                        <Spin on={busy === `scan:${lib.id}` || lib.refreshing} icon={ScanSearch} /> {lib.refreshing ? 'Scanning…' : 'Scan'}
                      </button>
                    </div>
                  ))}
                </>
              )}
            </div>
          </section>

          <section className={card}>
            <div className={cardHeader}>
              <h2 className={cardTitle}>Jellyseerr</h2>
              {js.reachable && <span className={`${pill} font-mono bg-cyan-950 text-cyan-400 border-cyan-800`}>{js.version}</span>}
            </div>
            <div className="p-5 space-y-4">
              {!js.reachable ? (
                <p className="text-sm text-amber-300">{js.error}</p>
              ) : (
                <>
                  {js.counts && (
                    <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm text-gray-300">
                      <span className={js.counts.pending ? 'text-amber-300' : ''}>{js.counts.pending} pending</span>
                      <span>{js.counts.approved} approved</span>
                      <span>{js.counts.available ?? 0} available</span>
                      {js.update_available && <span className="text-amber-300">Update available</span>}
                    </div>
                  )}
                  <WireForm needsLogin={!js.has_api_key} initialized={!!js.initialized} busy={busy} run={run} />
                </>
              )}
            </div>
          </section>

          {jf.reachable && <NowPlaying sessions={jf.sessions || []} />}
          {seerrReady && <RequestsCard busy={busy} run={run} />}
          {jf.reachable && <UsersCard busy={busy} run={run} />}
        </div>
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------

const WireForm: React.FC<{ needsLogin: boolean; initialized: boolean; busy: string | null; run: Run }> = ({
  needsLogin,
  initialized,
  busy,
  run,
}) => {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    run('wire', async () => {
      const res = await api.wireMedia(username, password);
      setPassword('');
      return res;
    });
  };

  return (
    <form onSubmit={submit} className="space-y-3">
      <p className="text-xs text-gray-500">
        {initialized ? 'Wire up again' : 'Wire up'} points Jellyseerr at Jellyfin and its libraries, adds Radarr and Sonarr where the planner
        placed them (reading their API keys from the node), and finishes Jellyseerr's setup.
        {needsLogin && ' HomeOrch signs in once with a Jellyfin administrator to get the Jellyseerr API key; the password is not saved.'}
      </p>
      {needsLogin && (
        <div className="grid gap-3 sm:grid-cols-2">
          <input
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="Jellyfin admin username"
            aria-label="Jellyfin admin username"
            autoComplete="off"
            className={inputCls}
          />
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Password"
            aria-label="Jellyfin admin password"
            autoComplete="off"
            className={inputCls}
          />
        </div>
      )}
      <button type="submit" disabled={!!busy || (needsLogin && !(username && password))} className={btnPrimary}>
        <Spin on={busy === 'wire'} icon={Cable} /> {initialized ? 'Wire up again' : 'Wire up Jellyseerr'}
      </button>
    </form>
  );
};

const NowPlaying: React.FC<{ sessions: MediaStatus['jellyfin']['sessions'] & {} }> = ({ sessions }) => (
  <section className={`${card} lg:col-span-2`}>
    <div className={cardHeader}>
      <h2 className={cardTitle}>Now playing</h2>
      <span className="text-xs text-gray-500">{sessions.length} stream(s)</span>
    </div>
    <div className="p-5 space-y-3">
      {sessions.length === 0 && <p className="text-sm text-gray-400">Nobody is watching right now.</p>}
      {sessions.map((s) => {
        const transcoding = s.play_method === 'Transcode';
        return (
          <div key={s.id} className={row}>
            {s.paused ? <Pause className="w-4 h-4 text-gray-500" /> : <Play className="w-4 h-4 text-cyan-400" />}
            <div className="flex-1 min-w-0">
              <div className="text-sm text-gray-200 truncate">{s.title}</div>
              <div className="text-xs text-gray-500 truncate">
                {s.user} · {s.client} on {s.device}
                {transcoding && s.transcode_reasons.length > 0 && ` · ${s.transcode_reasons.join(', ')}`}
              </div>
              {s.progress != null && (
                <div className="mt-1.5 h-1 rounded-full bg-dark-700 overflow-hidden">
                  <div className="h-full bg-cyan-500" style={{ width: `${s.progress}%` }} />
                </div>
              )}
            </div>
            <span
              className={`${pill} ${
                transcoding ? 'bg-amber-500/10 text-amber-300 border-amber-500/30' : 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30'
              }`}
            >
              {transcoding ? `Transcode · ${s.hw_accel ? s.hw_accel.toUpperCase() : 'CPU'}` : s.play_method === 'DirectStream' ? 'Direct stream' : 'Direct play'}
            </span>
          </div>
        );
      })}
    </div>
  </section>
);

// ---------------------------------------------------------------------------

const REQUEST_FILTERS: MediaRequestFilter[] = ['pending', 'approved', 'processing', 'available', 'failed', 'all'];

const RequestsCard: React.FC<{ busy: string | null; run: Run }> = ({ busy, run }) => {
  const [filter, setFilter] = useState<MediaRequestFilter>('pending');
  const [requests, setRequests] = useState<MediaRequest[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRequests((await api.getMediaRequests(filter)).requests);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, [filter]);

  useEffect(() => {
    load();
  }, [load]);

  const act = (r: MediaRequest, action: 'approve' | 'decline') =>
    run(
      `req:${r.id}`,
      async () => {
        const res = await api.mediaRequestAction(r.id, action);
        await load();
        return res;
      },
      action === 'decline' ? `Decline the request for ${r.title}?` : undefined
    );

  return (
    <section className={`${card} lg:col-span-2`}>
      <div className={cardHeader}>
        <h2 className={cardTitle}>Requests</h2>
        <div className="flex items-center gap-2">
          <select
            value={filter}
            onChange={(e) => setFilter(e.target.value as MediaRequestFilter)}
            aria-label="Request filter"
            className="px-2 py-1 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200"
          >
            {REQUEST_FILTERS.map((f) => (
              <option key={f} value={f}>
                {f[0].toUpperCase() + f.slice(1)}
              </option>
            ))}
          </select>
          <button onClick={load} disabled={loading} className={btnNeutral} title="Reload requests">
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>
      <div className="p-5 space-y-3">
        {error && <p className="text-sm text-amber-300">{error}</p>}
        {requests?.length === 0 && <p className="text-sm text-gray-400">No {filter === 'all' ? '' : `${filter} `}requests.</p>}
        {requests?.map((r) => (
          <div key={r.id} className={row}>
            {r.poster ? (
              <img src={r.poster} alt="" className="w-8 h-12 rounded object-cover flex-shrink-0" />
            ) : r.type === 'tv' ? (
              <Tv className="w-4 h-4 text-gray-500" />
            ) : (
              <Film className="w-4 h-4 text-gray-500" />
            )}
            <div className="flex-1 min-w-0">
              <div className="text-sm text-gray-200 truncate">
                {r.title}
                {r.year && <span className="text-gray-500"> ({r.year})</span>}
              </div>
              <div className="text-xs text-gray-500 truncate">
                {r.requested_by || 'Someone'}
                {r.created_at && ` · ${new Date(r.created_at).toLocaleDateString()}`}
                {r.seasons.length > 0 && ` · season ${r.seasons.join(', ')}`}
              </div>
            </div>
            {r.status === 'pending' ? (
              <div className="flex gap-2">
                <button disabled={!!busy} onClick={() => act(r, 'approve')} className={btnPrimary}>
                  <Spin on={busy === `req:${r.id}`} icon={Check} /> Approve
                </button>
                <button disabled={!!busy} onClick={() => act(r, 'decline')} className={btnDanger}>
                  <Ban className="w-3.5 h-3.5" /> Decline
                </button>
              </div>
            ) : (
              <span className={`${pill} bg-dark-700 text-gray-300 border-dark-600`}>{r.status}</span>
            )}
          </div>
        ))}
      </div>
    </section>
  );
};

// ---------------------------------------------------------------------------

const UsersCard: React.FC<{ busy: string | null; run: Run }> = ({ busy, run }) => {
  const [users, setUsers] = useState<MediaUser[] | null>(null);
  const [seerrError, setSeerrError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');

  const load = useCallback(async () => {
    setError(null);
    try {
      const res = await api.getMediaUsers();
      setUsers(res.users);
      setSeerrError(res.jellyseerr_error);
    } catch (err: any) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const act = (key: string, fn: () => Promise<{ message: string }>, confirmText?: string) =>
    run(
      key,
      async () => {
        const res = await fn();
        await load();
        return res;
      },
      confirmText
    );

  const missing = (users || []).filter((u) => u.in_jellyseerr === false && !u.disabled);

  return (
    <section className={`${card} lg:col-span-2`}>
      <div className={cardHeader}>
        <h2 className={cardTitle}>Users</h2>
        {missing.length > 0 && (
          <button
            disabled={!!busy}
            onClick={() => act('import:all', () => api.importMediaUsers(missing.map((u) => u.id)))}
            className={btnPrimary}
          >
            <Spin on={busy === 'import:all'} icon={UserPlus} /> Add {missing.length} to Jellyseerr
          </button>
        )}
      </div>
      <div className="p-5 space-y-3">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            act('create', async () => {
              const res = await api.createMediaUser(name, password);
              setName('');
              setPassword('');
              return res;
            });
          }}
          className="grid gap-3 sm:grid-cols-[1fr_1fr_auto]"
        >
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="New user name" aria-label="New user name" className={inputCls} />
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Password (optional)"
            aria-label="New user password"
            autoComplete="new-password"
            className={inputCls}
          />
          <button type="submit" disabled={!!busy || !name.trim()} className={btnPrimary}>
            <Spin on={busy === 'create'} icon={UserPlus} /> Create
          </button>
        </form>
        {error && <p className="text-sm text-amber-300">{error}</p>}
        {seerrError && <p className="text-xs text-gray-500">Jellyseerr membership unknown: {seerrError}</p>}
        {users?.map((u) => (
          <div key={u.id} className={row}>
            <div className="flex-1 min-w-0">
              <div className="text-sm text-gray-200 truncate flex items-center gap-2">
                {u.name}
                {u.admin && <span className={`${pill} bg-cyan-950 text-cyan-400 border-cyan-800`}>admin</span>}
                {u.disabled && <span className={`${pill} bg-dark-700 text-gray-400 border-dark-600`}>disabled</span>}
                {u.in_jellyseerr && <span className={`${pill} bg-emerald-500/10 text-emerald-300 border-emerald-500/30`}>in Jellyseerr</span>}
              </div>
              <div className="text-xs text-gray-500">
                {u.last_active ? `Last active ${new Date(u.last_active).toLocaleString()}` : 'Never signed in'}
              </div>
            </div>
            {u.in_jellyseerr === false && !u.disabled && (
              <button disabled={!!busy} onClick={() => act(`import:${u.id}`, () => api.importMediaUsers([u.id]))} className={btnNeutral}>
                <Spin on={busy === `import:${u.id}`} icon={UserPlus} /> Add to Jellyseerr
              </button>
            )}
            {!u.admin && (
              <button
                disabled={!!busy}
                onClick={() =>
                  act(
                    `user:${u.id}`,
                    () => api.mediaUserAction(u.id, u.disabled ? 'enable' : 'disable'),
                    u.disabled ? undefined : `Disable ${u.name}? They can't sign in to Jellyfin until you enable them again.`
                  )
                }
                className={u.disabled ? btnPrimary : btnDanger}
              >
                <Spin on={busy === `user:${u.id}`} icon={Ban} /> {u.disabled ? 'Enable' : 'Disable'}
              </button>
            )}
          </div>
        ))}
      </div>
    </section>
  );
};

// ---------------------------------------------------------------------------

const SettingsCard: React.FC<{
  initial: MediaConfig;
  status: MediaStatus | null;
  onSave: (cfg: MediaConfig) => Promise<void>;
}> = ({ initial, status, onSave }) => {
  const [form, setForm] = useState<MediaConfig>({ ...initial, jellyfin_api_key: '', jellyseerr_api_key: '' });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      await onSave(form);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  };

  const field = (label: string, key: keyof MediaConfig, props: React.InputHTMLAttributes<HTMLInputElement>) => (
    <label className="space-y-1">
      <span className="text-xs text-gray-400">{label}</span>
      <input
        value={(form[key] as string) || ''}
        onChange={(e) => setForm({ ...form, [key]: e.target.value })}
        autoComplete="off"
        className={inputCls}
        {...props}
      />
    </label>
  );

  return (
    <form onSubmit={submit} className={card}>
      <div className={cardHeader}>
        <h2 className={cardTitle}>Connection</h2>
      </div>
      <div className="p-5 grid gap-4 md:grid-cols-2">
        {field('Jellyfin URL', 'jellyfin_url', {
          placeholder: initial.jellyfin_url ? undefined : status?.jellyfin.url || 'From the planner',
        })}
        {field('Jellyfin API key', 'jellyfin_api_key', {
          type: 'password',
          placeholder: initial.has_jellyfin_api_key ? 'Saved. Leave empty to keep it' : 'Paste a key from Jellyfin',
        })}
        {field('Jellyseerr URL', 'jellyseerr_url', {
          placeholder: initial.jellyseerr_url ? undefined : status?.jellyseerr.url || 'From the planner',
        })}
        {field('Jellyseerr API key', 'jellyseerr_api_key', {
          type: 'password',
          placeholder: initial.has_jellyseerr_api_key ? 'Saved. Leave empty to keep it' : 'Optional: Wire up fetches it',
        })}
        <p className="md:col-span-2 text-xs text-gray-500">
          Leave the URLs empty to use the node and port the planner gave each service. Create the Jellyfin key in Jellyfin: Dashboard →
          API Keys → +. Keys are stored by HomeOrch and never sent back to the browser.
        </p>
        {error && <p className="md:col-span-2 text-xs text-rose-300">{error}</p>}
        <div className="md:col-span-2 flex justify-end">
          <button type="submit" disabled={saving} className={btnPrimary}>
            {saving && <Loader2 className="w-3.5 h-3.5 animate-spin" />} Save
          </button>
        </div>
      </div>
    </form>
  );
};
