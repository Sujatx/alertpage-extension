/*
 * Argus shadow scoring (ADR-0021, step 5): the decision logic, pure (no DOM, no chrome.*, no clock, no I/O).
 * The service worker (collector/store.js) loads the model, keeps `state` in chrome.storage.local and queues
 * the event this returns. Nothing here is ever shown to the dispatcher.
 *
 * state = { since, seen: { leadId: firstOpenedAt }, recent: [compact entries of argus-context.js] }
 *   since  when this record started (ms); a score made less than 24 h after it has an incomplete context
 *   seen   leads already scored, so a lead is scored once, at its first lead_viewed
 */
(function (root) {
  'use strict';

  var CTX = root.APA ? root.APA.argusContext : null;
  var SCORE = root.APA ? root.APA.argusScore : null;
  if (typeof require === 'function' && typeof module !== 'undefined') {
    CTX = CTX || require('./argus-context.js');
    SCORE = SCORE || require('./argus-score.js');
  }

  var SEEN_KEEP_MS = 60 * 24 * 3600 * 1000;   // shortcut: a lead re-opened after 60 days is scored again; the deterministic event id makes the server drop it as a duplicate

  function emptyState(now) { return { since: now, seen: {}, recent: [] }; }

  function prune(state, now) {
    var seen = {};
    Object.keys(state.seen).forEach(function (id) { if (now - state.seen[id] <= SEEN_KEEP_MS) { seen[id] = state.seen[id]; } });
    return { since: state.since, seen: seen, recent: state.recent };
  }

  /**
   * One lead_viewed record -> { state, payload } for the argus_scored event, or null when nothing should be logged
   * (not a lead view, no lead id, or the lead was already scored).
   * model = { scorer, id, sha256, loadMs } or { error: 'code', id?, sha256? } when the file could not be loaded.
   * perf() returns milliseconds; injected so tests are exact.
   */
  function scoreRecord(state, rec, model, perf) {
    if (!rec || rec.event_type !== 'lead_viewed' || rec.lead_id == null || !Number.isSafeInteger(rec.lead_id)) { return null; }
    var id = rec.lead_id;
    if (state.seen[id] !== undefined) { return null; }
    var at = rec.occurred_at;
    var p = rec.payload || {};
    var next = { since: state.since, seen: Object.assign({}, state.seen), recent: state.recent };
    next.seen[id] = at;

    var payload = {
      model_id: String((model && model.id) || 'unknown').slice(0, 64),
      model_sha256: (model && model.sha256) || '0'.repeat(64),
      status: 'error', score: null, context: null, context_window_start: state.since, scoring_ms: null, error: 'unknown'
    };
    try {
      if (!model || model.error) { payload.error = (model && model.error) || 'model_load'; return { state: next, payload: payload }; }
      var snap = p.snapshot;
      if (!snap || typeof snap !== 'object') { payload.error = 'no_snapshot'; return { state: next, payload: payload }; }
      var t0 = perf();
      var lead = CTX.parseLead(snap, p.header_text);
      var features = CTX.features(lead, id, at, state.recent);
      next.recent = CTX.remember(state.recent, lead, id, at);   // even if scoring fails below: other leads' context counts this opening
      var result = SCORE.score(model.scorer, typeof snap.blob_text === 'string' ? snap.blob_text : '', features);
      var ms = perf() - t0;
      payload.status = 'ok';
      payload.score = result.score;
      payload.context = features;
      payload.scoring_ms = Math.round(ms * 1000) / 1000;
      payload.load_ms = model.loadMs == null ? null : Math.round(model.loadMs * 1000) / 1000;
      delete payload.error;
    } catch (e) {
      payload.error = 'score_failed';
    }
    return { state: next, payload: payload };
  }

  var api = { emptyState: emptyState, prune: prune, scoreRecord: scoreRecord, SEEN_KEEP_MS: SEEN_KEEP_MS };

  root.APA = root.APA || {};
  root.APA.argusShadow = api;
  if (typeof module !== 'undefined' && module.exports) { module.exports = api; }
})(typeof globalThis !== 'undefined' ? globalThis : self);
