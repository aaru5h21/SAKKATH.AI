/**
 * usage.js — device-local usage history, grouped by calendar day.
 */
const STORAGE_KEY = 'sakkath.usage.v1';

const dayKey = (date = new Date()) => [
  date.getFullYear(),
  String(date.getMonth() + 1).padStart(2, '0'),
  String(date.getDate()).padStart(2, '0'),
].join('-');

export class UsageHistory {
  constructor(storage = globalThis.localStorage) {
    this.storage = storage;
    this.days = {};
    try {
      const raw = storage?.getItem(STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === 'object') this.days = parsed;
      }
    } catch (_err) {
      this.days = {};
    }
  }

  record(kind = 'chat', amount = 1) {
    const key = dayKey();
    const row = this.days[key] || {};
    row[kind] = (row[kind] || 0) + amount;
    this.days[key] = row;
    const keys = Object.keys(this.days).sort();
    while (keys.length > 90) delete this.days[keys.shift()];
    this._save();
    return row;
  }

  today() {
    return { ...(this.days[dayKey()] || {}) };
  }

  byDay(limit = 14) {
    return Object.entries(this.days)
      .sort(([a], [b]) => b.localeCompare(a))
      .slice(0, limit)
      .map(([date, counts]) => ({ date, ...counts }));
  }

  total(kind) {
    return Object.values(this.days).reduce((sum, row) => sum + (kind ? (row[kind] || 0) : Object.values(row).reduce((a, b) => a + b, 0)), 0);
  }

  clear() {
    this.days = {};
    this._save();
  }

  _save() {
    try {
      this.storage?.setItem(STORAGE_KEY, JSON.stringify(this.days));
    } catch (_err) {
      /* ignore storage failures */
    }
  }
}

export const usage = new UsageHistory();
