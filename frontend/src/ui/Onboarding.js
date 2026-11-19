/**
 * Onboarding.js — four-step first run: pick a buddy, connect a model,
 * choose voice/companion defaults, then a shortcut summary.
 */
import { CHARACTERS, characterById } from '../core/buddies.js';
import { preferences } from '../core/preferences.js';

const DONE_KEY = 'sakkath.onboarded.v1';
const $ = (id) => document.getElementById(id);

export class Onboarding {
  constructor(ws, toast = () => {}) {
    this.ws = ws;
    this.toast = toast;
    this.root = $('onboarding');
    this.steps = [...document.querySelectorAll('[data-onboarding-step]')];
    this.dots = [...document.querySelectorAll('[data-onboarding-dot]')];
    this.index = 0;
    this.snapshot = null;
    if (this.root) this._bind();
  }

  _bind() {
    $('btnOnboardNext')?.addEventListener('click', () => this._next());
    $('btnOnboardBack')?.addEventListener('click', () => this._back());
    $('btnOnboardSkip')?.addEventListener('click', () => this._skip());
    $('btnOnboardKey')?.addEventListener('click', () => this._saveKey());
    $('btnOnboardDetect')?.addEventListener('click', () => this._detect());
    this._renderBuddies();
  }

  _renderBuddies() {
    const host = $('obBuddies');
    if (!host) return;
    host.replaceChildren();
    for (const buddy of CHARACTERS) {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.buddy = buddy.id;
      button.setAttribute('aria-pressed', String(preferences.get('onboarding.buddyChosen', false)
        ? buddy.id === preferences.get('onboarding.buddyId') : buddy.id === 'sakkath'));
      button.innerHTML = `${buddy.icon}<span>${buddy.name}</span>`;
      button.addEventListener('click', () => this._chooseBuddy(buddy.id));
      host.appendChild(button);
    }
  }

  _chooseBuddy(id) {
    preferences.set('onboarding.buddyId', id);
    preferences.set('onboarding.buddyChosen', true);
    document.querySelectorAll('#obBuddies [data-buddy]').forEach((button) => {
      button.setAttribute('aria-pressed', String(button.dataset.buddy === id));
    });
    const buddy = characterById(id);
    const status = $('obBuddyStatus');
    if (status && buddy) status.textContent = `${buddy.name} selected. Voice: ${buddy.voice}.`;
    this._saveBuddy();
  }

  async _saveBuddy() {
    const id = preferences.get('onboarding.buddyId', 'sakkath');
    try {
      await this.ws.request('settings.update', {
        changes: { 'ui.companion.character': id === 'sakkath' ? 'orb'
          : id === 'haavu' ? 'reticle' : 'hex' },
      }, 20000);
    } catch (_err) {
      /* local buddy selection still applies if the backend is offline */
    }
  }

  maybeShow() {
    let done = false;
    try { done = Boolean(localStorage.getItem(DONE_KEY)); } catch (_err) { done = false; }
    if (done || !this.root) return;
    setTimeout(() => this.show(), 900);
  }

  show() {
    if (!this.root) return;
    this.index = 0;
    this.root.classList.add('show');
    this.root.setAttribute('aria-hidden', 'false');
    this._render();
    this._renderBuddies();
    this._prefill();
  }

  hide() {
    this.root?.classList.remove('show');
    this.root?.setAttribute('aria-hidden', 'true');
  }

  _render() {
    this.steps.forEach((step, index) => {
      step.classList.toggle('active', index === this.index);
    });
    this.dots.forEach((dot, index) => {
      dot.classList.toggle('active', index === this.index);
      dot.classList.toggle('done', index < this.index);
    });
    const back = $('btnOnboardBack');
    if (back) back.disabled = this.index === 0;
    const next = $('btnOnboardNext');
    if (next) next.textContent = this.index === this.steps.length - 1 ? 'START' : 'NEXT';
  }

  async _prefill() {
    try {
      this.snapshot = await this.ws.request('settings.get', {}, 10000);
    } catch (_err) {
      return;
    }
    const settings = this.snapshot?.settings || {};
    const llm = settings.llm || {};
    if ($('obBaseUrl') && llm.base_url) $('obBaseUrl').value = llm.base_url;
    this._ensureOption('obModel', llm.model);
    if ($('obVoice')) $('obVoice').checked = Boolean(settings.voice?.enabled);
    if ($('obCompanion')) $('obCompanion').checked = Boolean(settings.ui?.companion?.enabled);
    if ($('obCharacter')) $('obCharacter').value = settings.ui?.companion?.character || 'orb';
  }

  _ensureOption(id, value) {
    const select = $(id);
    if (!select || !value) return;
    if (![...select.options].some((option) => option.value === value)) {
      const option = document.createElement('option');
      option.value = value;
      option.textContent = value;
      select.append(option);
    }
    select.value = value;
  }

  async _saveKey() {
    const provider = $('obProvider')?.value;
    const input = $('obKey');
    const apiKey = input?.value.trim();
    const status = $('obStatus');
    if (!provider || !apiKey) {
      if (status) status.textContent = 'Pick a provider and paste an API key.';
      return;
    }
    if (status) status.textContent = 'Storing key...';
    try {
      const result = await this.ws.request(
        'auth.set_key', { provider, api_key: apiKey }, 20000);
      if (input) input.value = '';
      if (status) {
        status.textContent = result.ok
          ? `Key stored for ${provider}. Detecting models...`
          : `Could not store key: ${result.error || 'unknown error'}`;
      }
      if (result.ok) await this._detect();
    } catch (error) {
      if (status) status.textContent = `Could not store key: ${error.message}`;
    }
  }

  async _detect() {
    const status = $('obStatus');
    const base = $('obBaseUrl')?.value.trim();
    if (status) status.textContent = 'Querying /models...';
    try {
      const result = await this.ws.request(
        'models.list', base ? { base_url: base } : {}, 30000);
      if (!result.ok) {
        if (status) status.textContent = `Detection failed: ${result.error || 'unknown error'}`;
        return;
      }
      const select = $('obModel');
      if (select) {
        select.replaceChildren();
        for (const model of result.models || []) {
          const option = document.createElement('option');
          option.value = model;
          option.textContent = model;
          select.append(option);
        }
        if (!select.options.length) {
          const empty = document.createElement('option');
          empty.value = '';
          empty.textContent = 'No models returned';
          select.append(empty);
        } else if (result.current) {
          this._ensureOption('obModel', result.current);
        }
      }
      if (status) {
        status.textContent = result.models?.length
          ? `${result.models.length} model(s) found. Pick one, then press Next.`
          : 'Endpoint responded, but no models were listed.';
      }
    } catch (error) {
      if (status) status.textContent = `Detection failed: ${error.message}`;
    }
  }

  async _next() {
    if (this.index === 0) await this._saveBuddy();
    if (this.index === 1 && !(await this._saveModel())) return;
    if (this.index === 2 && !(await this._saveVoice())) return;
    if (this.index >= this.steps.length - 1) {
      this._finish();
      return;
    }
    this.index += 1;
    this._render();
  }

  async _saveModel() {
    const baseUrl = $('obBaseUrl')?.value.trim();
    const model = $('obModel')?.value;
    const changes = {};
    if (baseUrl) changes['llm.base_url'] = baseUrl;
    if (model) changes['llm.model'] = model;
    if (!Object.keys(changes).length) return true;
    try {
      await this.ws.request('settings.update', { changes }, 20000);
      return true;
    } catch (error) {
      const status = $('obStatus');
      if (status) status.textContent = `Could not save model: ${error.message}`;
      return true;
    }
  }

  async _saveVoice() {
    const changes = {};
    if ($('obVoice')) changes['voice.enabled'] = $('obVoice').checked;
    if ($('obCompanion')) changes['ui.companion.enabled'] = $('obCompanion').checked;
    if ($('obCharacter')) changes['ui.companion.character'] = $('obCharacter').value;
    if (!Object.keys(changes).length) return true;
    try {
      await this.ws.request('settings.update', { changes }, 20000);
      return true;
    } catch (error) {
      const status = $('obVoiceStatus');
      if (status) status.textContent = `Could not save preferences: ${error.message}`;
      return true;
    }
  }

  _back() {
    if (this.index === 0) return;
    this.index -= 1;
    this._render();
  }

  _finish() {
    this._remember('done');
    this.hide();
    this.toast('Setup complete. SAKKATH is ready.', 'ok', 6000);
  }

  _skip() {
    this._remember('skipped');
    this.hide();
    this.toast('Setup skipped. You can change everything in Settings.', 'info');
  }

  _remember(value) {
    try { localStorage.setItem(DONE_KEY, value); } catch (_err) { /* ignore */ }
  }
}
