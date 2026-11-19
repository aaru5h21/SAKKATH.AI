/**
 * Splash.js — galaxy splash on load and a short "done" sparkle burst.
 */
const $ = (id) => document.getElementById(id);

export class Splash {
  constructor({ reduced = false } = {}) {
    this.reduced = reduced;
  }

  play() {
    const root = $('splash');
    if (!root) return Promise.resolve();
    if (this.reduced) {
      root.classList.add('done');
      setTimeout(() => root.remove(), 100);
      return Promise.resolve();
    }
    const count = 26;
    for (let i = 0; i < count; i += 1) {
      const dot = document.createElement('i');
      const angle = (i / count) * Math.PI * 2;
      const radius = 120 + (i % 5) * 26;
      dot.style.setProperty('--dx', `${Math.cos(angle) * radius}px`);
      dot.style.setProperty('--dy', `${Math.sin(angle) * radius * 0.6}px`);
      dot.style.setProperty('--delay', `${(i % 7) * 0.035}s`);
      root.appendChild(dot);
    }
    root.classList.add('active');
    return new Promise((resolve) => {
      setTimeout(() => {
        root.classList.add('done');
        setTimeout(() => { root.remove(); resolve(); }, 420);
      }, 900);
    });
  }

  sparkle(x, y) {
    if (this.reduced) return;
    const host = $('sparkles');
    if (!host) return;
    const at = document.createElement('span');
    at.className = 'sparkle-burst';
    at.style.left = `${x ?? window.innerWidth / 2}px`;
    at.style.top = `${y ?? window.innerHeight / 2}px`;
    for (let i = 0; i < 12; i += 1) {
      const dot = document.createElement('i');
      const angle = (i / 12) * Math.PI * 2;
      dot.style.setProperty('--sx', `${Math.cos(angle) * (26 + (i % 3) * 9)}px`);
      dot.style.setProperty('--sy', `${Math.sin(angle) * (26 + (i % 3) * 9)}px`);
      at.appendChild(dot);
    }
    host.appendChild(at);
    setTimeout(() => at.remove(), 1100);
  }
}
