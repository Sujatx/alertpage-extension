/*
 * Pure rules for the Send Supervisor counter on Add Alert. No DOM, no chrome.* -
 * shared by content/add-alert.js and tests/run-tests.js.
 * State: { sent, lastAt }. Starts again after RESET_MS with nothing sent (not at a clock time).
 */
(function (root) {
  'use strict';

  var RESET_MS = 3 * 60 * 60 * 1000;

  /** The count to show at `now`: 0 if the state is missing, malformed or older than RESET_MS. */
  function visible(state, now) {
    if (!state || !(state.sent > 0) || !(now - state.lastAt <= RESET_MS)) { return 0; }
    return state.sent;
  }

  function addSent(state, now) { return { sent: visible(state, now) + 1, lastAt: now }; }

  var api = { RESET_MS: RESET_MS, visible: visible, addSent: addSent };

  root.APA = root.APA || {};
  root.APA.counters = api;

  if (typeof module !== 'undefined' && module.exports) { module.exports = api; }
})(typeof globalThis !== 'undefined' ? globalThis : self);
