/**
 * AppState — single source of truth for the HUD and the 3D scene.
 * Pure data + change notification; no rendering, no network.
 */
import { EventBus } from './bus.js';
import { readCharacter, storeCharacter } from './buddies.js';

export class AppState {
  constructor() {
    this.bus = new EventBus();
    this.assistantState = 'IDLE';
    this.character = readCharacter();
    this.connected = false;
    this.authed = false;
    this.voiceAvailable = null;
    this.cameraAvailable = null;
    this.transcript = [];        // {role, text, ts}
    this.toolStatus = new Map(); // callId -> {tool, status, risk, ts}
    this.tools = [];             // registered tools
    this.reminders = [];         // pending reminders from the backend
    this.systemInfo = null;
    this.pendingConfirm = null;  // {call_id, tool, args, risk, description}
    this.gesture = '—';
    this.cursor = { x: 0, y: 0, visible: false, pinching: false };
    this.lastError = null;
    this.latencyMs = null;
    this.eventCount = 0;
  }

  setAssistantState(state) {
    if (state === this.assistantState) return;
    this.assistantState = state;
    this.bus.emit('state.assistant', state);
  }

  setCharacter(id) {
    if (id === this.character) return;
    this.character = id;
    storeCharacter(id);
    this.bus.emit('state.character', id);
  }

  pushTranscript(entry) {
    this.transcript.push({ ts: Date.now(), ...entry });
    if (this.transcript.length > 200) this.transcript.shift();
    this.bus.emit('transcript', entry);
  }

  setToolStatus(callId, patch) {
    const prev = this.toolStatus.get(callId) || {};
    const next = { ...prev, ...patch, ts: Date.now() };
    this.toolStatus.set(callId, next);
    this.bus.emit('state.tool.status', { callId, ...next });
    if (this.toolStatus.size > 60) {
      const oldest = this.toolStatus.keys().next().value;
      this.toolStatus.delete(oldest);
    }
  }

  setReminders(list) {
    this.reminders = Array.isArray(list) ? list.slice() : [];
    this.bus.emit('state.reminders', this.reminders);
  }

  upsertReminder(reminder) {
    if (!reminder?.id) return;
    const index = this.reminders.findIndex((item) => item.id === reminder.id);
    if (index >= 0) this.reminders[index] = { ...this.reminders[index], ...reminder };
    else this.reminders.push(reminder);
    this.reminders.sort((a, b) => (a.due_ts || 0) - (b.due_ts || 0));
    this.bus.emit('state.reminders', this.reminders);
  }

  removeReminder(id) {
    const next = this.reminders.filter((item) => item.id !== id);
    if (next.length === this.reminders.length) return;
    this.reminders = next;
    this.bus.emit('state.reminders', this.reminders);
  }

  setPendingConfirm(payload) {
    this.pendingConfirm = payload;
    this.bus.emit('state.tool.pending', payload);
  }

  clearPendingConfirm() {
    this.pendingConfirm = null;
    this.bus.emit('state.tool.pending', null);
  }

  logEvent(topic, data) {
    this.eventCount += 1;
    this.bus.emit('log.event', { topic, data, ts: Date.now() });
  }
}
