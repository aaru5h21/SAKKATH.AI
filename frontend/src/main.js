/**
 * main.js — bootstrap and glue.
 *
 * Wiring only: WS events → status/3D scene; UI actions → WS commands.
 * Layout follows the SAKKATH // CORE spec: big state + status line + chat.
 */
import { SceneManager } from './scene/SceneManager.js';
import { AppState } from './core/state.js';
import { WSClient } from './core/ws.js';
import { STATE_COLORS } from './core/protocol.js';
import { AudioReactiveController } from './audio/AudioReactiveController.js';
import { CursorController } from './hand/CursorController.js';
import { GestureUIBridge } from './hand/GestureUIBridge.js';
import { VisualPanel } from './ui/VisualPanel.js';
import { SettingsPanel } from './ui/SettingsPanel.js';
import { Onboarding } from './ui/Onboarding.js';

const $ = (id) => document.getElementById(id);

const state = new AppState();
const scene = new SceneManager($('app'), state);
const audio = new AudioReactiveController();
const cursor = new CursorController($('handCursor'), $('cursorLabel'));
const visualPanel = new VisualPanel($('visualPanel'));
const bus = state.bus;

const bridge = new GestureUIBridge({
  cursor,
  state,
  camera: scene.camera,
  panels: scene.panels,
  onParallax: (x, y) => scene.setCursorParallax(x, y),
});

const ws = new WSClient(bus);
const settingsPanel = new SettingsPanel(ws, toast);
const onboarding = new Onboarding(ws, toast);

// ══════════════════════════════════════════════════════════ HUD helpers ══

function toast(text, kind = 'info', ttl = 4200) {
  const box = $('toasts');
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = text;
  box.appendChild(el);
  while (box.children.length > 5) box.removeChild(box.firstChild);
  setTimeout(() => { el.classList.add('out'); setTimeout(() => el.remove(), 400); }, ttl);
}

const TOOL_CATEGORIES = [
  [/^(move_mouse|click|scroll|drag|type_text|press_keys|control_media)/, 'input', '⌨'],
  [/^(look_at_screen|find_text_on_screen|click_text_on_screen|screen|capture)/, 'screen', '◉'],
  [/^(list_files|read_file|write_file|delete_file|make_directory|move_file|copy_file|file)/, 'files', '▤'],
  [/^(run_command|shell|powershell|cmd)/, 'shell', '>_'],
  [/^(web_search|search_web|search|lookup)/, 'search', '◎'],
  [/^(remember|recall|forget|memory)/, 'memory', '◈'],
  [/^(reminder|set_reminder|list_reminders)/, 'reminders', '⏱'],
  [/^(open_application|open_url|open_path|launch|website)/, 'launch', '↗'],
  [/^(show_visual|clear_visual|annotate|highlight|visual)/, 'visual', '◇'],
];

let _toolActivityTimer = 0;

function toolActivityMeta(name) {
  const tool = String(name || 'tool');
  for (const [pattern, category, icon] of TOOL_CATEGORIES) {
    if (pattern.test(tool)) return { category, icon };
  }
  return { category: 'tool', icon: '◈' };
}

function showToolActivity(data) {
  const el = $('toolActivity');
  if (!el) return;
  const status = String(data?.status || 'running');
  const { category, icon } = toolActivityMeta(data?.tool);
  const terminal = status === 'ok' || status === 'failed' || status === 'denied';
  clearTimeout(_toolActivityTimer);
  el.dataset.category = category;
  el.querySelector('.tool-icon').textContent = icon;
  el.querySelector('.tool-name').textContent = data?.tool || 'tool';
  el.querySelector('.tool-state').textContent = status === 'running' ? 'RUNNING'
    : status === 'ok' ? 'DONE' : status.toUpperCase();
  el.classList.add('show');
  el.classList.toggle('ok', status === 'ok');
  el.classList.toggle('failed', status === 'failed' || status === 'denied');
  _toolActivityTimer = setTimeout(() => el.classList.remove('show'),
    terminal ? 2400 : 60000);
}

const STATE_PHRASE = {
  IDLE: 'All systems online. Awaiting orders, Sir.',
  LISTENING: 'Awaiting input, Sir.',
  THINKING: 'Running diagnostics...',
  SPEAKING: 'Communicating...',
  EXECUTING: 'Executing directive...',
  ERROR: 'Error detected.',
  OFF: 'Standby.',
};

let _replyText = '';
let _replyTimeout = 0;
let _replyUntil = 0;

function showReply(text) {
  if (!text) return;
  _replyText = text.length > 110 ? `${text.slice(0, 110)}…` : text;
  const line = $('coreLine');
  line.textContent = `› ${_replyText}`;
  line.style.color = '#7ae9ff';
  _replyUntil = Date.now() + 8000;
  clearTimeout(_replyTimeout);
  _replyTimeout = setTimeout(() => { renderState(); }, 8000);
}

function hexToRgba(hex, a) {
  const n = parseInt(hex.replace('#', ''), 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}

function renderState() {
  const name = state.assistantState || 'IDLE';
  const el = $('coreState');
  const color = STATE_COLORS[name] || '#4de3ff';
  el.textContent = name === 'IDLE' ? 'STANDBY' : name;
  el.style.color = color;
  el.style.textShadow = `0 0 24px ${hexToRgba(color, 0.55)}, 0 0 60px rgba(0,0,0,.6)`;
  // Don't clobber a just-shown reply: state changes (e.g. THINKING→IDLE right
  // after a turn) must not overwrite the answer until its display window ends.
  if (Date.now() >= _replyUntil) {
    $('coreLine').textContent = STATE_PHRASE[name] || 'All systems online. Awaiting orders, Sir.';
    $('coreLine').style.color = '';
  }
  scene.core.setState(name);
}

function showConfirm(payload) {
  const card = $('confirmCard');
  if (!payload) { card.classList.remove('show'); return; }
  $('confirmDesc').textContent = payload.description || payload.tool || 'confirm';
  const args = payload.args || {};
  $('confirmArgs').textContent = Object.keys(args).length
    ? JSON.stringify(args).slice(0, 180)
    : 'no arguments';
  card.classList.add('show');
}

// ═══════════════════════════════════════════════════ reminders panel ══

const reminderPanel = $('reminderPanel');

function formatDue(ts) {
  if (!ts || !Number.isFinite(Number(ts))) return 'NO TIME';
  const date = new Date(Number(ts) * 1000);
  const now = new Date();
  const time = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  if (date.toDateString() === now.toDateString()) return `TODAY ${time}`;
  const day = date.toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' });
  return `${day} ${time}`;
}

function reminderRow(item) {
  const row = document.createElement('div');
  row.className = 'reminder-item';

  const due = document.createElement('div');
  due.className = 'reminder-due';
  const repeat = item.repeat && item.repeat !== 'none' ? ` · ${item.repeat}` : '';
  due.textContent = `${formatDue(item.due_ts)}${repeat}`;

  const text = document.createElement('div');
  text.className = 'reminder-text';
  text.textContent = item.text || '';

  const actions = document.createElement('div');
  actions.className = 'reminder-actions';
  const snooze = document.createElement('button');
  snooze.type = 'button';
  snooze.textContent = '+5 MIN';
  snooze.addEventListener('click', () => reminderAction(
    'reminder.snooze', { id: item.id, minutes: 5 }, 'snoozed'));
  const done = document.createElement('button');
  done.type = 'button';
  done.textContent = 'DONE';
  done.addEventListener('click', () => reminderAction(
    'reminder.complete', { id: item.id }, 'completed'));
  const cancel = document.createElement('button');
  cancel.type = 'button';
  cancel.textContent = 'CANCEL';
  cancel.addEventListener('click', () => reminderAction(
    'reminder.cancel', { id: item.id }, 'cancelled'));
  actions.append(snooze, done, cancel);

  row.append(due, text, actions);
  return row;
}

function renderReminders() {
  const list = $('reminderList');
  list.replaceChildren();
  for (const item of state.reminders) list.appendChild(reminderRow(item));
  $('reminderEmpty').style.display = state.reminders.length ? 'none' : 'block';
  const btn = $('btnReminders');
  btn.textContent = state.reminders.length
    ? `REMINDERS ${state.reminders.length}`
    : 'REMINDERS';
  btn.classList.toggle('on', state.reminders.length > 0);
}

function toggleReminders(force) {
  const show = force ?? !reminderPanel.classList.contains('show');
  reminderPanel.classList.toggle('show', show);
  if (show) refreshReminders();
}

async function refreshReminders() {
  if (!ws.connected) return;
  try {
    const res = await ws.request('reminders.list', { status: 'pending', limit: 50 });
    state.setReminders(res?.reminders || []);
  } catch (_err) {
    // Reminders may be disabled server-side; the panel simply stays empty.
  }
}

async function reminderAction(topic, payload, verb) {
  try {
    await ws.request(topic, payload);
    toast(`reminder ${verb}`, 'ok');
    await refreshReminders();
  } catch (err) {
    toast(err.message, 'error');
  }
}

$('btnReminders').addEventListener('click', () => toggleReminders());
$('btnReminderClose').addEventListener('click', () => toggleReminders(false));
$('reminderForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const text = $('reminderText').value.trim();
  const when = $('reminderWhen').value.trim();
  if (!text || !when || !ws.connected) return;
  try {
    await ws.request('reminder.create', { text, when });
    $('reminderText').value = '';
    $('reminderWhen').value = '';
    toast('reminder set', 'ok');
    await refreshReminders();
  } catch (err) {
    toast(`reminder failed · ${err.message}`, 'error');
  }
});

bus.subscribe('state.reminders', () => renderReminders());

bus.subscribe('reminder.created', (_t, d) => {
  if (d?.reminder) state.upsertReminder(d.reminder);
});

bus.subscribe('reminder.snoozed', (_t, d) => {
  if (d?.reminder) state.upsertReminder(d.reminder);
});

bus.subscribe('reminder.cancelled', (_t, d) => {
  if (d?.reminder?.id) state.removeReminder(d.reminder.id);
});

bus.subscribe('reminder.fired', (_t, d) => {
  const reminder = d?.reminder;
  if (!reminder) return;
  if (d.next_due_ts) state.upsertReminder(reminder);
  else state.removeReminder(reminder.id);
  toast(`REMINDER · ${reminder.text}`, 'ok', 9000);
  refreshReminders();
});

// ══════════════════════════════════════════════════════════ bus wiring ══

bus.subscribe('assistant.state', (_t, d) => {
  if (d?.state) state.setAssistantState(d.state);
});

bus.subscribe('state.assistant', () => renderState());

bus.subscribe('assistant.transcript', (_t, d) => {
  if (!d || !d.text) return;
  state.pushTranscript({ role: d.role, text: d.text });
  if (d.role === 'assistant') showReply(d.text);
});

bus.subscribe('tool.pending', (_t, d) => {
  // The broker only accepts the owner's decision — don't show the card on
  // other clients (their approval would be silently ignored).
  const own = ws.hello?.client_id;
  if (d?.client_id && own && d.client_id !== own) return;
  state.setPendingConfirm(d);
  showConfirm(d);
  if (d) toast(`confirmation required · ${d.tool || ''}`, 'info');
});

bus.subscribe('tool.status', (_t, d) => {
  if (!d || d.initiated_by === 'system') return;
  state.setToolStatus(d.call_id || d.callId || '-', d);
  showToolActivity(d);
  if (d.status === 'ok' || d.status === 'failed' || d.status === 'denied') {
    if (d.call_id && d.call_id === state.pendingConfirm?.call_id) {
      state.clearPendingConfirm();
      showConfirm(null);
    }
    const noun = d.tool ? `${d.tool} ` : '';
    toast(`${noun}${d.status}${d.error ? ` · ${d.error}` : ''}`,
      d.status === 'ok' ? 'ok' : d.status === 'denied' ? 'info' : 'error');
  }
});

bus.subscribe('tool.executed', (_t, d) => {
  if (!d) return;
  if (d.ok === false) toast(`${d.tool || 'tool'} failed`, 'error');
});

bus.subscribe('audio.frame', (_t, d) => audio.push(d));

bus.subscribe('hand.cursor', (_t, d) => {
  if (!d) return;
  cursor.push(d);
  state.cursor.x = d.x; state.cursor.y = d.y;
  state.cursor.visible = (d.confidence ?? 1) > 0.01;
  state.cursor.pinching = !!d.pinching;
});

bus.subscribe('gesture.event', (_t, d) => {
  if (!d) return;
  bridge.handle(d.name, d.data || {});
});

bus.subscribe('camera.state', (_t, d) => {
  const starting = d?.state === 'starting';
  state.cameraAvailable = d?.available === true || d?.state === 'running';
  const btn = $('btnCam');
  btn.classList.toggle('on', state.cameraAvailable === true);
  btn.classList.toggle('none', state.cameraAvailable !== true);
  btn.textContent = starting ? 'CAM …' : (state.cameraAvailable ? 'CAM ON' : 'CAM OFF');
});

bus.subscribe('voice.state', (_t, d) => {
  // Pipeline state changes (LISTENING/SPEAKING/…) omit `available`; only
  // update the mic toggle when availability is actually reported, otherwise
  // those events would wrongly reset the button to "MIC OFF".
  const btn = $('btnVoice');
  if (d?.state === 'STARTING') {
    btn.textContent = 'MIC …';
    btn.classList.remove('on');
    return;
  }
  if (d?.available == null) return;
  state.voiceAvailable = !!d.available;
  btn.classList.toggle('on', !!d.available);
  btn.classList.toggle('none', !d.available);
  btn.textContent = d.available ? 'MIC ON' : 'MIC OFF';
});

bus.subscribe('voice.skipped', (_t, d) => {
  state.voiceAvailable = false;
  const btn = $('btnVoice');
  btn.textContent = 'MIC N/A';
  btn.classList.add('none');
  toast(`voice unavailable · ${d?.reason || 'not configured'}`, 'info', 6000);
});

bus.subscribe('voice.error', (_t, d) => toast(`voice · ${d?.error || 'error'}`, 'error'));

bus.subscribe('transport.state', (_t, d) => {
  const wasConnected = state.connected;
  state.connected = !!d?.connected;
  if (!state.connected && wasConnected && !d?.intentional) {
    toast('connection lost — retrying', 'info');
  }
  if (state.connected) refreshReminders();
});

bus.subscribe('transport.auth', (_t, d) => {
  if (d?.authed) state.connected = true;
  else toast('access denied', 'error');
});

bus.subscribe('transport.retrying', () => {});

bus.subscribe('transport.latency', (_t, d) => {
  if (d?.ms != null) state.latencyMs = d.ms;
});

function availability(v) {
  if (v == null) return null;
  if (typeof v === 'boolean') return v;
  return v.available ?? null;
}

function applySnapshot(d) {
  if (!d) return;
  if (d.assistant_state) state.setAssistantState(d.assistant_state);
  if (Array.isArray(d.tools)) state.tools = d.tools;
  const voiceAvailable = availability(d.voice);
  if (voiceAvailable != null) {
    state.voiceAvailable = voiceAvailable;
    const btn = $('btnVoice');
    btn.classList.toggle('on', state.voiceAvailable);
    btn.classList.toggle('none', !state.voiceAvailable);
    btn.textContent = state.voiceAvailable ? 'MIC ON' : 'MIC OFF';
  }
  const visionAvailable = availability(d.vision);
  if (visionAvailable != null) {
    state.cameraAvailable = visionAvailable;
    const btn = $('btnCam');
    btn.classList.toggle('on', state.cameraAvailable);
    btn.classList.toggle('none', !state.cameraAvailable);
    btn.textContent = state.cameraAvailable ? 'CAM ON' : 'CAM OFF';
  }
}

bus.subscribe('system.snapshot', (_t, d) => applySnapshot(d));
bus.subscribe('system.startup', (_t, d) => applySnapshot(d));

bus.subscribe('*', (topic) => {
  if (topic !== 'log.event') state.eventCount += 1;
});

bus.subscribe('hello', (_t) => {
  state.connected = true;
});

bus.subscribe('system.error', (_t, d) => toast(d?.message || 'system error', 'error', 6000));

bus.subscribe('chat.response', (_t, d) => {
  const text = d?.text || d?.reply;
  if (text) showReply(text);
});

bus.subscribe('ui.toast', (_t, d) => { if (d?.text) toast(d.text, d.kind || 'info'); });

bus.subscribe('ui.visual', (_t, d) => visualPanel.show(d));

bus.subscribe('ui.toggle_visible', (_t, d) => {
  if (d?.force === 'hide' || d?.force === 'show') {
    setInterfaceHidden(d.force === 'hide');
  } else if (typeof d?.visible === 'boolean') {
    setInterfaceHidden(!d.visible);
  } else {
    setInterfaceHidden(!document.body.classList.contains('interface-hidden'));
  }
});

bus.subscribe('update.status', (_t, d) => {
  if (d?.update_available) toast('A Sakkath update is available', 'info', 7000);
});

function setInterfaceHidden(hidden) {
  document.body.classList.toggle('interface-hidden', hidden);
  if (hidden) settingsPanel.hide();
}

// ═════════════════════════════════════════════════════════ HUD actions ══

function submitChat() {
  const input = $('chatInput');
  const text = input.value.trim();
  if (!text || !ws.connected) return;
  state.pushTranscript({ role: 'user', text });
  input.value = '';
  ws.send('chat.submit', { text });
}

$('chatBar').addEventListener('submit', (e) => { e.preventDefault(); submitChat(); });

$('btnArea').addEventListener('click', async () => {
  try {
    await ws.request('screen.ask_area', {}, 15000);
    toast('drag a rectangle on screen to capture context', 'info', 6000);
  } catch (err) {
    toast(`area capture failed - ${err.message}`, 'error');
  }
});

$('btnStop').addEventListener('click', async () => {
  try {
    await ws.request('assistant.stop', {}, 10000);
    toast('stopped', 'info');
  } catch (err) {
    toast(`stop failed - ${err.message}`, 'error');
  }
});

$('btnRestoreHud').addEventListener('click', () => setInterfaceHidden(false));

$('btnVoice').addEventListener('click', async () => {
  const btn = $('btnVoice');
  const on = state.voiceAvailable !== true;
  if (on) btn.textContent = 'MIC …';
  try {
    await ws.request('voice.toggle', { on });
    if (on) toast('microphone on — speak now', 'info');
    else btn.textContent = 'MIC OFF';
  } catch (err) {
    btn.textContent = state.voiceAvailable ? 'MIC ON' : 'MIC OFF';
    toast(`voice toggle failed · ${err.message}`, 'error');
  }
});

$('btnCam').addEventListener('click', async () => {
  const btn = $('btnCam');
  const on = state.cameraAvailable !== true;
  if (on) btn.textContent = 'CAM …';
  try {
    await ws.request('vision.toggle', { on });
    if (on) toast('camera on — show your hand', 'info');
    else btn.textContent = 'CAM OFF';
  } catch (err) {
    btn.textContent = state.cameraAvailable ? 'CAM ON' : 'CAM OFF';
    toast(`camera toggle failed · ${err.message}`, 'error');
  }
});

$('confirmApprove').addEventListener('click', async () => {
  const callId = state.pendingConfirm?.call_id;
  if (!callId) return;
  try {
    await ws.request('tool.confirm', { call_id: callId, approved: true });
    state.clearPendingConfirm(); showConfirm(null);
  } catch (err) { toast(err.message, 'error'); }
});

$('confirmDeny').addEventListener('click', async () => {
  const callId = state.pendingConfirm?.call_id;
  if (!callId) return;
  try {
    await ws.request('tool.confirm', { call_id: callId, approved: false });
    state.clearPendingConfirm(); showConfirm(null);
    toast('action denied', 'info');
  } catch (err) { toast(err.message, 'error'); }
});

// ══════════════════════════════════════════════════════════ frame loop ══

scene.onFrame = (dt, elapsed) => {
  const out = audio.update(dt, { state: state.assistantState });
  audio.applyTargets({
    core: scene.core,
    rings: scene.rings,
    field: scene.field,
    onBloom: (v) => scene.setBloom(v),
  });

  const ndc = cursor.update(dt);
  if (cursor.visible) {
    state.cursor.x = ndc.x; state.cursor.y = ndc.y;
    bridge.update();
  } else {
    // Hand lost / hidden: ease the camera parallax back to center instead of
    // leaving it stuck at the last cursor position.
    bridge.onParallax(0, 0);
  }

  // silence → gentle baseline glow so the scene never goes fully dead
  if (!audio.live) {
    scene.core.setAudio({ displace: 0.02 + Math.sin(elapsed * 1.3) * 0.005, scaleBoost: 0, glowBoost: 0.12, rms: 0, bands: [0, 0, 0] });
    scene.rings.setAudio({ speedBoost: 0, radiusBoost: 0, opacityBoost: 0 });
    scene.setBloom(0.60 + Math.sin(elapsed * 0.9) * 0.05);
  }
};

// ══════════════════════════════════════════════════════════════ boot ══

function boot() {
  scene.start();

  try {
    renderState();
  } catch (err) {
    console.error('[hud] initial render failed', err);
  }

  ws.connect().then(async () => {
    ws.send('audio.subscribe', { on: true });
    try {
      applySnapshot(await ws.request('state.get'));
    } catch (_err) { /* snapshot is best-effort */ }
    try {
      const info = await ws.request('tool.invoke', {
        name: 'get_system_information', args: { detail: 'standard' },
      }, 20000);
      if (info?.ok) state.systemInfo = info.data;
    } catch (_err) { /* telemetry is best-effort */ }
    await refreshReminders();
    toast('SAKKATH online', 'ok');
    onboarding.maybeShow();
  }).catch((err) => {
    toast(`connection failed · ${err.message}`, 'error', 8000);
  });
}

window.addEventListener('beforeunload', () => {
  ws.close();
  scene.dispose();
});

boot();