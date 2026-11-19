/**
 * DailyBriefing.js — plays the briefing once per local day, outside quiet hours.
 */
export class DailyBriefing {
  constructor({ prefs, onBrief = () => {}, toast = () => {}, label = 'Daily briefing' } = {}) {
    this.prefs = prefs;
    this.onBrief = onBrief;
    this.toast = toast;
    this.label = label;
  }

  _minutes(value, fallback) {
    const match = String(value || '').match(/^(\d{1,2}):(\d{2})$/);
    if (!match) return fallback;
    return Number(match[1]) * 60 + Number(match[2]);
  }

  _quiet(now) {
    const range = String(this.prefs.get('briefing.quietHours', '') || '');
    const [from, to] = range.split('-').map((v) => v.trim());
    const start = this._minutes(from, null);
    const end = this._minutes(to, null);
    if (start == null || end == null) return false;
    const minute = now.getHours() * 60 + now.getMinutes();
    return start > end ? minute >= start || minute < end : minute >= start && minute < end;
  }

  maybeRun() {
    if (!this.prefs.get('briefing.autoplay', true) || !this.prefs.get('briefing.enabled', true)) return false;
    const now = new Date();
    const today = [now.getFullYear(), now.getMonth() + 1, now.getDate()].join('-');
    if (this.prefs.get('briefing.lastPlayed') === today) return false;
    if (this._quiet(now)) return false;
    const due = this._minutes(this.prefs.get('briefing.time', '08:30'), 510);
    if (now.getHours() * 60 + now.getMinutes() < due) return false;
    this.prefs.set('briefing.lastPlayed', today);
    this.onBrief();
    return true;
  }

  runNow() {
    this.onBrief();
  }
}
