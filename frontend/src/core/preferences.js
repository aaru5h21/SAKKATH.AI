/**
 * preferences.js — locally persisted HUD preferences.
 *
 * These settings are deliberately device-local: they control how the interface
 * looks and behaves, not what the backend can do. Server settings are still
 * written through the `settings.update` WebSocket command.
 */
const STORAGE_KEY = 'sakkath.preferences.v1';

export const DEFAULT_PREFERENCES = {
  language: 'en-IN',
  voice: {
    profile: 'Calm and clear',
    pitch: 1,
    speed: 1,
    speakAnswers: true,
    wakeWord: 'sakkath',
    engine: 'device',
  },
  briefing: {
    enabled: true,
    time: '08:30',
    readAloud: true,
    quietHours: '22:00-07:00',
    autoplay: true,
    lastPlayed: '',
  },
  notifyDigest: {
    enabled: false,
    channel: 'email',
    time: '09:00',
  },
  privacy: {
    rememberPreferences: true,
  },
  look: {
    accentFollowsBuddy: true,
    reduceMotion: false,
    lowPower3D: false,
    soundCues: true,
  },
  shortcuts: {
    talk: 'Space',
    stop: 'Esc',
    focus: '/',
  },
  team: {
    name: 'Personal',
    workspace: '',
  },
  about: {
    backendUrl: '',
  },
  onboarding: {
    buddyChosen: false,
  },
};

const clone = (value) => JSON.parse(JSON.stringify(value));

function merge(base, patch) {
  const out = { ...base };
  for (const [key, value] of Object.entries(patch || {})) {
    if (value && typeof value === 'object' && !Array.isArray(value)
      && out[key] && typeof out[key] === 'object' && !Array.isArray(out[key])) {
      out[key] = merge(out[key], value);
    } else if (value !== undefined) {
      out[key] = value;
    }
  }
  return out;
}

function setPath(target, path, value) {
  const parts = String(path).split('.');
  let cursor = target;
  for (const part of parts.slice(0, -1)) {
    if (!cursor[part] || typeof cursor[part] !== 'object') cursor[part] = {};
    cursor = cursor[part];
  }
  cursor[parts[parts.length - 1]] = value;
}

export class Preferences {
  constructor(storage = globalThis.localStorage) {
    this.storage = storage;
    this.listeners = new Set();
    let stored = {};
    try {
      const raw = storage?.getItem(STORAGE_KEY);
      if (raw) stored = JSON.parse(raw) || {};
    } catch (_err) {
      stored = {};
    }
    this.data = merge(clone(DEFAULT_PREFERENCES), stored);
  }

  get(path, fallback = undefined) {
    let cursor = this.data;
    for (const part of String(path).split('.')) {
      if (cursor == null || typeof cursor !== 'object') return fallback;
      cursor = cursor[part];
    }
    return cursor === undefined ? fallback : cursor;
  }

  set(path, value) {
    setPath(this.data, path, value);
    this._save();
    this._notify(path, value);
    return value;
  }

  update(patch) {
    this.data = merge(this.data, patch);
    this._save();
    this._notify('', patch);
    return this.data;
  }

  all() {
    return clone(this.data);
  }

  reset() {
    this.data = clone(DEFAULT_PREFERENCES);
    this._save();
    this._notify('', this.data);
  }

  subscribe(handler) {
    this.listeners.add(handler);
    return () => this.listeners.delete(handler);
  }

  _save() {
    try {
      this.storage?.setItem(STORAGE_KEY, JSON.stringify(this.data));
    } catch (_err) {
      /* private mode / quota — preferences stay in memory for this session */
    }
  }

  _notify(path, value) {
    for (const handler of [...this.listeners]) {
      try { handler(path, value, this.data); } catch (err) { console.error('[prefs]', err); }
    }
  }
}

export const preferences = new Preferences();
