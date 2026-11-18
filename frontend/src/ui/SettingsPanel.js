const KEY_PROVIDER = 'hackclub';

export class SettingsPanel {
  constructor(ws, toast = () => {}) {
    this.ws = ws;
    this.toast = toast;
    this.open = false;
    this._bind();
  }

  _bind() {
    document.getElementById('btnSettings')?.addEventListener('click', () => this.toggle());
    document.getElementById('btnSettingsClose')?.addEventListener('click', () => this.hide());
    document.getElementById('authForm')?.addEventListener('submit', (event) => {
      event.preventDefault();
      this._saveKey();
    });
  }

  toggle() {
    if (this.open) this.hide();
    else this.show();
  }

  async show() {
    const panel = document.getElementById('settingsPanel');
    if (!panel) return;
    this.open = true;
    panel.classList.add('show');
    panel.setAttribute('aria-hidden', 'false');
    await this.refresh();
  }

  hide() {
    const panel = document.getElementById('settingsPanel');
    this.open = false;
    panel?.classList.remove('show');
    panel?.setAttribute('aria-hidden', 'true');
  }

  async refresh() {
    await this._loadAuth();
  }

  async _loadAuth() {
    const message = document.getElementById('authMessage');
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
    const input = document.getElementById('authKey');
    const apiKey = input?.value.trim();
    const message = document.getElementById('authMessage');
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
}
