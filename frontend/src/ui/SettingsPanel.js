/**
 * SettingsPanel - desktop, voice, provider, memory and update controls.
 * All values are rendered with textContent; API keys never leave the form
 * except in the single auth.set_key request.
 */
const ui = {
  panel: () => document.getElementById('settingsPanel'),
  status: (id) => document.getElementById(id),
};

export class SettingsPanel {
  constructor(ws, toast = () => {}) {
    this.ws = ws;
    this.toast = toast;
    this.open = false;
    this.fields = [...document.querySelectorAll('[data-setting]')];
    this.snapshot = null;
    this._bind();
  }

  _bind() {
    document.getElementById('btnSettings')?.addEventListener('click', () => this.toggle());
    document.getElementById('btnSettingsClose')?.addEventListener('click', () => this.hide());
    document.getElementById('btnSettingsSave')?.addEventListener('click', () => {
      this._apply(['ui.', 'security.'], 'settingsStatus');
    });
    document.getElementById('btnVoiceSettingsSave')?.addEventListener('click', () => {
      this._apply(['voice.'], 'voiceSettingsStatus');
    });
    document.getElementById('btnModelsDetect')?.addEventListener('click', () => {
      this._discoverModels();
    });
    document.getElementById('btnModelSave')?.addEventListener('click', () => {
      this._apply(['llm.'], 'modelStatus');
    });
    document.getElementById('authForm')?.addEventListener('submit', (event) => {
      event.preventDefault();
      this._saveKey();
    });
    document.getElementById('btnAuthDelete')?.addEventListener('click', () => this._deleteKey());
    document.getElementById('btnOauthStart')?.addEventListener('click', () => this._startOauth());
    document.getElementById('btnOauthPoll')?.addEventListener('click', () => this._pollOauth());
    document.getElementById('memorySearchForm')?.addEventListener('submit', (event) => {
      event.preventDefault();
      this._searchMemory();
    });
    document.getElementById('btnMemoryReset')?.addEventListener('click', () => this._loadMemory());
    document.getElementById('memoryResults')?.addEventListener('click', (event) => {
      const button = event.target.closest('button[data-delete]');
      if (button) this._deleteMemory(button);
    });
    document.getElementById('btnUpdateCheck')?.addEventListener('click', () => this._checkUpdates());
    document.getElementById('btnUpdateApply')?.addEventListener('click', () => this._applyUpdates());
  }

  toggle() {
    if (this.open) this.hide();
    else this.show();
  }

  async show() {
    const panel = ui.panel();
    if (!panel) return;
    this.open = true;
    panel.classList.add('show');
    panel.setAttribute('aria-hidden', 'false');
    await this.refresh();
  }

  hide() {
    const panel = ui.panel();
    this.open = false;
    panel?.classList.remove('show');
    panel?.setAttribute('aria-hidden', 'true');
  }

  async refresh() {
    await Promise.allSettled([
      this._loadSettings(),
      this._loadAuth(),
      this._loadMemory(),
    ]);
  }

  async _loadSettings() {
    try {
      const result = await this.ws.request('settings.get', {}, 10000);
      this.snapshot = result;
      this._fill(result.settings || {});
      this._ensureModelOption(result.settings?.llm?.model);
      const desktop = result.desktop || {};
      const unavailable = [
        ['overlay', desktop.overlay],
        ['screen reader', desktop.uia],
        ['hotkeys', desktop.hotkeys],
        ['tray', desktop.tray],
      ].filter(([, available]) => !available).map(([name]) => name);
      const status = ui.status('settingsStatus');
      if (status) {
        status.textContent = unavailable.length
          ? `Unavailable on this system: ${unavailable.join(', ')}.`
          : 'Desktop services ready.';
      }
    } catch (error) {
      const status = ui.status('settingsStatus');
      if (status) status.textContent = `Could not load settings: ${error.message}`;
    }
  }

  _fill(settings) {
    for (const field of this.fields) {
      const value = getPath(settings, field.dataset.setting);
      if (value === undefined || value === null) continue;
      if (field.type === 'checkbox') field.checked = Boolean(value);
      else field.value = String(value);
    }
  }

  _ensureModelOption(model) {
    const select = ui.status('modelSelect');
    if (!select || !model) return;
    if (![...select.options].some((option) => option.value === model)) {
      const option = document.createElement('option');
      option.value = model;
      option.textContent = model;
      select.append(option);
    }
    select.value = model;
  }

  _renderModels(models, current) {
    const select = ui.status('modelSelect');
    if (!select) return;
    select.replaceChildren();
    if (!models.length) {
      const empty = document.createElement('option');
      empty.value = '';
      empty.textContent = 'No models returned';
      select.append(empty);
      return;
    }
    for (const model of models) {
      const option = document.createElement('option');
      option.value = model;
      option.textContent = model;
      select.append(option);
    }
    if (current && models.includes(current)) select.value = current;
  }

  async _discoverModels() {
    const status = ui.status('modelStatus');
    const input = document.querySelector('[data-setting="llm.base_url"]');
    const baseUrl = input?.value.trim();
    if (status) status.textContent = 'Querying /models...';
    try {
      const result = await this.ws.request(
        'models.list', baseUrl ? { base_url: baseUrl } : {}, 30000);
      if (!result.ok) {
        if (status) status.textContent = `Detection failed: ${result.error || 'unknown error'}`;
        return;
      }
      const select = ui.status('modelSelect');
      this._renderModels(result.models || [], result.current || select?.value);
      if (status) {
        status.textContent = result.models?.length
          ? `${result.models.length} model(s) found. Pick one and apply.`
          : 'Endpoint responded, but no models were listed.';
      }
    } catch (error) {
      if (status) status.textContent = `Detection failed: ${error.message}`;
    }
  }

  async _apply(prefixes, statusId) {
    const status = ui.status(statusId);
    if (status) status.textContent = 'Saving...';
    let changes;
    try {
      changes = this._collect(prefixes);
    } catch (error) {
      if (status) status.textContent = error.message;
      return;
    }
    if (!Object.keys(changes).length) {
      if (status) status.textContent = 'Nothing to save.';
      return;
    }
    try {
      const result = await this.ws.request('settings.update', { changes }, 20000);
      const restart = result.restart_required || [];
      if (status) {
        status.textContent = restart.length
          ? `Saved. Restart to apply: ${restart.join(', ')}.`
          : 'Saved.';
      }
      this.toast('Settings saved.', 'ok');
      await this._loadSettings();
    } catch (error) {
      if (status) status.textContent = `Save failed: ${error.message}`;
    }
  }

  _collect(prefixes) {
    const changes = {};
    for (const field of this.fields) {
      const path = field.dataset.setting;
      if (!prefixes.some((prefix) => path.startsWith(prefix))) continue;
      let value;
      if (field.type === 'checkbox') {
        value = field.checked;
      } else if (field.type === 'number') {
        if (field.value.trim() === '') continue;
        value = Number(field.value);
        if (!Number.isFinite(value)) throw new Error(`${path} must be a number`);
      } else {
        value = field.value.trim();
        if (!value) continue;
      }
      changes[path] = value;
    }
    return changes;
  }

  async _loadAuth() {
    try {
      const result = await this.ws.request('auth.status', {}, 15000);
      this._renderAuth(result);
    } catch (error) {
      const message = ui.status('authMessage');
      if (message) message.textContent = `Could not load providers: ${error.message}`;
    }
  }

  _renderAuth(result) {
    const list = ui.status('authStatus');
    if (list) {
      list.replaceChildren();
      for (const provider of result.providers || []) {
        const item = document.createElement('div');
        item.className = 'settings-item';
        const name = document.createElement('strong');
        name.textContent = provider.name;
        const detail = document.createElement('small');
        const source = provider.env_configured
          ? `environment ${provider.env}`
          : provider.stored_in_keyring ? 'stored in OS keyring' : 'not configured';
        detail.textContent = `${provider.configured ? 'READY' : 'MISSING'} - ${source}`;
        item.append(name, detail);
        list.append(item);
      }
    }
    const oauth = result.oauth || {};
    const start = ui.status('btnOauthStart');
    const message = ui.status('authOauthStatus');
    if (start) {
      start.disabled = !(oauth.enabled && oauth.configured);
      start.title = oauth.enabled && oauth.configured
        ? `Sign in with ${oauth.provider || 'provider'}`
        : 'Configure llm.oauth_client_id and device-flow URLs first';
    }
    if (message && !oauth.enabled) {
      message.textContent = 'OAuth device flow is disabled in configuration.';
    } else if (message && oauth.enabled && !oauth.configured) {
      message.textContent = 'OAuth is enabled but not configured (client ID / URLs missing).';
    }
  }

  async _saveKey() {
    const provider = ui.status('authProvider')?.value;
    const input = ui.status('authKey');
    const apiKey = input?.value.trim();
    const message = ui.status('authMessage');
    if (!provider || !apiKey) return;
    if (message) message.textContent = 'Saving key...';
    try {
      const result = await this.ws.request('auth.set_key', { provider, api_key: apiKey }, 20000);
      if (input) input.value = '';
      if (message) {
        message.textContent = result.ok
          ? `Key stored for ${provider}.`
          : `Could not store key: ${result.error || 'unknown error'}`;
      }
      await this._loadAuth();
    } catch (error) {
      if (message) message.textContent = `Could not store key: ${error.message}`;
    }
  }

  async _deleteKey() {
    const provider = ui.status('authProvider')?.value;
    const message = ui.status('authMessage');
    if (!provider) return;
    try {
      const result = await this.ws.request('auth.delete_key', { provider }, 15000);
      if (message) {
        message.textContent = result.ok
          ? `Stored key removed for ${provider}.`
          : `Could not remove key: ${result.error || 'unknown error'}`;
      }
      await this._loadAuth();
    } catch (error) {
      if (message) message.textContent = `Could not remove key: ${error.message}`;
    }
  }

  async _startOauth() {
    const message = ui.status('authOauthStatus');
    try {
      const result = await this.ws.request('auth.oauth.start', {}, 25000);
      if (message) {
        const uri = result.verification_uri_complete || result.verification_uri || '';
        message.textContent = `Open ${uri} and enter code ${result.user_code}. Then press Check sign-in.`;
      }
      const poll = ui.status('btnOauthPoll');
      if (poll) poll.disabled = false;
    } catch (error) {
      if (message) message.textContent = `Could not start sign-in: ${error.message}`;
    }
  }

  async _pollOauth() {
    const message = ui.status('authOauthStatus');
    if (message) message.textContent = 'Checking sign-in...';
    try {
      const result = await this.ws.request('auth.oauth.poll', {}, 25000);
      if (message) {
        if (result.status === 'pending') message.textContent = 'Waiting for authorization...';
        else if (result.status === 'authorized') {
          message.textContent = result.stored
            ? 'Signed in. Token stored in the OS keyring.'
            : `Signed in, but the token was not stored: ${result.error || ''}`;
          const poll = ui.status('btnOauthPoll');
          if (poll) poll.disabled = true;
          await this._loadAuth();
        } else message.textContent = `Sign-in ${result.status}: ${result.error || ''}`;
      }
    } catch (error) {
      if (message) message.textContent = `Sign-in check failed: ${error.message}`;
    }
  }

  async _loadMemory() {
    try {
      const result = await this.ws.request('memory.list', { limit: 40 }, 15000);
      const stats = result.stats || {};
      const summary = ui.status('memoryStats');
      if (summary) {
        summary.textContent = `${stats.messages || 0} messages, ${stats.facts || 0} facts, `
          + `${stats.preferences || 0} preferences${stats.fts5 ? ' (full-text search)' : ''}.`;
      }
      const list = ui.status('memoryResults');
      if (!list) return;
      list.replaceChildren();
      for (const message of result.messages || []) {
        list.append(this._memoryItem('message', `${message.role}: ${message.content}`,
          message.ts, message.id));
      }
      for (const fact of result.facts || []) {
        list.append(this._memoryItem('fact', fact.content, fact.ts, fact.id,
          (fact.tags || []).join(', ')));
      }
      for (const [key, value] of Object.entries(result.preferences || {})) {
        list.append(this._memoryItem('preference', `${key}: ${value}`, null, key));
      }
      if (!list.children.length) {
        const empty = document.createElement('div');
        empty.className = 'settings-hint';
        empty.textContent = 'No stored memories.';
        list.append(empty);
      }
    } catch (error) {
      const summary = ui.status('memoryStats');
      if (summary) summary.textContent = `Could not load memory: ${error.message}`;
    }
  }

  _memoryItem(kind, text, ts, id, tags = '') {
    const item = document.createElement('div');
    item.className = 'settings-item';
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.dataset.delete = '1';
    remove.dataset.kind = kind;
    remove.dataset.id = id;
    remove.textContent = 'FORGET';
    const content = document.createElement('span');
    content.textContent = text;
    const detail = document.createElement('small');
    const when = ts ? new Date(ts * 1000).toLocaleString() : '';
    detail.textContent = [`${kind}${tags ? ` / ${tags}` : ''}`, when].filter(Boolean).join(' - ');
    item.append(remove, content, detail);
    return item;
  }

  async _searchMemory() {
    const input = ui.status('memoryQuery');
    const list = ui.status('memoryResults');
    const query = input?.value.trim();
    if (!query || !list) return;
    try {
      const result = await this.ws.request('memory.search', { query, limit: 30 }, 15000);
      list.replaceChildren();
      for (const hit of result.results || []) {
        list.append(this._memoryItem(hit.kind, hit.content, hit.ts, hit.id));
      }
      if (!list.children.length) {
        const empty = document.createElement('div');
        empty.className = 'settings-hint';
        empty.textContent = 'No matches.';
        list.append(empty);
      }
    } catch (error) {
      const summary = ui.status('memoryStats');
      if (summary) summary.textContent = `Search failed: ${error.message}`;
    }
  }

  async _deleteMemory(button) {
    const { kind, id } = button.dataset;
    try {
      const result = await this.ws.request('memory.delete', {
        kind, id, key: kind === 'preference' ? id : undefined,
      }, 15000);
      this.toast(result.deleted ? 'Memory removed.' : 'Nothing was removed.', 'info');
      await this._loadMemory();
    } catch (error) {
      this.toast(`Could not remove memory: ${error.message}`, 'error');
    }
  }

  async _checkUpdates() {
    const status = ui.status('updateStatus');
    if (status) status.textContent = 'Checking for updates...';
    try {
      const result = await this.ws.request('update.check', { fetch: true }, 70000);
      if (status) status.textContent = describeUpdate(result);
      const apply = ui.status('btnUpdateApply');
      if (apply) apply.disabled = !result.update_available;
    } catch (error) {
      if (status) status.textContent = `Update check failed: ${error.message}`;
    }
  }

  async _applyUpdates() {
    const status = ui.status('updateStatus');
    if (status) status.textContent = 'Applying update...';
    try {
      const result = await this.ws.request('update.apply', {}, 150000);
      if (status) {
        status.textContent = result.ok
          ? 'Updated. Restart Sakkath to load the new version.'
          : `Update failed: ${result.error || 'unknown error'}`;
      }
    } catch (error) {
      if (status) status.textContent = `Update failed: ${error.message}`;
    }
  }
}

function describeUpdate(result) {
  if (!result.ok) return `Update check failed: ${result.error || 'unknown error'}`;
  if (result.update_available) {
    return `${result.behind} new commit(s) on ${result.branch || 'your branch'}. `
      + 'Review and apply when ready.';
  }
  return `Up to date on ${result.branch || 'your branch'}.`;
}

function getPath(source, path) {
  return path.split('.').reduce((value, part) => value?.[part], source);
}
