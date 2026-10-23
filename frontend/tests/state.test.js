import { test } from 'node:test';
import assert from 'node:assert/strict';

import { AppState } from '../src/core/state.js';

test('setToolStatus uses an internal topic (no feedback into tool.status subscribers)', () => {
  const state = new AppState();
  let calls = 0;
  state.bus.subscribe('tool.status', (_topic, data) => {
    calls += 1;
    state.setToolStatus(data.call_id, data);
  });

  state.bus.emit('tool.status', { call_id: 'c1', tool: 'search_web', status: 'ok' });

  assert.equal(calls, 1, 'handler must run exactly once, not recurse');
  assert.equal(state.toolStatus.get('c1').status, 'ok');
});

test('setPendingConfirm uses an internal topic (no feedback into tool.pending subscribers)', () => {
  const state = new AppState();
  let calls = 0;
  state.bus.subscribe('tool.pending', (_topic, data) => {
    calls += 1;
    state.setPendingConfirm(data);
  });

  state.bus.emit('tool.pending', { call_id: 'c2', tool: 'take_screenshot' });

  assert.equal(calls, 1, 'handler must run exactly once, not recurse');
  assert.equal(state.pendingConfirm.call_id, 'c2');
});
