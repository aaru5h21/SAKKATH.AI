/**
 * Menus.js — account popover and the folded "more" menu.
 *
 * The UI plan asks for mic/camera as icons, Stop in the state readout and
 * Area/Reminders folded into a menu, so those controls live here.
 */
const $ = (id) => document.getElementById(id);

export class Menus {
  constructor({ prefs, toast, onTeamChange = () => {}, onBriefing = () => {}, onIntro = () => {} } = {}) {
    this.prefs = prefs;
    this.toast = toast;
    this.onTeamChange = onTeamChange;
    this.onBriefing = onBriefing;
    this.onIntro = onIntro;
    this._bind();
  }

  _bind() {
    this._popover('btnAccount', 'accountMenu');
    this._popover('btnMore', 'moreMenu');

    $('btnAccountSettings')?.addEventListener('click', () => {
      this.closeAll();
      $('btnSettings')?.click();
    });

    $('btnSignOutMini')?.addEventListener('click', () => {
      this.toast('Local mode - no account to sign out of.', 'info');
      this.closeAll();
    });

    $('teamName')?.addEventListener('change', (event) => {
      this.prefs.set('team.name', event.target.value.trim() || 'Personal');
      this.onTeamChange(this.prefs.get('team.name'));
    });
    $('teamWorkspace')?.addEventListener('change', (event) => {
      this.prefs.set('team.workspace', event.target.value.trim());
      this.onTeamChange(this.prefs.get('team.name'));
    });

    document.querySelectorAll('[data-go]').forEach((button) => {
      button.addEventListener('click', () => {
        const action = button.dataset.go;
        this.closeAll();
        if (action === 'settings') $('btnSettings')?.click();
        else if (action === 'area') $('btnArea')?.click();
        else if (action === 'reminders') $('btnReminders')?.click();
        else if (action === 'briefing') this.onBriefing();
        else if (action === 'intro') this.onIntro();
        else if (action === 'feedback') {
          window.open('https://github.com/aaru5h21/SAKKATH.AI/issues', '_blank', 'noopener');
        } else if (action === 'signout') {
          this.toast('Local mode - no account to sign out of.', 'info');
        }
      });
    });

    document.addEventListener('click', (event) => {
      if (!event.target.closest('.popover-wrap')) this.closeAll();
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') this.closeAll();
    });
  }

  _popover(buttonId, menuId) {
    const button = $(buttonId);
    const menu = $(menuId);
    if (!button || !menu) return;
    button.addEventListener('click', (event) => {
      event.stopPropagation();
      const willOpen = menu.hidden;
      this.closeAll();
      menu.hidden = !willOpen;
      button.setAttribute('aria-expanded', String(willOpen));
      if (willOpen && menuId === 'accountMenu') this._syncTeam();
    });
  }

  _syncTeam() {
    const name = $('teamName');
    const workspace = $('teamWorkspace');
    if (name) name.value = this.prefs.get('team.name', 'Personal');
    if (workspace) workspace.value = this.prefs.get('team.workspace', '');
  }

  closeAll() {
    for (const id of ['accountMenu', 'moreMenu']) {
      const menu = $(id);
      if (menu) menu.hidden = true;
    }
    for (const id of ['btnAccount', 'btnMore']) {
      $(id)?.setAttribute('aria-expanded', 'false');
    }
  }

  setReminderCount(count) {
    const badge = $('reminderBadge');
    if (!badge) return;
    badge.textContent = count > 0 ? String(count) : '';
    badge.hidden = !count;
  }

  bindBriefing(handler) {
    this.onBriefing = handler;
    $('btnBriefing')?.addEventListener('click', () => {
      this.closeAll();
      this.onBriefing();
    });
  }
}
