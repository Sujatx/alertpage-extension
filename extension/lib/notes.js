/*
 * Pure helpers for the Internal Notes quick-fill pills. No DOM, no chrome.* -
 * shared by the toolbar popup and tests/run-tests.js.
 */
(function (root) {
  'use strict';

  /**
   * Fill in anything a stored/user-edited pill list is missing so the content script
   * can trust the shape. Unknown ids are kept - the list is meant to be extensible.
   */
  function normalizePills(pills, defaults) {
    var fallback = Array.isArray(defaults) ? defaults : [];
    if (!Array.isArray(pills) || !pills.length) { return fallback.slice(); }

    var byId = Object.create(null);
    for (var i = 0; i < fallback.length; i++) { byId[fallback[i].id] = fallback[i]; }

    var out = [];
    for (var j = 0; j < pills.length; j++) {
      var p = pills[j];
      if (!p || !p.id) { continue; }
      var d = byId[p.id] || {};
      out.push({
        id: String(p.id),
        text: p.text || d.text || ''
      });
    }
    return out.length ? out : fallback.slice();
  }

  /** The ID pill's text: apa.dispatcherId uppercased ('ap318' -> 'AP318'), or null when empty. */
  function idPillText(dispatcherId) {
    var id = typeof dispatcherId === 'string' ? dispatcherId.trim().toUpperCase() : '';
    return id || null;
  }

  /**
   * Stored pills minus the old ID pill (id 'userID', or text equal to the dispatcher ID):
   * the ID now lives only in apa.dispatcherId, so it must not be shown twice.
   */
  function freeTextPills(pills, dispatcherId) {
    var me = idPillText(dispatcherId);
    return (pills || []).filter(function (p) {
      return p.id !== 'userID' && !(me && String(p.text).trim().toUpperCase() === me);
    });
  }

  var api = {
    normalizePills: normalizePills,
    idPillText: idPillText,
    freeTextPills: freeTextPills
  };

  root.APA = root.APA || {};
  root.APA.notes = api;

  if (typeof module !== 'undefined' && module.exports) { module.exports = api; }
})(typeof globalThis !== 'undefined' ? globalThis : self);
