/**
 * Polish.js — small touches: time-of-day greetings and idle buddy jokes.
 */
import { t } from '../core/i18n.js';

const JOKES = {
  sakkath: 'Straight answers. Zero drama.',
  anabe: 'Small buddy, big inbox.',
  ashta: 'Eight arms, zero unread emails.',
  haavu: 'Timing is everything. Usually.',
  kallu: 'No.',
};

export function greeting(hour = new Date().getHours()) {
  if (hour < 12) return t('greet.morning');
  if (hour < 17) return t('greet.afternoon');
  if (hour < 22) return t('greet.evening');
  return t('greet.night');
}

export function idleJoke(characterId) {
  return JOKES[characterId] || JOKES.sakkath;
}

export class IdleJokes {
  constructor({ getCharacter, show = () => {}, delay = 22000 } = {}) {
    this.getCharacter = getCharacter;
    this.show = show;
    this.delay = delay;
    this._reset();
    const activity = () => this._reset();
    for (const event of ['pointerdown', 'keydown', 'pointermove']) {
      window.addEventListener(event, activity, { passive: true });
    }
  }

  _reset() {
    clearTimeout(this._timer);
    this._timer = setTimeout(() => {
      this.show(idleJoke(this.getCharacter()));
      this._reset();
    }, this.delay);
  }
}
