/*
 * Argus context features (ADR-0021, step 3): the 8 v1 features of the `own` visibility, computed in the
 * browser. Pure: no DOM, no chrome.*. It copies ml/leadml/features.py (parse_lead, build_features) rule for
 * rule, so a score made here equals one made offline; tests/fixtures/argus-context-golden.json proves it.
 *
 * `recent` is this dispatcher's own record of leads opened, compact entries
 *   { leadId, at, source, county, category }
 * Only the first opening of each lead counts, only the last 24 h matter (older looks like "nothing recent").
 * The caller keeps a permanent set of lead ids it has scored and never scores or remembers one twice;
 * `remember` only guards the last 7 days itself.
 */
(function (root) {
  'use strict';

  var MIN = 60 * 1000;
  var HOUR = 60 * MIN;
  var WINDOW_MS = HOUR;          // CONTEXT_WINDOW_MS
  var CAP_MS = 24 * HOUR;        // RECENCY_CAP_MS
  var KEEP_MS = 7 * 24 * HOUR;   // how long a lead is remembered as already opened; features ignore entries past 24 h (they read as "none")
  var HEADER_UTC_OFFSET_MS = -5 * HOUR;   // shortcut copied from Python: header is US Eastern (EST); fix both together before 2027-03-14
  var MONTHS = { Jan: 0, Feb: 1, Mar: 2, Apr: 3, May: 4, Jun: 5, Jul: 6, Aug: 7, Sep: 8, Oct: 9, Nov: 10, Dec: 11 };

  // Python's str.split()/strip()/\s whitespace, which differs from JavaScript's \s at the edges.
  var WS = '\t\n\u000b\f\r\u001c-\u001f \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000';
  var WS_RUN = new RegExp('[' + WS + ']+', 'g');
  var WS_ENDS = new RegExp('^[' + WS + ']+|[' + WS + ']+$', 'g');
  var RADIO = /^\(([\s\S]*)\) Alert Category - ([\s\S]*?) Alert Keywords - ([\s\S]*?) Transcript - ([\s\S]*)$/;
  var URL_HOST = new RegExp('https?://([^/' + WS + ']+)');
  var HEADER_TIME = /(\d{4})-([A-Z][a-z]{2})-(\d{2}) (\d{2}):(\d{2})\n?$/;

  function strip(s) { return String(s || '').replace(WS_ENDS, ''); }

  /** parse_lead: { kind, source, category, county, radioAt } from a snapshot body and the header text. */
  function parseLead(body, header) {
    body = body || {};
    var text = strip(String(body.blob_text || '').replace(WS_RUN, ' '));
    var county = strip(body.county).toLowerCase() + '|' + strip(body.state).toLowerCase();
    var h = HEADER_TIME.exec(header || '');
    var radioAt = null;
    if (h && Object.prototype.hasOwnProperty.call(MONTHS, h[2])) {
      radioAt = Date.UTC(+h[1], MONTHS[h[2]], +h[3], +h[4], +h[5]) - HEADER_UTC_OFFSET_MS;
    }
    var r = RADIO.exec(text);
    if (r) { return { kind: 'radio', source: r[1].toLowerCase(), category: r[2], county: county, radioAt: radioAt }; }
    var host = URL_HOST.exec(text);
    return { kind: 'cad', source: 'cad:' + (host ? host[1].toLowerCase() : 'unknown'), category: 'CAD', county: county, radioAt: radioAt };
  }

  /** The 8 context features for a lead opened at `at`, from this dispatcher's earlier openings of other leads. */
  function features(lead, leadId, at, recent) {
    var out = {
      is_water_damage: lead.category.indexOf('Smoke Water Damage') !== -1 ? 1 : 0,
      is_general_fire_only: lead.category === 'General Fire' ? 1 : 0,
      is_cad_feed: lead.kind === 'cad' ? 1 : 0,
      radio_age_min: lead.radioAt === null ? 0 : Math.max(0, (at - lead.radioAt) / MIN)
    };
    [['source', function (e) { return e.source === lead.source; }],
     ['county_cat', function (e) { return e.county === lead.county && e.category === lead.category; }]
    ].forEach(function (pair) {
      var last = null;
      var n = 0;
      (recent || []).forEach(function (e) {
        if (e.leadId === leadId || !(e.at < at) || !pair[1](e)) { return; }
        if (e.at > at - WINDOW_MS) { n++; }
        if (last === null || e.at > last) { last = e.at; }
      });
      out[pair[0] + '_leads_60m'] = n;
      out[pair[0] + '_min_since_last'] = (last === null ? CAP_MS : Math.min(at - last, CAP_MS)) / MIN;
    });
    return out;
  }

  /** The compact entry to remember after scoring. */
  function entry(lead, leadId, at) {
    return { leadId: leadId, at: at, source: lead.source, county: lead.county, category: lead.category };
  }

  /** `recent` plus this opening: no change if the lead is already there (only the first opening counts); drops entries older than 7 days.
   * shortcut: the dedupe covers 7 days; the caller's permanent scored-ids set covers the rest. */
  function remember(recent, lead, leadId, at) {
    var keep = (recent || []).filter(function (e) { return at - e.at <= KEEP_MS; });
    if (keep.some(function (e) { return e.leadId === leadId; })) { return keep; }
    keep.push(entry(lead, leadId, at));
    return keep;
  }

  var api = { parseLead: parseLead, features: features, entry: entry, remember: remember, CAP_MS: CAP_MS, KEEP_MS: KEEP_MS };

  root.APA = root.APA || {};
  root.APA.argusContext = api;

  if (typeof module !== 'undefined' && module.exports) { module.exports = api; }
})(typeof globalThis !== 'undefined' ? globalThis : self);
