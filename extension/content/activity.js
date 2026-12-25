/*
 * Tells the service worker that the dispatcher used the mouse or keyboard on this page.
 * Only the fact is sent: never which key, where, or on what.
 */
(function () {
  'use strict';

  var IDLE = window.APA.idle;
  var pos = null;
  var reportedAt = 0;

  function onInput(ev) {
    var real = IDLE.isRealInput(ev, pos);
    if (ev.type === 'mousemove') { pos = { x: ev.screenX, y: ev.screenY }; }
    var now = Date.now();
    if (!real || now - reportedAt < IDLE.REPORT_MS) { return; }
    reportedAt = now;
    try {
      chrome.runtime.sendMessage({ type: 'apa.input' }, function () { void chrome.runtime.lastError; });
    } catch (e) { /* the extension was reloaded; this page needs a reload to report again */ }
  }

  // window + capture: runs first, so page code that stops an event cannot hide it.
  ['mousemove', 'mousedown', 'wheel', 'keydown'].forEach(function (type) {
    window.addEventListener(type, onInput, { capture: true, passive: true });
  });
})();
