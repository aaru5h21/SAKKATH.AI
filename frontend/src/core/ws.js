/**
 * WSClient — connection, auth handshake, request/response correlation and
 * reconnect with backoff. Server events are re-emitted on the local EventBus.
 */
import { command, decode, authCommand } from './protocol.js';

export class WSClient {
  /**
   * @param {EventBus} bus local event bus (receives `server:<topic>` events)
   * @param {object} opts {url, token, autoReconnect}
   */
  constructor(bus, opts = {}) {
    this.bus = bus;
    this.url = opts.url || defaultURL(opts.token);
    this.token = opts.token || readToken();
    this.autoReconnect = opts.autoReconnect !== false;
    this.ws = null;
    this.connected = false;
    this.authed = false;
    this._pending = new Map();
    this._retries = 0;
    this._closed = false;
    this._latency = 0;
    this._pings = new Map();
    this._pingTimer = null;
    this._pingSeq = 0;
    this._ready = null;
    this._readyResolve = null;
    this._readyReject = null;
  }

/**
   * Point the client at a different backend WebSocket endpoint.
   * `token` is kept in memory only — it is never written to storage.
   * Calling this tears down the current socket and reconnects immediately.
   */
  setEndpoint(url, token) {
    if (token !== undefined) this.token = token;   // memory only
    if (url) this.url = url;
    else this.url = defaultURL(this.token);
    this.authed = false;
    this._retries = 0;
    this._closed = false;
    // Reject anyone still awaiting the previous endpoint's readiness instead
    // of silently dropping the promise (which left them hanging forever).
    this._settleReady(new Error('endpoint changed'));
    if (this.ws) {
      this.ws.onclose = null;   // suppress auto-reconnect of old socket
      try { this.ws.close(); } catch (_err) { /* already closed */ }
      this.ws = null;
    }
    return this.connect();
  }

  connect() {
    this._closed = false;
    // A pending "ready" promise already tracks the in-flight connection.
    if (this._ready) return this._ready;
    if (this.connected) return Promise.resolve(this);
    // One shared "ready" promise: it settles on the first successful
    // (re)connect, so callers awaiting connect() still unblock after the
    // initial attempt failed and a later retry succeeded.
    this._ready = new Promise((resolve, reject) => {
      this._readyResolve = resolve;
      this._readyReject = reject;
    });
    this._open();
    return this._ready;
  }

  _settleReady(err) {
    const resolve = this._readyResolve;
    const reject = this._readyReject;
    this._ready = null;
    this._readyResolve = null;
    this._readyReject = null;
    if (err) reject?.(err);
    else resolve?.(this);
  }

  _open() {
    if (this.ws && this.ws.readyState <= WebSocket.OPEN) return; // already live
    if (this.ws) {
      // Detach the dying socket: its late close event must not tear down the
      // replacement connection or trigger a duplicate reconnect.
      const stale = this.ws;
      stale.onopen = null;
      stale.onmessage = null;
      stale.onerror = null;
      stale.onclose = null;
      try { stale.close(); } catch (_err) { /* already closed */ }
      this.ws = null;
    }
    let ws;
    try {
      ws = new WebSocket(this.url);
    } catch (err) {
      this._settleReady(err);
      return;
    }
    this.ws = ws;

    ws.onopen = () => {
      this.connected = true;
      this._retries = 0;
      this.bus.emit('transport.state', { connected: true });
      this._startPing();
      if (this.token) {
        this.request('auth', { token: this.token }).then((res) => {
          this.authed = res?.ok !== false;
          this.bus.emit('transport.auth', { authed: this.authed });
          this._settleReady();
        }).catch((err) => {
          this.authed = false;
          this.bus.emit('transport.auth', { authed: false, reason: err?.message || 'auth failed' });
          this._settleReady(err);
          // Wrong token or rejected auth: don't reconnect-loop.
          if (err?.code === 'auth_error' || /invalid|denied|required/i.test(String(err?.message || ''))) {
            this._closed = true;
            try { this.ws?.close(); } catch (_err) { /* already closed */ }
          }
        });
      } else {
        // No token: wait for the server's hello frame before declaring the
        // connection ready (the server may require authentication).
        this.authed = false;
      }
    };

    ws.onmessage = (evt) => this._onMessage(evt.data);

    ws.onerror = () => { /* handled by onclose */ };

    ws.onclose = (evt) => {
      this.connected = false;
      this.authed = false;
      this._stopPing();
      this.bus.emit('transport.state', {
        connected: false, code: evt.code, intentional: this._closed,
      });
      this._failPending('connection closed');
      if (!this._closed && this.autoReconnect) {
        this._scheduleReconnect();
      } else if (this._ready) {
        this._settleReady(new Error('connection closed'));
      }
    };
  }

  _scheduleReconnect() {
    this._retries += 1;
    const delay = Math.min(8000, 400 * 2 ** (this._retries - 1));
    this.bus.emit('transport.retrying', { attempt: this._retries, delay });
    setTimeout(() => { if (!this._closed) this._open(); }, delay);
  }

  _onMessage(raw) {
    let msg;
    try {
      msg = decode(raw);
    } catch (err) {
      console.error('[ws] bad frame', err);
      return;
    }

    if (msg.type === 'pong') { this._onPong(msg); return; }
    if (msg.type === 'ping') { this._send({ ...msg, type: 'pong' }); return; }
    if (msg.type === 'hello') {
      this.hello = msg.data;
      this.bus.emit('hello', msg.data);
      if (!this.token) {
        if (msg.data?.authed === false) {
          const err = new Error(msg.data?.token_required
            ? 'server requires an access token (?token=…)'
            : 'access denied');
          err.code = 'auth_error';
          this.authed = false;
          this.bus.emit('transport.auth', { authed: false, reason: err.message });
          this._settleReady(err);
          this._closed = true;
          try { this.ws?.close(); } catch (_err) { /* already closed */ }
        } else {
          this.authed = true;
          this.bus.emit('transport.auth', { authed: true });
          this._settleReady();
        }
      }
      return;
    }
    if (msg.type === 'result' || msg.type === 'error') {
      const pending = this._pending.get(msg.id);
      if (pending) {
        this._pending.delete(msg.id);
        clearTimeout(pending.timer);
        if (msg.type === 'error') pending.reject(Object.assign(new Error(msg.data?.message || 'error'), msg.data));
        else pending.resolve(msg.data);
      }
      return;
    }
    if (msg.type === 'event') {
      this.bus.emit(msg.topic, { ...msg.data, _ts: msg.ts, _id: msg.id });
    }
  }

  _startPing() {
    this._stopPing();
    this._pingTimer = setInterval(() => {
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
      const id = `ping${++this._pingSeq}`;
      this._pings.set(id, performance.now());
      this._send({ v: 1, type: 'ping', id, topic: '', ts: Date.now() / 1000, data: {} });
    }, 5000);
  }

  _stopPing() {
    if (this._pingTimer) clearInterval(this._pingTimer);
    this._pingTimer = null;
    this._pings.clear();
  }

  _onPong(msg) {
    const sent = this._pings.get(msg.id);
    if (sent == null) return;
    this._pings.delete(msg.id);
    this._latency = Math.round(performance.now() - sent);
    this.bus.emit('transport.latency', { ms: this._latency });
  }

  _send(frame) {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify(frame));
    return true;
  }

  /** Send a command and await its result/error. */
  request(topic, data = {}, timeoutMs = 15000) {
    const frame = command(topic, data);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this._pending.delete(frame.id);
        reject(new Error(`timeout waiting for ${topic}`));
      }, timeoutMs);
      this._pending.set(frame.id, { resolve, reject, timer });
      if (!this._send(frame)) {
        clearTimeout(timer);
        this._pending.delete(frame.id);
        reject(new Error('not connected'));
      }
    });
  }

  /** Fire-and-forget send. */
  send(topic, data = {}) {
    return this._send(command(topic, data));
  }

  _failPending(reason) {
    for (const [, pending] of this._pending) {
      clearTimeout(pending.timer);
      pending.reject(new Error(reason));
    }
    this._pending.clear();
  }

  close() {
    this._closed = true;
    if (this.ws) this.ws.close();
    if (this._ready) this._settleReady(new Error('client closed'));
  }
}

function defaultURL(token) {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const q = token ? `?token=${encodeURIComponent(token)}` : '';
  return `${proto}://${location.host}/ws${q}`;
}

function readToken() {
  // query param only — kept in memory, never persisted
  return new URLSearchParams(location.search).get('token') || '';
}
