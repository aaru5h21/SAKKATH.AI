/**
 * SettingsPanel.js — right-side settings drawer.
 *
 * Eight sections from the UI plan (plus model connection and usage history).
 * Device-local controls write to Preferences; server-backed controls go through
 * `settings.update`. Credits/billing and external connections are intentionally
 * not part of this local build.
 */
import { preferences } from '../core/preferences.js';
import { LANGUAGES, t } from '../core/i18n.js';
import { usage } from '../core/usage.js';

const $ = (id) => document.getElementById(id);
const KEY_PROVIDER = 'hackclub';

function readPath(source, path) {
  let cursor = source;
  for (const part of String(path).split('.')) {
    if (cursor == null || typeof cursor !== 'object') return undefined;
    cursor = cursor[part];
  }
  return cursor;
}

export class SettingsPanel {
  constructor(ws, toast = () => {}, options = {}) {
    this.ws = ws;
    this.toast = toast;
    this.prefs = options.prefs || preferences;
    this.onChange = options.onChange || (() => {});
    this.usage = options.usage || usage;
    this.open = false;
    this.snapshot = null;
    this._bind();
    this._syncFromPrefs();
  }

  _bind() {
    $('btnSettings')?.addEventListener('click', () => this.toggle());
    $('btnSettingsClose')?.addEventListener('click', () => this.hide());

    $('authForm')?.addEventListener('submit', (event) => {
      event.preventDefault();
      this._saveKey();
    });

    document.querySelectorAll('#settingsPanel [data-pref]').forEach((input) => {
      const handler = () => {
        const value = input.type === 'checkbox' ? input.checked
          : input.type === 'range' || input.type === 'number' ? Number(input.value)
            : input.value;
        this.prefs.set(input.dataset.pref, value);
        this._syncPrefLabel(input);
        this.onChange(input.dataset.pref, value);
      };
      const eventName = input.type === 'range' ? 'input' : 'change';
      input.addEventListener(eventName, handler);
      this._syncPrefLabel(input);
    });

    document.querySelectorAll('#settingsPanel [data-server-setting]').forEach((input) => {
      input.addEventListener('change', async () => {
        const value = input.type === 'checkbox' ? input.checked
          : input.type === 'number' ? Number(input.value) : input.value;
        try {
          const result = await this.ws.request('settings.update', {
            changes: { [input.dataset.serverSetting]: value },
          }, 20000);
          this.toast(result?.restart_required?.length
            ? 'Saved. Restart to apply.' : 'Setting saved.', 'ok');
        } catch (error) {
          this.toast(`Could not save setting: ${error.message}`, 'error');
        }
      });
    });

    $('btnExportData')?.addEventListener('click', () => this._exportData());
    $('btnDeleteData')?.addEventListener('click', () => this._deleteData());
    $('btnSendFeedback')?.addEventListener('click', () => {
      window.open('https://github.com/aaru5h21/SAKKATH.AI/issues', '_blank', 'noopener');
    });
    $('btnSignOut')?.addEventListener('click', () => {
      this.toast('Local mode - no account to sign out of.', 'info');
    });
  }

  toggle() {
    if (this.open) this.hide();
    else this.show();
  }

  async show() {
    const panel = $('settingsPanel');
    if (!panel) return;
    this.open = true;
    panel.classList.add('show');
    panel.setAttribute('aria-hidden', 'false');
    this.renderUsage();
    await this.refresh();
  }

  hide() {
    const panel = $('settingsPanel');
    this.open = false;
    panel?.classList.remove('show');
    panel?.setAttribute('aria-hidden', 'true');
  }

  async refresh() {
    this._syncFromPrefs();
    this.renderUsage();
    await this._loadAuth();
    try {
      this.snapshot = await this.ws.request('settings.get', {}, 15000);
      const settings = this.snapshot?.settings || {};
      document.querySelectorAll('#settingsPanel [data-server-setting]').forEach((input) => {
        const value = readPath(settings, input.dataset.serverSetting);
        if (value === undefined) return;
        if (input.type === 'checkbox') input.checked = Boolean(value);
        else input.value = String(value);
      });
    } catch (_err) {
      /* settings are best-effort while offline */
    }
  }

  renderUsage() {
    const host = $('usageHistory');
    if (!host) return;
    const rows = this.usage.byDay(7);
    host.replaceChildren();
    if (!rows.length) {
      const empty = document.createElement('div');
      empty.className = 'settings-hint';
      empty.textContent = 'No activity yet.';
      host.appendChild(empty);
      return;
    }
    const max = Math.max(1, ...rows.map((row) => row.chat + row.voice + row.draft + row.briefing));
    for (const row of rows) {
      const total = row.chat + row.voice + row.draft + row.briefing;
      const item = document.createElement('div');
      item.className = 'usage-row';
      item.innerHTML = `<span>${row.date.slice(5)}</span><span class="usage-track">
        <i style="width:${Math.round((total / max) * 100)}%"></i></span><b>${total}</b>`;
      host.appendChild(item);
    }
  }

  _syncPrefLabel(input) {
    const label = input.parentElement?.querySelector('.range-value');
    if (!label || input.type !== 'range') return;
    label.textContent = `${Number(input.value).toFixed(1)}x`;
  }

  _syncFromPrefs() {
    document.querySelectorAll('#settingsPanel [data-pref]').forEach((input) => {
      const value = this.prefs.get(input.dataset.pref);
      if (value === undefined) return;
      if (input.type === 'checkbox') input.checked = Boolean(value);
      else input.value = String(value);
      this._syncPrefLabel(input);
    });
    const picker = $('setLanguage');
    if (picker) {
      picker.replaceChildren();
      for (const lang of LANGUAGES) {
        const option = document.createElement('option');
        option.value = lang.value;
        option.textContent = lang.label;
        picker.appendChild(option);
      }
    }
  }

  async _loadAuth() {
    const message = $('authMessage');
    try {
      const result = await this.ws.request('auth.status', {}, 15000);
      const active = result?.active || {};
      const providers = result?.providers || [];
      const hackclub = providers.find((provider) => provider.id === KEY_PROVIDER);
      const ready = active.key_configured || hackclub?.configured;
      if (message) message.textContent = ready ? 'Key ready. You are good to go.' : 'Enter your key to connect.';
    } catch (error) {
      if (message) message.textContent = `Could not check key: ${error.message}`;
    }
  }

  async _saveKey() {
    const input = $('authKey');
    const apiKey = input?.value.trim();
    const message = $('authMessage');
    if (!apiKey) {
      if (message) message.textContent = 'Enter an API key first.';
      return;
    }
    if (message) message.textContent = 'Saving...';
    try {
      const result = await this.ws.request(
        'auth.set_key', { provider: KEY_PROVIDER, api_key: apiKey }, 20000);
      if (input) input.value = '';
      if (message) {
        message.textContent = result.ok
          ? 'Key stored. SAKKATH is ready.'
          : `Could not store key: ${result.error || 'unknown error'}`;
      }
      if (result.ok) this.toast('API key saved.', 'ok');
    } catch (error) {
      if (message) message.textContent = `Could not store key: ${error.message}`;
    }
  }

  async _exportData() {
    try {
      const data = await this.ws.request('memory.list', { limit: 100 }, 20000);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `sakkath-data-${new Date().toISOString().slice(0, 10)}.json`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      this.toast('Data exported.', 'ok');
    } catch (error) {
      this.toast(`Export failed: ${error.message}`, 'error');
    }
  }

  async _deleteData() {
    if (!window.confirm('Delete saved conversations and facts on this device?')) return;
    try {
      await this.ws.request('memory.delete', { kind: 'conversation', session_id: 'default' }, 20000);
      this.toast('Saved data deleted.', 'ok');
    } catch (error) {
      this.toast(`Delete failed: ${error.message}`, 'error');
    }
  }
}
