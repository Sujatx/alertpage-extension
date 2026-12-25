/*
 * Toolbar popup - the only settings UI. It saves as you type; there is no Save button.
 *
 * What it writes:
 *
 *   apa.settings          - idleAlarmEnabled, idleAlarmMinutes, darkMode only
 *   apa.dispatcherId      - the "Your ID" box, only once she has typed in it (never by
 *                           load or Restore defaults)
 *
 * The Working Screen and Data Feed switches, the keyword list and the extra note pills
 * were removed 2026-12-25 (the old Working Screen is retired). Every write here merges over
 * whatever is in storage, so what they last stored survives.
 *
 * It never touches apa.activeLead or apa.systemIndex. Those are written by the content
 * script and the service worker and are caches, not settings.
 */
(function () {
  'use strict';

  var K = globalThis.APA.keywords;
  var IDLE = globalThis.APA.idle;

  var SETTINGS_KEY = 'apa.settings';
  var ID_KEY = 'apa.dispatcherId';

  var SAVE_DEBOUNCE_MS = 300;
  var RESET_ARM_MS = 3000;

  var $ = function (id) { return document.getElementById(id); };
  var els = {
    idleAlarmEnabled: $('idleAlarmEnabled'),
    idlePreset: $('idlePreset'),
    idleCustom: $('idleCustom'),
    idleWrap: $('idleWrap'),
    dispatcherId: $('dispatcherId'),
    reset: $('reset'),
    status: $('status'),
    themeToggle: $('themeToggle')
  };

  // dispatcherId stays undefined until she edits it, so an untouched popup never writes ''.
  var state = { settings: null, dispatcherId: undefined };

  // ------------------------------------------------------------------ helpers

  function say(message, isError) {
    els.status.textContent = message;
    els.status.style.color = isError ? 'var(--danger)' : '';
    els.status.classList.add('show');
    if (say.timer) { clearTimeout(say.timer); }
    say.timer = setTimeout(function () { els.status.classList.remove('show'); }, 1500);
  }

  // ---------------------------------------------------------------- persisting

  function readIdleMinutes() {
    return IDLE.minutes(els.idlePreset.value === 'custom' ? els.idleCustom.value : els.idlePreset.value);
  }

  // Re-reads first so the fields this popup does not show survive a write from here.
  function write() {
    chrome.storage.local.get([SETTINGS_KEY], function (got) {
      var stored = got || {};
      var patch = {};

      patch[SETTINGS_KEY] = Object.assign({}, K.DEFAULT_SETTINGS, stored[SETTINGS_KEY] || {}, {
        idleAlarmEnabled: els.idleAlarmEnabled.checked,
        idleAlarmMinutes: readIdleMinutes(),
        darkMode: state.settings.darkMode === true
      });
      if (state.dispatcherId !== undefined) { patch[ID_KEY] = state.dispatcherId; }

      chrome.storage.local.set(patch, function () {
        if (chrome.runtime.lastError) { say('Could not save', true); } else { say('Saved'); }
      });
    });
  }

  // Coalesces a burst of keystrokes into one write.
  function schedule() {
    if (schedule.timer) { clearTimeout(schedule.timer); }
    schedule.timer = setTimeout(write, SAVE_DEBOUNCE_MS);
  }

  // ---------------------------------------------------------------- rendering

  // Shown for the action a click will take: light mode shows the moon (go dark).
  var MOON_SVG = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" '
    + 'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
    + '<path d="M20 14.5A8.5 8.5 0 1 1 9.5 4a7 7 0 0 0 10.5 10.5Z"/></svg>';
  var SUN_SVG = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" '
    + 'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
    + '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41'
    + 'M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/></svg>';

  // The popup is its own document, so the html[data-apa-theme] the content scripts
  // set never reaches it - same attribute, applied here too.
  function renderThemeToggle() {
    var dark = state.settings.darkMode === true;
    if (dark) {
      document.documentElement.setAttribute('data-apa-theme', 'dark');
    } else {
      document.documentElement.removeAttribute('data-apa-theme');
    }
    els.themeToggle.innerHTML = dark ? SUN_SVG : MOON_SVG;
    els.themeToggle.setAttribute('aria-pressed', String(dark));
    els.themeToggle.title = dark ? 'Switch to light mode' : 'Switch to dark mode';
    els.themeToggle.setAttribute('aria-label', els.themeToggle.title);
  }

  // The number box shows only for Custom; the whole control dims while the alarm is off.
  function renderIdleState() {
    var on = els.idleAlarmEnabled.checked;
    els.idleCustom.hidden = els.idlePreset.value !== 'custom';
    els.idleWrap.classList.toggle('off', !on);
    els.idlePreset.disabled = !on;
    els.idleCustom.disabled = !on;
  }

  function renderSettings() {
    els.idleAlarmEnabled.checked = state.settings.idleAlarmEnabled !== false;
    var idleMinutes = String(IDLE.minutes(state.settings.idleAlarmMinutes));
    els.idleCustom.value = idleMinutes;
    els.idlePreset.value = idleMinutes;                                   // no such option leaves it blank
    if (!els.idlePreset.value) { els.idlePreset.value = 'custom'; }
    renderIdleState();
    renderThemeToggle();
  }

  // ------------------------------------------------------------------- wiring

  function load() {
    chrome.storage.local.get([SETTINGS_KEY, ID_KEY], function (got) {
      var stored = got || {};
      if (typeof stored[ID_KEY] === 'string') { els.dispatcherId.value = stored[ID_KEY]; }
      state.settings = Object.assign({}, K.DEFAULT_SETTINGS, stored[SETTINGS_KEY] || {});
      renderSettings();
    });
  }

  ['idleAlarmEnabled', 'idlePreset'].forEach(function (id) {
    els[id].addEventListener('change', schedule);
  });
  els.idleAlarmEnabled.addEventListener('change', renderIdleState);
  els.idlePreset.addEventListener('change', renderIdleState);
  els.idleCustom.addEventListener('input', schedule);
  // Show what is really stored: 45 becomes 29, an empty box the default.
  els.idleCustom.addEventListener('change', function () { els.idleCustom.value = readIdleMinutes(); });
  els.dispatcherId.addEventListener('input', function () {
    state.dispatcherId = els.dispatcherId.value.trim().toLowerCase();
    schedule();
  });

  els.themeToggle.addEventListener('click', function () {
    state.settings.darkMode = state.settings.darkMode !== true;
    renderThemeToggle();
    schedule();
  });

  // Two clicks: it resets every setting but Your ID, so the first one only arms it.
  els.reset.addEventListener('click', function () {
    if (!els.reset.classList.contains('armed')) {
      els.reset.classList.add('armed');
      els.reset.textContent = 'Click again to restore';
      els.reset.timer = setTimeout(function () {
        els.reset.classList.remove('armed');
        els.reset.textContent = 'Restore defaults';
      }, RESET_ARM_MS);
      return;
    }
    clearTimeout(els.reset.timer);
    els.reset.classList.remove('armed');
    els.reset.textContent = 'Restore defaults';
    state.settings = Object.assign({}, K.DEFAULT_SETTINGS);
    renderSettings();
    write();
  });

  load();
})();
