/**
 * KeyboardShortcuts.js — Space to talk, Esc to stop, / to focus the ask bar.
 * Bindings come from local preferences and can be changed in Settings.
 */
const $ = (id) => document.getElementById(id);

function matches(event, binding) {
  const value = String(binding || '').trim().toLowerCase();
  if (!value) return false;
  const key = (event.key || '').toLowerCase();
  if (value === 'space' || value === 'spacebar') return event.code === 'Space' || key === ' ';
  if (value === 'esc' || value === 'escape') return key === 'escape';
  if (value === 'slash' || value === '/') return key === '/';
  return key === value || event.code.toLowerCase() === value;
}

function isTyping(target) {
  if (!target) return false;
  const tag = String(target.tagName || '').toLowerCase();
  return tag === 'input' || tag === 'textarea' || tag === 'select' || target.isContentEditable;
}

export class KeyboardShortcuts {
  constructor({ prefs, onTalkDown = () => {}, onTalkUp = () => {}, onStop = () => {}, onFocus = () => {} } = {}) {
    this.prefs = prefs;
    this.onTalkDown = onTalkDown;
    this.onTalkUp = onTalkUp;
    this.onStop = onStop;
    this.onFocus = onFocus;
    this.talking = false;
    this._down = (event) => this._handleDown(event);
    this._up = (event) => this._handleUp(event);
    window.addEventListener('keydown', this._down);
    window.addEventListener('keyup', this._up);
    window.addEventListener('blur', () => this._release());
  }

  _handleDown(event) {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (matches(event, this.prefs.get('shortcuts.stop'))) {
      this.onStop();
      return;
    }
    if (isTyping(event.target)) return;
    if (matches(event, this.prefs.get('shortcuts.focus'))) {
      event.preventDefault();
      this.onFocus();
      return;
    }
    if (matches(event, this.prefs.get('shortcuts.talk')) && !this.talking) {
      event.preventDefault();
      this.talking = true;
      this.onTalkDown();
    }
  }

  _handleUp(event) {
    if (matches(event, this.prefs.get('shortcuts.talk')) && this.talking) {
      this.talking = false;
      this.onTalkUp();
    }
  }

  _release() {
    if (!this.talking) return;
    this.talking = false;
    this.onTalkUp();
  }

  destroy() {
    window.removeEventListener('keydown', this._down);
    window.removeEventListener('keyup', this._up);
  }
}
