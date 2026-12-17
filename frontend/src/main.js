/**
 * main.js — bootstrap and glue.
 *
 * Wiring only: WS events → status/scene/HUD; UI actions → WS commands.
 * Layout: logo + state readout with Stop + answer zone + ask bar + picker.
 */
import { inject } from '@vercel/analytics';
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
import { preferences } from './core/preferences.js';
import { setLanguage, t } from './core/i18n.js';
import { usage } from './core/usage.js';
import { Menus } from './ui/Menus.js';
import { QuickActions } from './ui/QuickActions.js';
import { TranscriptDrawer } from './ui/TranscriptDrawer.js';
import { KeyboardShortcuts } from './ui/KeyboardShortcuts.js';
import { Splash } from './ui/Splash.js';
import { DailyBriefing } from './ui/DailyBriefing.js';
import { greeting, IdleJokes } from './ui/Polish.js';

const $ = (id) => document.getElementById(id);

const state = new AppState();
let scene;
try {
  scene = new SceneManager($('app'), state);
} catch (err) {
  console.error('SceneManager init failed', err);
  const noop = () => {};
  const cam = { position: { x: 0, y: 0.6, z: 8.4, set: noop }, aspect: 1, updateProjectionMatrix: noop, lookAt: noop };
  scene = { camera: cam, start: noop, dispose: noop, setCharacter: noop, setBloom: noop, setBuddyLevel: noop, setLowPower: noop, setCursorParallax: noop, setGaze: noop, onFrame: null };
}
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
const splash = new Splash({
  reduced: preferences.get('look.reduceMotion')
    || (typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches),
});
const settingsPanel = new SettingsPanel(ws, toast, { prefs: preferences });
const onboarding = new Onboarding(ws, toast);
const transcriptDrawer = new TranscriptDrawer({ toast });
const quickActions = new QuickActions({
  toast,
  onPrompt: (prompt) => {
    const input = $('chatInput');
    if (input) { input.value = prompt; input.focus(); }
    submitChat();
  },
  onSend: (text) => {
    if (!text || !ws.connected) return;
    ws.send('chat.submit', { text: `Send this draft: ${text}` });
  },
});
const menus = new Menus({
  prefs: preferences,
  toast,
  onTeamChange: (name) => toast(`Workspace: ${name}`, 'ok'),
  onIntro: () => onboarding.show(),
});
const dailyBriefing = new DailyBriefing({
  prefs: preferences,
  toast,
  onBrief: () => {
    if (!ws.connected) return;
    const text = t('briefing.run');
    state.pushTranscript({ role: 'user', text });
    ws.send('chat.submit', { text, source: 'briefing' });
    usage.record('briefing');
  },
});

// ══════════════════════════════════════════════════════════ HUD helpers ══

function toast(text, kind = 'info', ttl = 4200) {
  const box = $('toasts');
  if (!box) return;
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

const STATE_GLOW = {
  IDLE: '#5ED3F3', LISTENING: '#5cffb1', THINKING: '#FFD60A',
  SPEAKING: '#C48BFF', EXECUTING: '#FF7A59', ERROR: '#ff4d6d', OFF: '#8FA6D6',
};

let _captionTimer = 0;

function showReply(text) {
  if (!text) return;
  const caption = $('caption');
  if (!caption) return;
  caption.textContent = text.length > 240 ? `${text.slice(0, 240)}…` : text;
  caption.classList.remove('faded');
  clearTimeout(_captionTimer);
  _captionTimer = setTimeout(() => caption.classList.add('faded'), 8000);
}

function renderTranscript(entry) {
  transcriptDrawer.add(entry);
}

function hexToRgb(hex) {
  const value = String(hex || '').replace('#', '');
  if (!/^[0-9a-f]{6}$/i.test(value)) return '255, 214, 10';
  const number = parseInt(value, 16);
  return `${(number >> 16) & 255}, ${(number >> 8) & 255}, ${number & 255}`;
}

function renderState() {
  const name = state.assistantState || 'IDLE';
  if ($('coreState')) $('coreState').textContent = t(`state.${name}`);
  if ($('coreLine')) $('coreLine').textContent = t(`phrase.${name}`);
  document.documentElement.style.setProperty('--state-glow', STATE_GLOW[name] || STATE_GLOW.IDLE);
  document.body.dataset.state = String(name).toLowerCase();
  document.querySelectorAll('#stateChips [data-state]').forEach((chip) => {
    chip.classList.toggle('active', chip.dataset.state === name);
  });
  if ($('stopLabel')) $('stopLabel').textContent = t('ui.stop').toUpperCase();
}

function renderConnection() {
  const online = !!state.connected;
  const dot = $('connDot');
  const banner = $('connectionBanner');
  dot?.classList.toggle('online', online);
  dot?.classList.toggle('retrying', !online);
  if (dot) dot.title = online ? t('ui.online') : t('ui.offline');
  if (banner) {
    banner.hidden = online;
    banner.textContent = t('ui.retrying');
  }
}

function renderBuddy(typed = false) {
  const character = characterById(state.character) || CHARACTERS[0];
  const follows = preferences.get('look.accentFollowsBuddy', true);
  const accent = follows ? character.accent : '#FFD60A';
  document.documentElement.style.setProperty('--accent', accent);
  document.documentElement.style.setProperty('--cyan', accent);
  document.documentElement.style.setProperty('--cyan-rgb', hexToRgb(accent));
  if ($('buddyName')) $('buddyName').textContent = character.name;
  if ($('buddyKn')) $('buddyKn').textContent = character.kn;
  if ($('buddyRole')) $('buddyRole').textContent = character.voice
    ? `${character.role}  |  ${character.voice}` : character.role;
  if ($('chatInput')) $('chatInput').placeholder = t('ui.askPlaceholder', { name: character.name });
  if (!typed) showReply(`${greeting()}, ${character.name}. ${t('phrase.IDLE')}`);

  const meta = $('meta');
  if (meta) {
    meta.replaceChildren();
    const voiceChip = document.createElement('span');
    voiceChip.className = 'chip';
    voiceChip.textContent = preferences.get('voice.profile') || character.voice;
    meta.appendChild(voiceChip);
  }
  document.querySelectorAll('#picker .pick').forEach((button) => {
    button.setAttribute('aria-pressed', String(button.dataset.character === state.character));
  });
  scene.setCharacter(state.character);
}

function showConfirm(payload) {
  const card = $('confirmCard');
  if (!card) return;
  if (!payload) { card.classList.remove('show'); return; }
  $('confirmDesc').textContent = payload.description || payload.tool || 'confirm';
  const args = payload.args || {};
  $('confirmArgs').textContent = Object.keys(args).length
    ? JSON.stringify(args).slice(0, 180) : 'no arguments';
  card.classList.add('show');
}

const DRAFT_PATTERN = /^\s*(to|subject|dear|hi|hello)\b|\b(draft|proposed reply|here'?s a (short )?reply)\b/i;

function isDraft(text) {
  return typeof text === 'string' && text.length > 40 && DRAFT_PATTERN.test(text);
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
    ? `${t('reminders')} ${state.reminders.length}` : t('reminders');
  btn.classList.toggle('on', state.reminders.length > 0);
  menus.setReminderCount(state.reminders.length);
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
bus.subscribe('reminder.created', (_t, d) => { if (d?.reminder) state.upsertReminder(d.reminder); });
bus.subscribe('reminder.snoozed', (_t, d) => { if (d?.reminder) state.upsertReminder(d.reminder); });
bus.subscribe('reminder.cancelled', (_t, d) => { if (d?.reminder?.id) state.removeReminder(d.reminder.id); });
bus.subscribe('reminder.fired', (_t, d) => {
  const reminder = d?.reminder;
  if (!reminder) return;
  if (d.next_due_ts) state.upsertReminder(reminder);
  else state.removeReminder(reminder.id);
  toast(`REMINDER · ${reminder.text}`, 'ok', 9000);
  refreshReminders();
});

// ════════════════════════════════════════════════════ preferences ══

function applyPreference(path, value) {
  if (path === 'language') {
    setLanguage(value);
    quickActions.applyLanguage();
    transcriptDrawer.applyLanguage();
    renderState();
    renderBuddy(true);
  } else if (path === 'look.reduceMotion') {
    document.body.classList.toggle('reduce-motion', !!value);
    splash.reduced = !!value;
  } else if (path === 'look.lowPower3D') {
    scene.setLowPower(!!value);
  } else if (path === 'look.accentFollowsBuddy') {
    renderBuddy(true);
  } else if (path === 'voice.profile' || path === 'voice.pitch' || path === 'voice.speed') {
    renderBuddy(true);
  } else if (path === 'voice.wakeWord') {
    const words = String(value || '').split(/[,;|]/).map((w) => w.trim()).filter(Boolean);
    ws.request('settings.update', {
      changes: { 'voice.wake_words': words.length ? words : ['sakkath'] },
    }).catch(() => {});
  } else if (path === 'team.name') {
    const btn = $('btnAccount');
    if (btn) btn.textContent = String(value || 'P').slice(0, 2).toUpperCase();
  } else if (path === 'privacy.rememberPreferences') {
    if (!value) toast('Preferences stay on this device for this session.', 'info');
  }
}

function applyAllPreferences() {
  setLanguage(preferences.get('language', 'en-IN'));
  document.body.classList.toggle('reduce-motion', !!preferences.get('look.reduceMotion'));
  scene.setLowPower(!!preferences.get('look.lowPower3D'));
  const btn = $('btnAccount');
  if (btn) btn.textContent = String(preferences.get('team.name', 'Personal')).slice(0, 2).toUpperCase();
  renderBuddy(true);
}

preferences.subscribe(applyPreference);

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
  button.addEventListener('click', () => {
    state.setCharacter(character.id);
    preferences.set('onboarding.buddyId', character.id);
    preferences.set('onboarding.buddyChosen', true);
    usage.record('buddy');
  });
  $('picker').appendChild(button);
}

state.bus.subscribe('transcript', (_t, entry) => {
  renderTranscript(entry);
  if (entry?.role === 'user') usage.record('chat');
});

bus.subscribe('assistant.transcript', (_t, d) => {
  if (!d || !d.text) return;
  if (d.role === 'assistant') {
    if (isDraft(d.text)) quickActions.showDraft(d.text, 'draft');
    else showReply(d.text);
  }
});

bus.subscribe('voice.line', (_t, d) => { if (d?.text) state.pushTranscript({ role: 'assistant', text: d.text }); });
bus.subscribe('voice.utterance', (_t, d) => {
  if (d?.text) { state.pushTranscript({ role: 'user', text: d.text }); usage.record('voice'); }
});

bus.subscribe('tool.pending', (_t, d) => {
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
    if (d.status === 'ok') {
      usage.record('tool');
      splash.sparkle();
      if (/calendar|event|reminder/i.test(d.tool || '')) toast(t('event.created'), 'ok');
    }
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
bus.subscribe('gesture.event', (_t, d) => { if (d) bridge.handle(d.name, d.data || {}); });

function setCameraButtons(available, starting = false) {
  const btn = $('btnCam');
  if (!btn) return;
  btn.classList.toggle('on', !!available && !starting);
  btn.classList.toggle('none', !available);
  btn.setAttribute('aria-pressed', String(!!available && !starting));
  btn.title = starting ? 'CAM …' : available ? 'CAM ON' : 'CAM OFF';
}

bus.subscribe('camera.state', (_t, d) => {
  const starting = d?.state === 'starting';
  state.cameraAvailable = d?.available === true || d?.state === 'running';
  setCameraButtons(state.cameraAvailable, starting);
  if (d?.state === 'error' && d.reason) toast(`camera · ${d.reason}`, 'error', 6000);
});

function setVoiceButtons(available, starting = false, unavailable = false) {
  const top = $('btnVoice');
  const inline = $('btnMic');
  const on = !!available && !starting && !unavailable;
  if (top) {
    top.classList.toggle('on', on);
    top.classList.toggle('none', !on);
    top.setAttribute('aria-pressed', String(on));
    top.title = starting ? 'MIC …' : unavailable ? 'MIC N/A' : on ? 'MIC ON' : 'MIC OFF';
  }
  if (inline) {
    inline.textContent = starting ? '…' : 'MIC';
    inline.classList.toggle('on', on);
    inline.setAttribute('aria-pressed', String(on));
  }
}

bus.subscribe('voice.state', (_t, d) => {
  if (d?.state === 'STARTING') { setVoiceButtons(false, true); return; }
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
    toast(t('ui.retrying'), 'info');
  }
  renderConnection();
  if (state.connected) refreshReminders();
});
bus.subscribe('transport.auth', (_t, d) => {
  if (d?.authed) state.connected = true;
  else toast('access denied', 'error');
  renderConnection();
});
bus.subscribe('transport.latency', (_t, d) => { if (d?.ms != null) state.latencyMs = d.ms; });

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
  if (voiceAvailable != null) { state.voiceAvailable = voiceAvailable; setVoiceButtons(voiceAvailable); }
  const visionAvailable = availability(d.vision);
  if (visionAvailable != null) { state.cameraAvailable = visionAvailable; setCameraButtons(visionAvailable); }
}

bus.subscribe('system.snapshot', (_t, d) => applySnapshot(d));
bus.subscribe('system.startup', (_t, d) => applySnapshot(d));
bus.subscribe('*', (topic) => { if (topic !== 'log.event') state.eventCount += 1; });
bus.subscribe('hello', (_t) => { state.connected = true; renderConnection(); });
bus.subscribe('system.error', (_t, d) => toast(d?.message || 'system error', 'error', 6000));

bus.subscribe('chat.response', (_t, d) => {
  const text = d?.text || d?.reply;
  if (text) {
    if (isDraft(text)) quickActions.showDraft(text, 'draft');
    else showReply(text);
    if (d?.stopped) toast('Stopped.', 'info');
  }
});

bus.subscribe('ui.draft', (_t, d) => {
  if (d?.text) quickActions.showDraft(d.text, d.kind || 'draft');
});
bus.subscribe('ui.toast', (_t, d) => { if (d?.text) toast(d.text, d.kind || 'info'); });
bus.subscribe('ui.visual', (_t, d) => visualPanel.show(d));

bus.subscribe('ui.toggle_visible', (_t, d) => {
  if (d?.force === 'hide' || d?.force === 'show') setInterfaceHidden(d.force === 'hide');
  else if (typeof d?.visible === 'boolean') setInterfaceHidden(!d.visible);
  else setInterfaceHidden(!document.body.classList.contains('interface-hidden'));
});

bus.subscribe('update.status', (_t, d) => {
  if (d?.update_available) toast('A Sakkath update is available', 'info', 7000);
});

function setInterfaceHidden(hidden) {
  document.body.classList.toggle('interface-hidden', hidden);
  if (hidden) settingsPanel.hide();
}

// ═════════════════════════════════════════════════════ HUD actions ══

function submitChat() {
  const input = $('chatInput');
  const text = input.value.trim();
  if (!text || !ws.connected) return;
  state.pushTranscript({ role: 'user', text });
  input.value = '';
  ws.send('chat.submit', { text });
}

$('chatBar').addEventListener('submit', (e) => { e.preventDefault(); submitChat(); });

async function askArea() {
  try {
    await ws.request('screen.ask_area', {}, 15000);
    toast('drag a rectangle on screen to capture context', 'info', 6000);
  } catch (err) {
    toast(`area capture failed - ${err.message}`, 'error');
  }
}
$('btnArea').addEventListener('click', askArea);

async function stopAssistant() {
  try {
    await ws.request('assistant.stop', {}, 10000);
    toast('stopped', 'info');
    quickActions.hide();
  } catch (err) {
    toast(`stop failed - ${err.message}`, 'error');
  }
}
$('btnStop').addEventListener('click', stopAssistant);
$('btnRestoreHud').addEventListener('click', () => setInterfaceHidden(false));

async function setVoice(on) {
  if (on) setVoiceButtons(false, true);
  try {
    await ws.request('voice.toggle', { on });
    if (on) toast('microphone starting — speak after it turns on', 'info');
    else setVoiceButtons(false);
  } catch (err) {
    setVoiceButtons(state.voiceAvailable);
    toast(`voice toggle failed · ${err.message}`, 'error');
  }
}

function toggleVoice() { return setVoice(state.voiceAvailable !== true); }
$('btnVoice').addEventListener('click', toggleVoice);
$('btnMic').addEventListener('click', toggleVoice);

$('btnCam').addEventListener('click', async () => {
  const on = state.cameraAvailable !== true;
  if (on) setCameraButtons(false, true);
  try {
    await ws.request('vision.toggle', { on });
    if (on) toast('camera starting — show your hand when it turns on', 'info');
    else setCameraButtons(false);
  } catch (err) {
    setCameraButtons(state.cameraAvailable);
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

menus.bindBriefing(() => dailyBriefing.runNow());

new KeyboardShortcuts({
  prefs: preferences,
  onTalkDown: () => setVoice(true),
  onTalkUp: () => setVoice(false),
  onStop: stopAssistant,
  onFocus: () => { $('chatInput')?.focus(); $('chatInput')?.select(); },
});

new IdleJokes({
  getCharacter: () => state.character,
  show: (joke) => showReply(joke),
});

window.addEventListener('pointermove', (event) => {
  const x = (event.clientX / Math.max(1, window.innerWidth)) * 2 - 1;
  const y = -((event.clientY / Math.max(1, window.innerHeight)) * 2 - 1);
  scene.setGaze(x, y);
}, { passive: true });

// ══════════════════════════════════════════════════════════ frame loop ══

scene.onFrame = (dt, elapsed) => {
  const out = audio.update(dt, { state: state.assistantState });
  scene.setBuddyLevel((out.rms || 0) + (out.beat || 0) * 0.4);
  audio.applyTargets({ onBloom: (v) => scene.setBloom(v) });

  const ndc = cursor.update(dt);
  if (cursor.visible) {
    state.cursor.x = ndc.x; state.cursor.y = ndc.y;
    bridge.update();
  } else {
    bridge.onParallax(0, 0);
  }

  if (!audio.live && !preferences.get('look.lowPower3D')) {
    scene.setBloom(0.60 + Math.sin(elapsed * 0.9) * 0.05);
  }
};

// ══════════════════════════════════════════════════════════════ boot ══

function boot() {
  applyAllPreferences();
  renderState();
  renderConnection();
  try {
    scene.start();
  } catch (err) {
    console.error('scene.start failed', err);
    toast(`3D failed to start — ${err?.message || err}`, 'error', 8000);
  }
  splash.play();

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
    renderBuddy(true);
    toast('SAKKATH online', 'ok');
    dailyBriefing.maybeRun();
    onboarding.maybeShow();
  }).catch((err) => {
    toast(`connection failed · ${err.message}`, 'error', 8000);
  });
}

window.addEventListener('beforeunload', () => {
  ws.close();
  scene.dispose();
});

// Initialize Vercel Web Analytics
inject();

boot();
