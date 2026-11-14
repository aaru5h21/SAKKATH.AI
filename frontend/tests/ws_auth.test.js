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

test('connect() returns the same pending ready promise', async () => {
  installBrowserStubs();
  const ws = new WSClient(new EventBus(), {
    url: 'ws://localhost/ws', token: '', autoReconnect: false,
  });

  const first = ws.connect();
  const second = ws.connect();
  assert.equal(first, second);
  ws.close();
  await first.catch(() => {});
});

test('setEndpoint rejects a pending ready promise instead of orphaning it', async () => {
  installBrowserStubs();
  const ws = new WSClient(new EventBus(), {
    url: 'ws://old/ws', token: '', autoReconnect: false,
  });

  const pending = ws.connect();
  const rejected = assert.rejects(pending, /endpoint changed/);

  const next = ws.setEndpoint('ws://new/ws', '');
  next.catch(() => {});

  await rejected;
  assert.equal(ws.url, 'ws://new/ws');
  ws.close();
  await next.catch(() => {});
});

test('a stale closing socket cannot tear down the replacement connection', async () => {
  installBrowserStubs();
  const ws = new WSClient(new EventBus(), {
    url: 'ws://localhost/ws', token: '', autoReconnect: false,
  });

  const ready = ws.connect();
  const stale = FakeWebSocket.last;
  stale.readyState = 1;                       // OPEN
  stale.onopen();

  stale.readyState = 2;                       // CLOSING (close event pending)
  ws._open();                                 // forces a replacement socket
  const live = FakeWebSocket.last;
  assert.notEqual(live, stale);
  assert.equal(stale.onclose, null, 'stale close handler must be detached');

  live.readyState = 1;
  live.onopen();
  ws._open();                                 // already live → no new socket
  assert.equal(FakeWebSocket.last, live);

  ws.close();
  await ready.catch(() => {});
});
