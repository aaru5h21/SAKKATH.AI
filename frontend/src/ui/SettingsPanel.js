import { preferences } from '../core/preferences.js';
import { LANGUAGES } from '../core/i18n.js';
import { usage } from '../core/usage.js';
import { characterById } from '../core/buddies.js';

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

function formatTime(value) {
  if (!/^\d{2}:\d{2}$/.test(String(value || ''))) return '';
  const [rawHour, minute] = String(value).split(':');
  const hour = Number(rawHour);
  return `${(hour + 11) % 12 + 1}:${minute} ${hour < 12 ? 'AM' : 'PM'}`;
}

export class SettingsPanel {
  constructor(ws, toast = () => {}, options = {}) {
    this.ws = ws;
    this.toast = toast;
    this.prefs = options.prefs || preferences;
    this.usage = options.usage || usage;
    this.open = false;
    this.snapshot = null;
    this.lastFocus = null;
    this.serverControls = [];
    this.wipeArmed = false;
    this.wipeTimer = 0;
    this._bindShell();
    this._bindControls();
    this._syncFromPrefs();
    this.renderUsage();
    this._unsubPrefs = this.prefs.subscribe((path, value) => {
      if (path === 'onboarding.buddyId') this._syncVoiceDefaults(value);
    });
  }

  _bindShell() {
    const panel = $('settingsPanel');
    const scrim = $('scrim');
    $('btnSettings')?.addEventListener('click', () => this.toggle());
    $('btnSettingsClose')?.addEventListener('click', () => this.hide());
    scrim?.addEventListener('click', () => this.hide());
    document.addEventListener('keydown', (event) => {
      if (!this.open) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        this.hide();
        return;
      }
      if (event.key !== 'Tab' || !panel) return;
      const focusable = [...panel.querySelectorAll('button, a[href], input, select, summary')]
        .filter((item) => item.offsetParent !== null && !item.disabled);
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });
    document.querySelectorAll('#db details').forEach((section) => {
      section.addEventListener('toggle', () => {
        if (!section.open) return;
        document.querySelectorAll('#db details').forEach((other) => {
          if (other !== section) other.open = false;
        });
      });
    });
  }

  _bindControls() {
    const picker = $('lang');
    if (picker) {
      picker.replaceChildren();
      for (const lang of LANGUAGES) {
        const option = document.createElement('option');
        option.value = lang.value;
        option.textContent = lang.label;
        picker.appendChild(option);
      }
    }
    this._wireRange('pitch', 'pitchO', 'voice.pitch', (value) => value.toFixed(2));
    this._wireRange('rate', 'rateO', 'voice.speed', (value) => value.toFixed(2));
    this._wireSelect('lang', 'language', 'ui.language');

    this._wireSwitch('speak', 'voice.speakAnswers', 'voice.enabled');
    this._wireSwitch('brRead', 'briefing.readAloud', 'ui.briefing.read_aloud');
    this._wireSwitch('sens', null, 'memory.store_sensitive');
    this._wireSwitch('mem', 'privacy.rememberPreferences', null);
    this._wireSwitch('accent', 'look.accentFollowsBuddy', null);
    this._wireSwitch('rm', 'look.reduceMotion', 'ui.reduce_motion');
    this._wireSwitch('lp', 'look.lowPower3D', 'ui.low_power');
    this._wireSwitch('snd', 'look.soundCues', 'ui.sound_cues');

    this._wireTime('brTime', 'briefing.time', 'ui.briefing.time', (value) => {
      const label = $('sBriefSm');
      if (label) label.textContent = formatTime(value) || '8:30 AM';
    });
    this._wireQuietHours();
    this._wireBackend();

    $('preview')?.addEventListener('click', () => this._previewVoice());
    $('authForm')?.addEventListener('submit', (event) => {
      event.preventDefault();
      this._saveKey();
    });
    $('export')?.addEventListener('click', () => this._exportData());
    $('wipe')?.addEventListener('click', () => this._deleteData());
  }

  _wireRange(id, outputId, path, format) {
    const input = $(id);
    if (!input) return;
    const sync = () => {
      const output = $(outputId);
      if (output) output.textContent = format(Number(input.value));
    };
    input.addEventListener('input', () => {
      this.prefs.set(path, Number(input.value));
      sync();
    });
    sync();
  }

  _wireSelect(id, path, serverPath) {
    const input = $(id);
    if (!input) return;
    input.addEventListener('change', () => {
      this.prefs.set(path, input.value);
      if (serverPath) this._saveServer({ [serverPath]: input.value });
    });
  }

  _wireSwitch(id, prefPath, serverPath) {
    const button = $(id);
    if (!button) return;
    if (serverPath) this.serverControls.push({ id, path: serverPath, kind: 'switch' });
    button.addEventListener('click', () => {
      const next = button.getAttribute('aria-checked') !== 'true';
      button.setAttribute('aria-checked', String(next));
      if (prefPath) this.prefs.set(prefPath, next);
      if (serverPath) this._saveServer({ [serverPath]: next });
    });
  }

  _wireTime(id, prefPath, serverPath, after) {
    const input = $(id);
    if (!input) return;
    if (serverPath) this.serverControls.push({ id, path: serverPath, kind: 'value' });
    input.addEventListener('change', () => {
      const value = input.value;
      if (prefPath) this.prefs.set(prefPath, value);
      after?.(value);
      if (serverPath) this._saveServer({ [serverPath]: value });
    });
  }

  _wireQuietHours() {
    const from = $('qFrom');
    const to = $('qTo');
    if (!from || !to) return;
    this.serverControls.push({ id: 'qFrom', path: 'ui.briefing.quiet_hours', kind: 'quiet' });
    const save = () => {
      const value = `${from.value || '22:00'}-${to.value || '07:00'}`;
      this.prefs.set('briefing.quietHours', value);
      this._saveServer({ 'ui.briefing.quiet_hours': value });
    };
    from.addEventListener('change', save);
    to.addEventListener('change', save);
  }

  _wireBackend() {
    const backend = $('backend');
    const token = $('wsToken');
    const apply = () => {
      const url = backend?.value.trim() || '';
      const secret = token?.value.trim() || '';
      this.prefs.set('about.backendUrl', url);
      this.ws.setEndpoint(url || undefined, secret)
        .catch((error) => this.toast(`backend link failed · ${error.message}`, 'error'));
    };
    backend?.addEventListener('change', apply);
    token?.addEventListener('change', apply);
  }

  _syncFromPrefs() {
    const pitch = Number(this.prefs.get('voice.pitch', 1));
    const rate = Number(this.prefs.get('voice.speed', 1));
    if ($('pitch')) $('pitch').value = String(pitch);
    if ($('rate')) $('rate').value = String(rate);
    if ($('pitchO')) $('pitchO').textContent = pitch.toFixed(2);
    if ($('rateO')) $('rateO').textContent = rate.toFixed(2);

    const language = this.prefs.get('language', 'en-IN');
    if ($('lang')) {
      $('lang').value = LANGUAGES.some((entry) => entry.value === language) ? language : 'en-IN';
    }

    this._setSwitch('speak', this.prefs.get('voice.speakAnswers', true));
    this._setSwitch('brRead', this.prefs.get('briefing.readAloud', true));
    this._setSwitch('mem', this.prefs.get('privacy.rememberPreferences', true));
    this._setSwitch('accent', this.prefs.get('look.accentFollowsBuddy', true));
    this._setSwitch('rm', this.prefs.get('look.reduceMotion', false));
    this._setSwitch('lp', this.prefs.get('look.lowPower3D', false));
    this._setSwitch('snd', this.prefs.get('look.soundCues', true));

    const time = this.prefs.get('briefing.time', '08:30');
    if ($('brTime')) $('brTime').value = time;
    if ($('sBriefSm')) $('sBriefSm').textContent = formatTime(time) || '8:30 AM';
    const quiet = String(this.prefs.get('briefing.quietHours', '22:00-07:00')).split('-');
    if ($('qFrom')) $('qFrom').value = quiet[0] || '22:00';
    if ($('qTo')) $('qTo').value = quiet[1] || '07:00';
    if ($('backend')) $('backend').value = this.prefs.get('about.backendUrl', '');
    this._updateVoiceSummary(this.prefs.get('onboarding.buddyId', 'sakkath'));
  }

  _setSwitch(id, value) {
    const button = $(id);
    if (button) button.setAttribute('aria-checked', String(Boolean(value)));
  }

  _updateVoiceSummary(id) {
    const buddy = characterById(id);
    if (!buddy) return;
    if ($('sVoiceSm')) $('sVoiceSm').textContent = buddy.name;
  }

  _syncVoiceDefaults(id) {
    const buddy = characterById(id);
    if (!buddy) return;
    this._updateVoiceSummary(id);
    if (typeof buddy.pitch === 'number') {
      this.prefs.set('voice.pitch', buddy.pitch);
      if ($('pitch')) $('pitch').value = String(buddy.pitch);
      if ($('pitchO')) $('pitchO').textContent = buddy.pitch.toFixed(2);
    }
    if (typeof buddy.rate === 'number') {
      this.prefs.set('voice.speed', buddy.rate);
      if ($('rate')) $('rate').value = String(buddy.rate);
      if ($('rateO')) $('rateO').textContent = buddy.rate.toFixed(2);
    }
  }

  _previewVoice() {
    const status = $('prevS');
    const speech = window.speechSynthesis;
    if (!speech) {
      if (status) status.textContent = 'Voice is not available in this browser.';
      return;
    }
    const buddy = characterById(this.prefs.get('onboarding.buddyId', 'sakkath'));
    const utterance = new SpeechSynthesisUtterance(`Hi, I am ${buddy?.name || 'Sakkath'}. Your day is sorted.`);
    utterance.pitch = Number(this.prefs.get('voice.pitch', 1));
    utterance.rate = Number(this.prefs.get('voice.speed', 1));
    utterance.lang = this.prefs.get('language', 'en-IN');
    utterance.onend = () => { if (status) status.textContent = ''; };
    utterance.onerror = () => { if (status) status.textContent = 'Voice could not play.'; };
    speech.cancel();
    speech.speak(utterance);
    if (status) status.textContent = 'Playing...';
  }

  async _saveServer(changes) {
    try {
      const result = await this.ws.request('settings.update', { changes }, 20000);
      if (result?.restart_required?.length) this.toast('Saved. Restart to apply.', 'ok');
      else this.toast('Setting saved.', 'ok');
    } catch (error) {
      this.toast(`Could not save setting: ${error.message}`, 'error');
    }
  }

  toggle() {
    if (this.open) this.hide();
    else this.show();
  }

  async show() {
    const panel = $('settingsPanel');
    if (!panel) return;
    this.lastFocus = document.activeElement;
    this.open = true;
    panel.classList.add('show');
    panel.setAttribute('aria-hidden', 'false');
    $('scrim')?.classList.add('show');
    this.renderUsage();
    setTimeout(() => $('btnSettingsClose')?.focus(), 20);
    await this.refresh();
  }

  hide() {
    const panel = $('settingsPanel');
    this.open = false;
    panel?.classList.remove('show');
    panel?.setAttribute('aria-hidden', 'true');
    $('scrim')?.classList.remove('show');
    if (this.lastFocus?.isConnected) this.lastFocus.focus();
    else $('btnSettings')?.focus();
  }

  async refresh() {
    this._syncFromPrefs();
    this.renderUsage();
    await this._loadAuth();
    try {
      this.snapshot = await this.ws.request('settings.get', {}, 15000);
      const settings = this.snapshot?.settings || {};
      for (const control of this.serverControls) {
        const input = $(control.id);
        if (!input) continue;
        let value = readPath(settings, control.path);
        if (value === undefined) continue;
        if (control.kind === 'switch') this._setSwitch(control.id, value);
        else if (control.kind === 'quiet') {
          const [from, to] = String(value).split('-');
          if ($('qFrom') && from) $('qFrom').value = from;
          if ($('qTo') && to) $('qTo').value = to;
        } else input.value = String(value);
      }
    } catch (_err) {
      this.toast('Settings are offline. Local changes still apply.', 'info');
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
          ? 'Key stored. Restart to apply it to the model.'
          : `Could not store key: ${result.error || 'unknown error'}`;
      }
      if (result.ok) this.toast('API key saved.', 'ok');
    } catch (error) {
      if (message) message.textContent = `Could not store key: ${error.message}`;
    }
  }

  async _exportData() {
    const status = $('privS');
    try {
      const data = await this.ws.request('memory.list', { limit: 100 }, 20000);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `sakkath-data-${new Date().toISOString().slice(0, 10)}.json`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      if (status) status.textContent = 'Your data was exported.';
      this.toast('Data exported.', 'ok');
    } catch (error) {
      if (status) status.textContent = `Export failed: ${error.message}`;
      this.toast(`Export failed: ${error.message}`, 'error');
    }
  }

  async _deleteData() {
    const button = $('wipe');
    const status = $('privS');
    if (!this.wipeArmed) {
      this.wipeArmed = true;
      if (button) button.textContent = 'Tap again to delete';
      if (status) status.textContent = '';
      clearTimeout(this.wipeTimer);
      this.wipeTimer = setTimeout(() => {
        this.wipeArmed = false;
        if (button) button.textContent = 'Delete my data';
      }, 4000);
      return;
    }
    clearTimeout(this.wipeTimer);
    this.wipeArmed = false;
    if (button) button.textContent = 'Delete my data';
    try {
      await this.ws.request(
        'memory.delete', { kind: 'conversation', session_id: 'default' }, 20000);
      if (status) status.textContent = 'Saved conversation deleted.';
      this.toast('Saved data deleted.', 'ok');
    } catch (error) {
      if (status) status.textContent = `Delete failed: ${error.message}`;
      this.toast(`Delete failed: ${error.message}`, 'error');
    }
  }
}
