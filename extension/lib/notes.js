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

  /**
   * Chat text sent with Send Supervisor: the county's first word if it has 2 words
   * ("Fulton County" -> "Fulton sent"), else its first 2 words ("St Louis County" ->
   * "St Louis sent"); one word is used as is. Null when empty.
   */
  function countyChatText(county) {
    var words = String(county || '').trim().split(/\s+/).filter(Boolean);
    if (!words.length) { return null; }
    return words.slice(0, words.length === 2 ? 1 : 2).join(' ') + ' sent';
  }

  var api = {
    countyChatText: countyChatText,
    normalizePills: normalizePills,
    idPillText: idPillText,
    freeTextPills: freeTextPills
  };

  root.APA = root.APA || {};
  root.APA.notes = api;

  if (typeof module !== 'undefined' && module.exports) { module.exports = api; }
})(typeof globalThis !== 'undefined' ? globalThis : self);
