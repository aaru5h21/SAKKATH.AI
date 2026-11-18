/**
 * main.js — bootstrap and glue.
 *
 * Wiring only: WS events → status/3D scene; UI actions → WS commands.
 * Layout: big state + status line + chat.
 */
import { SceneManager } from './scene/SceneManager.js';
import { AppState } from './core/state.js';
import { WSClient } from './core/ws.js';
import { CHARACTERS, characterById } from './core/buddies.js';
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
const cursor = new CursorController();
const visualPanel = new VisualPanel($('visualPanel'));
const bus = state.bus;

const bridge = new GestureUIBridge({
  cursor,
  state,
  camera: scene.camera,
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

const STATE_LABEL = {
  IDLE: 'Standing by',
  LISTENING: 'Listening',
  THINKING: 'Thinking',
  SPEAKING: 'Answering',
  EXECUTING: 'Executing',
  ERROR: 'Error',
  OFF: 'Standby',
};

const STATE_PHRASE = {
  IDLE: 'Ask me anything. I answer straight, no chat.',
  LISTENING: 'Go ahead, I am listening.',
  THINKING: 'Working it out...',
  SPEAKING: 'Here you go.',
  EXECUTING: 'Executing directive...',
  ERROR: 'Something needs attention.',
  OFF: 'Standby.',
};

function showReply(text) {
  if (!text) return;
  const caption = $('caption');
  if (caption) caption.textContent = text.length > 240 ? `${text.slice(0, 240)}…` : text;
}

function renderTranscript(entry) {
  const lines = $('transcriptLines');
  if (!lines || !entry?.text) return;
  const row = document.createElement('p');
  row.className = `transcript-line ${entry.role === 'user' ? 'user' : 'assistant'}`;
  const label = document.createElement('b');
  label.textContent = entry.role === 'user' ? 'YOU' : 'AI';
  row.append(label, document.createTextNode(` ${entry.text}`));
  lines.appendChild(row);
  while (lines.children.length > 80) lines.removeChild(lines.firstChild);
  lines.scrollTop = lines.scrollHeight;
}

function hexToRgb(hex) {
  const value = String(hex || '').replace('#', '');
  if (!/^[0-9a-f]{6}$/i.test(value)) return '255, 214, 10';
  const number = parseInt(value, 16);
  return `${(number >> 16) & 255}, ${(number >> 8) & 255}, ${number & 255}`;
}

function renderState() {
  const name = state.assistantState || 'IDLE';
  $('coreState').textContent = STATE_LABEL[name] || name;
  $('coreLine').textContent = STATE_PHRASE[name] || STATE_PHRASE.IDLE;
  document.querySelectorAll('#stateChips [data-state]').forEach((chip) => {
    chip.classList.toggle('active', chip.dataset.state === name);
  });
}

function renderBuddy() {
  const character = characterById(state.character) || CHARACTERS[0];
  document.documentElement.style.setProperty('--accent', character.accent);
  document.documentElement.style.setProperty('--cyan', character.accent);
  document.documentElement.style.setProperty('--cyan-rgb', hexToRgb(character.accent));
  $('buddyName').textContent = character.name;
  $('buddyKn').textContent = character.kn;
  $('buddyRole').textContent = character.voice
    ? `${character.role}  |  ${character.voice}`
    : character.role;
  $('chatInput').placeholder = `Ask ${character.name}: brief me, triage my inbox...`;
  $('caption').textContent = `Ask ${character.name} anything. I answer straight, no chat.`;
  const meta = $('meta');
  meta.replaceChildren();
  const voiceChip = document.createElement('span');
  voiceChip.className = 'chip';
  voiceChip.textContent = character.voice;
  meta.appendChild(voiceChip);
  document.querySelectorAll('#picker .pick').forEach((button) => {
    button.setAttribute('aria-pressed', String(button.dataset.character === state.character));
  });
  scene.setCharacter(state.character);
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
bus.subscribe('state.character', () => renderBuddy());

for (const character of CHARACTERS) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'pick';
  button.dataset.character = character.id;
  button.setAttribute('aria-pressed', 'false');
  button.setAttribute('aria-label', `Pick ${character.name}`);
  button.innerHTML = `<span class="mini" style="--mini:${character.accent}">${character.icon}</span>${character.name}`;
  button.addEventListener('click', () => state.setCharacter(character.id));
  $('picker').appendChild(button);
}

state.bus.subscribe('transcript', (_t, entry) => renderTranscript(entry));

bus.subscribe('assistant.transcript', (_t, d) => {
  if (!d || !d.text) return;
  if (d.role === 'assistant') showReply(d.text);
});

bus.subscribe('voice.line', (_t, d) => {
  if (d?.text) state.pushTranscript({ role: 'assistant', text: d.text });
});

bus.subscribe('voice.utterance', (_t, d) => {
  if (d?.text) state.pushTranscript({ role: 'user', text: d.text });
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
  if (d?.state === 'error' && d.reason) toast(`camera · ${d.reason}`, 'error', 6000);
});

function setVoiceButtons(available, starting = false, unavailable = false) {
  const top = $('btnVoice');
  const inline = $('btnMic');
  const text = starting ? 'MIC …' : unavailable ? 'MIC N/A' : available ? 'MIC ON' : 'MIC OFF';
  top.textContent = text;
  top.classList.toggle('on', !!available && !starting && !unavailable);
  top.classList.toggle('none', !available || unavailable);
  inline.textContent = starting ? '…' : 'MIC';
  inline.classList.toggle('on', !!available && !starting && !unavailable);
  inline.setAttribute('aria-pressed', String(!!available && !starting && !unavailable));
}

bus.subscribe('voice.state', (_t, d) => {
  if (d?.state === 'STARTING') {
    setVoiceButtons(false, true);
    return;
  }
  if (d?.available == null) return;
  const failed = String(d.state || '').toLowerCase() === 'error';
  state.voiceAvailable = !!d.available && !failed;
  setVoiceButtons(state.voiceAvailable, false, failed);
  if (failed && d.reason) toast(`voice · ${d.reason}`, 'error', 6000);
});

bus.subscribe('voice.skipped', (_t, d) => {
  state.voiceAvailable = false;
  setVoiceButtons(false, false, true);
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
    setVoiceButtons(state.voiceAvailable);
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

async function toggleVoice() {
  const on = state.voiceAvailable !== true;
  if (on) setVoiceButtons(false, true);
  try {
    await ws.request('voice.toggle', { on });
    if (on) toast('microphone on — speak now', 'info');
    else setVoiceButtons(false);
  } catch (err) {
    setVoiceButtons(state.voiceAvailable);
    toast(`voice toggle failed · ${err.message}`, 'error');
  }
}

$('btnVoice').addEventListener('click', toggleVoice);
$('btnMic').addEventListener('click', toggleVoice);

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
  scene.setBuddyLevel((out.rms || 0) + (out.beat || 0) * 0.4);
  audio.applyTargets({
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
    scene.setBloom(0.60 + Math.sin(elapsed * 0.9) * 0.05);
  }
};

// ══════════════════════════════════════════════════════════════ boot ══

function boot() {
  renderBuddy();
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