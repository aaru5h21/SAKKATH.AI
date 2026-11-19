/**
 * QuickActions.js — ask-bar suggestion chips and the answer/action zone.
 *
 * Send, Edit and Skip appear on drafted replies so nothing is emailed or
 * booked without a deliberate choice.
 */
import { t } from '../core/i18n.js';

const $ = (id) => document.getElementById(id);

export class QuickActions {
  constructor({ onPrompt = () => {}, onSend = () => {}, toast = () => {} } = {}) {
    this.onPrompt = onPrompt;
    this.onSend = onSend;
    this.toast = toast;
    this.draft = null;
    this._bind();
    this.applyLanguage();
  }

  _bind() {
    document.querySelectorAll('#quickChips [data-prompt]').forEach((button) => {
      button.addEventListener('click', () => {
        const prompt = this._promptFor(button.dataset.prompt);
        this.onPrompt(prompt);
      });
    });

    $('btnDraftSend')?.addEventListener('click', () => {
      const text = this._currentText();
      this.onSend(text);
      this.hide();
      this.toast(t('draft.sent'), 'ok');
    });

    $('btnDraftEdit')?.addEventListener('click', () => {
      const editor = $('draftEdit');
      if (!editor) return;
      editor.value = this._currentText();
      editor.hidden = false;
      $('draftText').hidden = true;
      $('btnDraftSave').hidden = false;
      $('btnDraftCancel').hidden = false;
      $('btnDraftEdit').hidden = true;
      editor.focus();
    });

    $('btnDraftSave')?.addEventListener('click', () => {
      const editor = $('draftEdit');
      if (editor?.value.trim()) this.draft.text = editor.value.trim();
      this._showText();
      this.toast(t('draft.saved'), 'ok');
    });

    $('btnDraftCancel')?.addEventListener('click', () => this._showText());

    $('btnDraftSkip')?.addEventListener('click', () => {
      this.hide();
      this.toast(t('draft.skipped'), 'info');
    });
  }

  _promptFor(kind) {
    const prompts = {
      brief: t('briefing.run'),
      triage: 'Triage my inbox and show what needs a reply.',
      draft: 'Draft a short reply to my latest unread email.',
      plan: 'Plan my day and show the top three priorities.',
    };
    return prompts[kind] || prompts.brief;
  }

  _currentText() {
    const editor = $('draftEdit');
    return editor && !editor.hidden ? editor.value.trim() : (this.draft?.text || '');
  }

  _showText() {
    const text = $('draftText');
    const editor = $('draftEdit');
    if (text) { text.textContent = this.draft?.text || ''; text.hidden = false; }
    if (editor) editor.hidden = true;
    if ($('btnDraftSave')) $('btnDraftSave').hidden = true;
    if ($('btnDraftCancel')) $('btnDraftCancel').hidden = true;
    if ($('btnDraftEdit')) $('btnDraftEdit').hidden = false;
  }

  showDraft(text, kind = 'draft') {
    if (!text) return;
    const zone = $('answerZone');
    if (!zone) return;
    this.draft = { text, kind };
    if ($('draftKind')) $('draftKind').textContent = kind.toUpperCase();
    this._showText();
    zone.classList.add('show');
  }

  hide() {
    const zone = $('answerZone');
    zone?.classList.remove('show');
    this.draft = null;
    this._showText();
  }

  get visible() {
    return Boolean($('answerZone')?.classList.contains('show'));
  }

  applyLanguage() {
    for (const button of document.querySelectorAll('#quickChips [data-prompt]')) {
      button.textContent = t(`quick.${button.dataset.prompt}`);
    }
    if ($('draftTitle')) $('draftTitle').textContent = t('draft.title');
    if ($('btnDraftSend')) $('btnDraftSend').textContent = t('draft.send');
    if ($('btnDraftEdit')) $('btnDraftEdit').textContent = t('draft.edit');
    if ($('btnDraftSkip')) $('btnDraftSkip').textContent = t('draft.skip');
    if ($('btnDraftSave')) $('btnDraftSave').textContent = t('draft.save');
    if ($('btnDraftCancel')) $('btnDraftCancel').textContent = t('draft.cancel');
  }
}
