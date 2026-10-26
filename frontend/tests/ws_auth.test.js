import { test } from 'node:test';
import assert from 'node:assert/strict';

import { EventBus } from '../src/core/bus.js';
import { WSClient } from '../src/core/ws.js';

class FakeWebSocket {
  static OPEN = 1;
  static last = null;

  constructor(url) {
    this.url = url;
    this.readyState = 0;
    FakeWebSocket.last = this;
  }

  send() {}

  close() {
    if (this.readyState === 3) return;
    this.readyState = 3;
    this.onclose?.({ code: 1000 });
  }
}

function installBrowserStubs() {
  globalThis.location = { search: '', protocol: 'http:', host: 'localhost' };
  globalThis.WebSocket = FakeWebSocket;
}

test('no-token client waits for hello and rejects when the server requires auth', async () => {
  installBrowserStubs();
  const ws = new WSClient(new EventBus(), {
    url: 'ws://localhost/ws', token: '', autoReconnect: false,
  });

  const ready = ws.connect();
  let settled = false;
  ready.then(() => { settled = true; }, () => { settled = true; });
  const socket = FakeWebSocket.last;
  socket.onopen();
  await Promise.resolve();
  assert.equal(settled, false, 'must not report ready before the hello frame');

  socket.onmessage({
    data: JSON.stringify({
      type: 'hello',
      data: { authed: false, token_required: true },
    }),
  });

  await assert.rejects(ready, /access token/);
  assert.equal(ws.authed, false);
});

test('setEndpoint rebuilds the default URL with the new token', async () => {
  installBrowserStubs();
  const ws = new WSClient(new EventBus(), {
    url: 'ws://old/ws', token: 'old-token', autoReconnect: false,
  });

  const ready = ws.setEndpoint(undefined, 'new token');
  ready.catch(() => {});

  assert.equal(ws.url, 'ws://localhost/ws?token=new%20token');
  assert.equal(ws.token, 'new token');
  ws.close();
  await ready.catch(() => {});
});

test('no-token client becomes ready when hello reports local auth', async () => {
  installBrowserStubs();
  const ws = new WSClient(new EventBus(), {
    url: 'ws://localhost/ws', token: '', autoReconnect: false,
  });

  const ready = ws.connect();
  const socket = FakeWebSocket.last;
  socket.onopen();
  socket.onmessage({
    data: JSON.stringify({
      type: 'hello',
      data: { authed: true, token_required: false },
    }),
  });

  await ready;
  assert.equal(ws.authed, true);
  ws.close();
});
