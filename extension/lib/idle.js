/*
 * Pure rules for the inactivity alarm and the session refresh. No DOM, no chrome.* -
 * shared by content/activity.js, idle/watch.js, the popup and tests/run-tests.js.
 *
 * State: { idleSince, refreshedAt } (ms, or null). idleSince is the last real input, or the
 * moment an AlertPage tab was first seen open; null means no tab is open.
 */
(function (root) {
  'use strict';

  var MIN = 60 * 1000;
  var DEFAULT_MINUTES = 10;
  var MAX_MINUTES = 29;            // AlertPage flags at 30
  var REFRESH_MS = 3 * MIN;        // 3 + the default 10 stays under the ~15 min Add Alert session
  var REPORT_MS = 5000;            // a page reports input at most this often

  /** A usable whole number of minutes, 1 to 29; the default for anything unreadable. */
  function minutes(value) {
    var n = parseInt(value, 10);
    if (!isFinite(n)) { return DEFAULT_MINUTES; }
    return Math.min(Math.max(n, 1), MAX_MINUTES);
  }

  /**
   * Did a person cause this event? Scripts' own clicks are not trusted. Chrome also sends
   * trusted mousemoves under a still cursor when the page reloads or its layout shifts, so a
   * mousemove counts only when the pointer left `pos`, its last known place on this page.
   */
  function isRealInput(ev, pos) {
    if (!ev.isTrusted) { return false; }
    if (ev.type !== 'mousemove') { return true; }
    return !!pos && (ev.screenX !== pos.x || ev.screenY !== pos.y);
  }

  /** After real input: idle time restarts; `refresh` says whether to renew the session now. */
  function afterInput(state, wasRinging, now) {
    var last = (state && state.refreshedAt) || null;
    var refresh = wasRinging || last === null || now - last >= REFRESH_MS;
    return { state: { idleSince: now, refreshedAt: last }, refresh: refresh };
  }

  /** Periodic check. o: { now, tabOpen, enabled, minutes }. */
  function check(state, o) {
    var last = (state && state.refreshedAt) || null;
    if (!o.tabOpen) { return { state: { idleSince: null, refreshedAt: last }, ring: false }; }
    var since = (state && state.idleSince) || o.now;
    return {
      state: { idleSince: since, refreshedAt: last },
      ring: o.enabled && o.now - since >= minutes(o.minutes) * MIN
    };
  }

  var api = {
    DEFAULT_MINUTES: DEFAULT_MINUTES,
    MAX_MINUTES: MAX_MINUTES,
    REFRESH_MS: REFRESH_MS,
    REPORT_MS: REPORT_MS,
    minutes: minutes,
    isRealInput: isRealInput,
    afterInput: afterInput,
    check: check
  };

  root.APA = root.APA || {};
  root.APA.idle = api;

  if (typeof module !== 'undefined' && module.exports) { module.exports = api; }
})(typeof globalThis !== 'undefined' ? globalThis : self);
