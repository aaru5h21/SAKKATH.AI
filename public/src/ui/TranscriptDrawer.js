/**
 * TranscriptDrawer.js — right-edge transcript drawer, closed by default.
 * Each line has its own copy button; a header button copies everything.
 */
import { t } from '../core/i18n.js';

const $ = (id) => document.getElementById(id);

export class TranscriptDrawer {
  constructor({ toast = () => {} } = {}) {
    this.toast = toast;
    this.entries = [];
    this._bind();
    this.applyLanguage();
  }

  _bind() {
    $('btnTranscript')?.addEventListener('click', () => this.toggle());
    $('btnTranscriptClose')?.addEventListener('click', () => this.toggle(false));
    $('btnTranscriptCopy')?.addEventListener('click', () => this.copyAll());
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') this.toggle(false);
    });
  }

  toggle(force) {
    const drawer = $('transcript');
    if (!drawer) return;
    const show = force ?? !drawer.classList.contains('show');
    drawer.classList.toggle('show', show);
    drawer.setAttribute('aria-hidden', String(!show));
    $('btnTranscript')?.setAttribute('aria-expanded', String(show));
    if (show) drawer.querySelector('#transcriptLines').scrollTop = drawer.querySelector('#transcriptLines').scrollHeight;
  }

  add(entry) {
    const lines = $('transcriptLines');
    if (!lines || !entry?.text) return;
    this.entries.push(entry);
    const row = document.createElement('p');
    row.className = `transcript-line ${entry.role === 'user' ? 'user' : 'assistant'}`;
    const label = document.createElement('b');
    label.textContent = entry.role === 'user' ? 'YOU' : 'AI';
    const text = document.createElement('span');
    text.className = 'transcript-text';
    text.textContent = ` ${entry.text}`;
    const copy = document.createElement('button');
    copy.type = 'button';
    copy.className = 'transcript-copy';
    copy.textContent = 'COPY';
    copy.setAttribute('aria-label', 'Copy line');
    copy.addEventListener('click', () => this._copy(`[${label.textContent}]${text.textContent}`));
    row.append(label, text, copy);
    lines.appendChild(row);
    while (lines.children.length > 80) lines.removeChild(lines.firstChild);
    if ($('transcript')?.classList.contains('show')) lines.scrollTop = lines.scrollHeight;
  }

  async copyAll() {
    const body = this.entries.map((entry) => (
      `[${entry.role === 'user' ? 'YOU' : 'AI'}] ${entry.text}`
    )).join('\n');
    await this._copy(body);
  }

  async _copy(text) {
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text);
      else {
        const area = document.createElement('textarea');
        area.value = text;
        document.body.appendChild(area);
        area.select();
        document.execCommand('copy');
        area.remove();
      }
      this.toast('Copied to clipboard.', 'ok');
    } catch (error) {
      this.toast(`Copy failed: ${error.message}`, 'error');
    }
  }

  applyLanguage() {
    if ($('transcriptHeading')) $('transcriptHeading').textContent = t('ui.transcript').toUpperCase();
    if ($('btnTranscript')) $('btnTranscript').setAttribute('title', t('ui.transcript'));
  }
}
