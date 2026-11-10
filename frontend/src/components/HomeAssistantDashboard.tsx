import React, { useCallback, useEffect, useState } from 'react';
import {
  Lightbulb,
  ToggleLeft,
  Fan,
  Cast,
  Play,
  Pause,
  SkipBack,
  SkipForward,
  Volume2,
  VolumeX,
  Power,
  Sparkles,
  Gauge,
  Loader2,
  Search,
  Plus,
  CloudSun,
  Workflow,
  Check,
} from 'lucide-react';
import { api } from '../api';
import type { HomeAssistantAutomationPreset, HomeAssistantEntity } from '../types';

const REFRESH_MS = 5000;
const OFF = new Set(['off', 'unavailable', 'unknown', 'idle', 'standby']);

const card = 'rounded-2xl bg-dark-800 border border-dark-700 overflow-hidden lg:col-span-2';
const cardHeader = 'px-5 py-3 border-b border-dark-700 flex items-center justify-between gap-3';
const cardTitle = 'text-xs font-semibold tracking-wider uppercase text-gray-400';
const btn =
  'flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border disabled:opacity-50 disabled:cursor-not-allowed';
const btnNeutral = `${btn} bg-dark-900 border-dark-600 text-gray-300 hover:bg-dark-700`;
const btnPrimary = `${btn} bg-cyan-500/10 text-cyan-300 border-cyan-500/30 hover:bg-cyan-500/20`;
const iconBtn = 'p-2 rounded-lg bg-dark-900 border border-dark-600 text-gray-300 hover:bg-dark-700 disabled:opacity-50';
const inputCls =
  'px-3 py-1.5 rounded-lg bg-dark-900 border border-dark-600 text-xs text-gray-200 focus:outline-none focus:border-cyan-500';

const TOGGLE_ICONS: Record<string, React.FC<{ className?: string }>> = {
  light: Lightbulb,
  fan: Fan,
  switch: ToggleLeft,
  input_boolean: ToggleLeft,
};

const CAST_TYPES = [
  ['video/mp4', 'Video'],
  ['audio/mp3', 'Audio'],
  ['image/jpeg', 'Image'],
] as const;

type Call = (domain: string, service: string, data?: Record<string, unknown>) => Promise<void>;

/** Range input that only calls HA when the user lets go, not on every pixel of the drag. */
const Slider: React.FC<{ value: number; onCommit: (v: number) => void; label: string }> = ({ value, onCommit, label }) => {
  const commit = (e: React.SyntheticEvent<HTMLInputElement>) => onCommit(Number(e.currentTarget.value));
  return (
    <input
      key={value}
      type="range"
      min={0}
      max={100}
      defaultValue={value}
      aria-label={label}
      onPointerUp={commit}
      onKeyUp={commit}
      className="w-full accent-cyan-400"
    />
  );
};

export const HomeAssistantDashboard: React.FC<{ haUrl: string; onError: (msg: string) => void; onNotice: (msg: string) => void }> = ({
  haUrl,
  onError,
  onNotice,
}) => {
  const [entities, setEntities] = useState<HomeAssistantEntity[] | null>(null);
  const [filter, setFilter] = useState('');
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setEntities((await api.getHomeAssistantEntities()).entities);
    } catch (err: any) {
      onError(err.message);
    }
  }, [onError]);

  useEffect(() => {
    load();
    const t = setInterval(load, REFRESH_MS);
    return () => clearInterval(t);
  }, [load]);

  const callFor =
    (entity_id: string): Call =>
    async (domain, service, data = {}) => {
      setBusy(entity_id);
      try {
        await api.callHomeAssistantService(domain, service, { entity_id, ...data });
        await load();
      } catch (err: any) {
        onError(err.message);
      } finally {
        setBusy(null);
      }
    };

  if (!entities) {
    return (
      <section className={card}>
        <div className="flex items-center gap-2 text-gray-400 text-sm py-8 justify-center">
          <Loader2 className="w-4 h-4 animate-spin" /> Loading devices…
        </div>
      </section>
    );
  }

  const q = filter.trim().toLowerCase();
  const shown = q ? entities.filter((e) => e.name.toLowerCase().includes(q) || e.entity_id.includes(q)) : entities;
  const by = (...domains: string[]) => shown.filter((e) => domains.includes(e.domain));
  const media = by('media_player');
  const toggles = by('light', 'switch', 'fan', 'input_boolean');
  const automations = by('automation');
  const actions = by('scene', 'script');
  const sensors = by('sensor', 'binary_sensor').filter((e) => e.state !== 'unavailable');
  const weather = by('weather');

  const setupWeather = async () => {
    setBusy('weather');
    try {
      onNotice((await api.setupHomeAssistantWeather()).message);
      await load();
    } catch (err: any) {
      onError(err.message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <>
      <section className={card}>
        <div className={cardHeader}>
          <h2 className={cardTitle}>Weather · Environment Canada</h2>
          {weather.length === 0 && (
            <button onClick={setupWeather} disabled={busy === 'weather'} className={btnPrimary}>
              {busy === 'weather' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Plus className="w-3.5 h-3.5" />} Add
              Environment Canada
            </button>
          )}
        </div>
        <div className="p-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {weather.length === 0 && (
            <p className="text-sm text-gray-400 sm:col-span-2 lg:col-span-4">
              No weather yet. Click <span className="text-gray-200">Add Environment Canada</span> to add current conditions from the
              weather station nearest your Home Assistant home location; its alert, AQHI and UV sensors show under Sensors.
            </p>
          )}
          {weather.map((e) => {
            const a = e.attributes;
            return (
              <div key={e.entity_id} className="p-4 rounded-xl bg-dark-900 border border-dark-700 flex items-center gap-3">
                <CloudSun className="w-8 h-8 text-cyan-300 flex-shrink-0" />
                <div className="flex-1 min-w-0">
                  <div className="text-xs text-gray-400 truncate" title={e.entity_id}>
                    {e.name}
                  </div>
                  <div className="text-2xl text-gray-100 font-mono">
                    {a.temperature ?? '–'}
                    {a.temperature_unit ?? ''}
                  </div>
                  <div className="text-xs text-gray-400 truncate">
                    {e.state.replace(/-/g, ' ')}
                    {a.humidity != null && ` · ${a.humidity}% humidity`}
                    {a.wind_speed != null && ` · wind ${a.wind_speed} ${a.wind_speed_unit ?? ''}`}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <section className={card}>
        <div className={cardHeader}>
          <h2 className={cardTitle}>Media · Chromecast</h2>
          <div className="flex items-center gap-2">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-gray-500 absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="Filter devices"
                aria-label="Filter devices"
                className={`${inputCls} pl-8 w-40`}
              />
            </div>
            <CastSetup onError={onError} onNotice={(m) => (onNotice(m), load())} />
          </div>
        </div>
        <div className="p-5 grid gap-4 md:grid-cols-2">
          {media.length === 0 && (
            <p className="text-sm text-gray-400 md:col-span-2">
              No media players yet. Click <span className="text-gray-200">Add Chromecast</span> to turn on Home Assistant's Google
              Cast integration; Chromecasts on your network then show up here.
            </p>
          )}
          {media.map((e) => (
            <MediaCard key={e.entity_id} entity={e} haUrl={haUrl} busy={busy === e.entity_id} call={callFor(e.entity_id)} />
          ))}
        </div>
      </section>

      {toggles.length > 0 && (
        <section className={card}>
          <div className={cardHeader}>
            <h2 className={cardTitle}>Lights &amp; switches</h2>
          </div>
          <div className="p-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {toggles.map((e) => {
              const Icon = TOGGLE_ICONS[e.domain];
              const on = e.state === 'on';
              const call = callFor(e.entity_id);
              return (
                <div
                  key={e.entity_id}
                  className={`p-3 rounded-xl border space-y-2 ${on ? 'bg-amber-500/10 border-amber-500/30' : 'bg-dark-900 border-dark-700'}`}
                >
                  <button
                    disabled={busy === e.entity_id || e.state === 'unavailable'}
                    onClick={() => call(e.domain, 'toggle')}
                    className="w-full flex items-center gap-2 text-left disabled:opacity-50"
                    aria-pressed={on}
                  >
                    <Icon className={`w-4 h-4 flex-shrink-0 ${on ? 'text-amber-300' : 'text-gray-500'}`} />
                    <span className="flex-1 text-sm text-gray-200 truncate">{e.name}</span>
                    <span className="text-[11px] text-gray-400">{e.state}</span>
                  </button>
                  {e.domain === 'light' && on && e.attributes.brightness != null && (
                    <Slider
                      label={`${e.name} brightness`}
                      value={Math.round((e.attributes.brightness / 255) * 100)}
                      onCommit={(v) => call('light', 'turn_on', { brightness_pct: v })}
                    />
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}

      <AutomationsSection
        automations={automations}
        busy={busy}
        callFor={callFor}
        onError={onError}
        onNotice={onNotice}
        onReload={load}
      />

      {actions.length > 0 && (
        <section className={card}>
          <div className={cardHeader}>
            <h2 className={cardTitle}>Scenes &amp; scripts</h2>
          </div>
          <div className="p-5 flex flex-wrap gap-2">
            {actions.map((e) => (
              <button
                key={e.entity_id}
                disabled={busy === e.entity_id}
                onClick={() => callFor(e.entity_id)(e.domain, 'turn_on')}
                className={btnNeutral}
              >
                {busy === e.entity_id ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
                {e.name}
              </button>
            ))}
          </div>
        </section>
      )}

      {sensors.length > 0 && (
        <section className={card}>
          <div className={cardHeader}>
            <h2 className={cardTitle}>Sensors</h2>
          </div>
          <div className="p-5 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
            {sensors.map((e) => (
              <div key={e.entity_id} className="p-3 rounded-xl bg-dark-900 border border-dark-700 flex items-center gap-2">
                <Gauge className="w-4 h-4 text-gray-500 flex-shrink-0" />
                <span className="flex-1 text-xs text-gray-400 truncate" title={e.entity_id}>
                  {e.name}
                </span>
                <span className="text-sm text-gray-100 font-mono">
                  {e.state}
                  {e.attributes.unit_of_measurement ? ` ${e.attributes.unit_of_measurement}` : ''}
                </span>
              </div>
            ))}
          </div>
        </section>
      )}
    </>
  );
};

// ---------------------------------------------------------------------------

const AutomationsSection: React.FC<{
  automations: HomeAssistantEntity[];
  busy: string | null;
  callFor: (entity_id: string) => Call;
  onError: (msg: string) => void;
  onNotice: (msg: string) => void;
  onReload: () => Promise<void>;
}> = ({ automations, busy, callFor, onError, onNotice, onReload }) => {
  const [openPresets, setOpenPresets] = useState(false);
  const [presets, setPresets] = useState<HomeAssistantAutomationPreset[] | null>(null);
  const [installing, setInstalling] = useState<string | null>(null);

  const loadPresets = useCallback(async () => {
    try {
      setPresets((await api.getHomeAssistantAutomationPresets()).presets);
    } catch (err: any) {
      onError(err.message);
    }
  }, [onError]);

  const togglePresets = () => {
    const next = !openPresets;
    setOpenPresets(next);
    if (next && !presets) loadPresets();
  };

  const installPreset = async (ids: string[], key: string) => {
    setInstalling(key);
    try {
      const res = await api.installHomeAssistantAutomationPresets(ids);
      onNotice(res.message);
      await Promise.all([loadPresets(), onReload()]);
    } catch (err: any) {
      onError(err.message);
    } finally {
      setInstalling(null);
    }
  };

  return (
    <section className={card}>
      <div className={cardHeader}>
        <div className="flex items-center gap-2">
          <h2 className={cardTitle}>Automations</h2>
          <span className="text-xs text-gray-500 font-mono">{automations.length}</span>
        </div>
        <button onClick={togglePresets} className={btnPrimary}>
          <Workflow className="w-3.5 h-3.5" /> Smart automations
        </button>
      </div>

      <div className="p-5 space-y-4">
        {openPresets && (
          <div className="p-4 rounded-xl bg-dark-900 border border-dark-700 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="text-sm font-medium text-gray-200">Curated Homelab Automations</div>
                <div className="text-xs text-gray-400">
                  Built for your Alectra TOU rates, Barrie Environment Canada weather, Govee climate, presence and Canon printer.
                </div>
              </div>
              <button
                disabled={!!installing}
                onClick={() => installPreset([], 'all')}
                className={btnPrimary}
              >
                {installing === 'all' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Plus className="w-3.5 h-3.5" />}
                Install all 6
              </button>
            </div>

            {!presets ? (
              <div className="flex items-center gap-2 text-xs text-gray-400 py-2">
                <Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading presets…
              </div>
            ) : (
              <div className="grid gap-2 md:grid-cols-2">
                {presets.map((p) => (
                  <div key={p.id} className="p-3 rounded-lg bg-dark-800 border border-dark-700 flex items-start justify-between gap-3">
                    <div className="min-w-0 space-y-1">
                      <div className="flex items-center gap-2">
                        <span className="text-[10px] uppercase tracking-wider px-1.5 py-0.5 rounded bg-cyan-500/10 text-cyan-300 border border-cyan-500/30">
                          {p.category}
                        </span>
                        <span className="text-xs font-medium text-gray-200 truncate">{p.alias}</span>
                      </div>
                      <p className="text-xs text-gray-400">{p.description}</p>
                    </div>
                    <button
                      disabled={!!installing}
                      onClick={() => installPreset([p.id], p.id)}
                      className={p.installed ? btnNeutral : btnPrimary}
                    >
                      {installing === p.id ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : p.installed ? (
                        <Check className="w-3.5 h-3.5 text-emerald-400" />
                      ) : (
                        <Plus className="w-3.5 h-3.5" />
                      )}
                      {p.installed ? 'Update' : 'Install'}
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {automations.length === 0 ? (
          <p className="text-sm text-gray-400">
            No automations found. Click <span className="text-gray-200">Smart automations</span> above to install curated automations
            for Alectra off-peak alerts, Barrie weather warnings, sunset lighting, away mode, and low battery/ink alerts.
          </p>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {automations.map((e) => {
              const on = e.state === 'on';
              const call = callFor(e.entity_id);
              const last = e.attributes.last_triggered;
              return (
                <div
                  key={e.entity_id}
                  className={`p-3 rounded-xl border flex items-center gap-3 ${
                    on ? 'bg-cyan-500/5 border-cyan-500/30' : 'bg-dark-900 border-dark-700'
                  }`}
                >
                  <button
                    disabled={busy === e.entity_id || e.state === 'unavailable'}
                    onClick={() => call('automation', 'toggle')}
                    className="flex-1 min-w-0 text-left disabled:opacity-50"
                    aria-pressed={on}
                  >
                    <div className="flex items-center gap-2">
                      <Workflow className={`w-4 h-4 flex-shrink-0 ${on ? 'text-cyan-300' : 'text-gray-500'}`} />
                      <span className="text-sm text-gray-200 truncate">{e.name}</span>
                    </div>
                    <div className="text-[11px] text-gray-500 mt-0.5 truncate">
                      {e.state}
                      {last ? ` · ran ${String(last).slice(0, 16).replace('T', ' ')}` : ''}
                    </div>
                  </button>
                  <button
                    disabled={busy === e.entity_id}
                    onClick={() => call('automation', 'trigger')}
                    className={btnNeutral}
                    title={`Run ${e.name} now`}
                  >
                    {busy === e.entity_id ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                    Run
                  </button>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
};

const MediaCard: React.FC<{ entity: HomeAssistantEntity; haUrl: string; busy: boolean; call: Call }> = ({
  entity: e,
  haUrl,
  busy,
  call,
}) => {
  const [url, setUrl] = useState('');
  const [type, setType] = useState<string>(CAST_TYPES[0][0]);
  const a = e.attributes;
  const off = OFF.has(e.state);
  const muted = !!a.is_volume_muted;
  const mp = (service: string, data?: Record<string, unknown>) => call('media_player', service, data);

  return (
    <div className="p-4 rounded-xl bg-dark-900 border border-dark-700 space-y-3">
      <div className="flex items-center gap-3">
        {a.entity_picture && !off ? (
          <img src={`${haUrl.replace(/\/$/, '')}${a.entity_picture}`} alt="" className="w-14 h-14 rounded-lg object-cover flex-shrink-0" />
        ) : (
          <div className="w-14 h-14 rounded-lg bg-dark-800 border border-dark-700 flex items-center justify-center flex-shrink-0">
            <Cast className="w-6 h-6 text-gray-500" />
          </div>
        )}
        <div className="flex-1 min-w-0">
          <div className="text-sm text-gray-100 truncate">{e.name}</div>
          <div className="text-xs text-gray-400 truncate">
            {a.media_title ? `${a.media_title}${a.media_artist ? ` · ${a.media_artist}` : ''}` : a.app_name || e.state}
          </div>
        </div>
        {busy && <Loader2 className="w-4 h-4 animate-spin text-gray-400" />}
        <button disabled={busy} onClick={() => mp(off ? 'turn_on' : 'turn_off')} className={iconBtn} title={off ? 'Turn on' : 'Turn off'}>
          <Power className={`w-4 h-4 ${off ? '' : 'text-cyan-300'}`} />
        </button>
      </div>

      <div className="flex items-center gap-2">
        <button disabled={busy || off} onClick={() => mp('media_previous_track')} className={iconBtn} title="Previous">
          <SkipBack className="w-4 h-4" />
        </button>
        <button disabled={busy || off} onClick={() => mp('media_play_pause')} className={iconBtn} title="Play / pause">
          {e.state === 'playing' ? <Pause className="w-4 h-4" /> : <Play className="w-4 h-4" />}
        </button>
        <button disabled={busy || off} onClick={() => mp('media_next_track')} className={iconBtn} title="Next">
          <SkipForward className="w-4 h-4" />
        </button>
        <button disabled={busy || off} onClick={() => mp('volume_mute', { is_volume_muted: !muted })} className={iconBtn} title={muted ? 'Unmute' : 'Mute'}>
          {muted ? <VolumeX className="w-4 h-4" /> : <Volume2 className="w-4 h-4" />}
        </button>
        {a.volume_level != null && (
          <Slider
            label={`${e.name} volume`}
            value={Math.round(a.volume_level * 100)}
            onCommit={(v) => mp('volume_set', { volume_level: v / 100 })}
          />
        )}
      </div>

      <form
        className="flex items-center gap-2"
        onSubmit={(ev) => {
          ev.preventDefault();
          if (url.trim()) mp('play_media', { media_content_id: url.trim(), media_content_type: type }).then(() => setUrl(''));
        }}
      >
        <input
          value={url}
          onChange={(ev) => setUrl(ev.target.value)}
          placeholder="Cast a media URL (https://…)"
          aria-label={`Media URL to cast to ${e.name}`}
          className={`${inputCls} flex-1 min-w-0`}
        />
        <select value={type} onChange={(ev) => setType(ev.target.value)} aria-label="Media type" className={inputCls}>
          {CAST_TYPES.map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </select>
        <button type="submit" disabled={busy || !url.trim()} className={btnPrimary}>
          <Cast className="w-3.5 h-3.5" /> Cast
        </button>
      </form>
    </div>
  );
};

const CastSetup: React.FC<{ onError: (msg: string) => void; onNotice: (msg: string) => void }> = ({ onError, onNotice }) => {
  const [open, setOpen] = useState(false);
  const [host, setHost] = useState('');
  const [saving, setSaving] = useState(false);

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setSaving(true);
    try {
      onNotice((await api.setupHomeAssistantCast(host.trim() ? [host.trim()] : [])).message);
      setOpen(false);
    } catch (err: any) {
      onError(err.message);
    } finally {
      setSaving(false);
    }
  };

  if (!open) {
    return (
      <button onClick={() => setOpen(true)} className={btnPrimary}>
        <Plus className="w-3.5 h-3.5" /> Add Chromecast
      </button>
    );
  }
  return (
    <form onSubmit={submit} className="flex items-center gap-2">
      <input
        value={host}
        onChange={(e) => setHost(e.target.value)}
        placeholder="Chromecast IP (optional)"
        aria-label="Chromecast IP address"
        className={`${inputCls} w-44`}
      />
      <button type="submit" disabled={saving} className={btnPrimary}>
        {saving && <Loader2 className="w-3.5 h-3.5 animate-spin" />} Connect
      </button>
      <button type="button" onClick={() => setOpen(false)} className={btnNeutral}>
        Cancel
      </button>
    </form>
  );
};
