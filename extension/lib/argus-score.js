/*
 * Argus scorer (ADR-0021): scores a lead from an exported model.json, no Python. Pure: no DOM, no chrome.*,
 * shared by the service worker and tests/run-tests.js. It follows the spec in ml/leadml/export.py
 * (score_with_spec) and must match it within 1e-6; tests/fixtures/argus-golden.json proves it.
 *
 *   var scorer = APA.argusScore.prepare(modelJson);
 *   var result = APA.argusScore.score(scorer, leadText, contextFeatures); // { score, z }
 *
 * Anything unexpected throws; the caller catches, logs status "error" and carries on.
 */
(function (root) {
  'use strict';

  var RUN = /[\p{L}\p{N}_]+/gu;   // Python \w: letters, digits, underscore (marks are not word characters)

  /** Lower-case, then maximal runs of word characters at least 2 code points long. */
  function tokens(text) {
    var runs = String(text).toLowerCase().match(RUN) || [];
    return runs.filter(function (t) { return Array.from(t).length >= 2; });
  }

  /** Builds the lookup once per service-worker wake; checks the file has the shape this code understands. */
  function prepare(model) {
    if (!model || model.format !== 1) { throw new Error('unsupported model format'); }
    var n = model.terms.length;
    if (model.idf.length !== n || model.text_weights.length !== n) { throw new Error('model arrays differ in length'); }
    var ctx = model.context;
    var m = ctx.columns.length;
    if (ctx.mean.length !== m || ctx.scale.length !== m || ctx.weights.length !== m) { throw new Error('context arrays differ in length'); }
    var index = new Map();
    for (var i = 0; i < n; i++) { index.set(model.terms[i], i); }
    return { model: model, index: index };
  }

  /** The probability that the lead needs a supervisor (low = likely spam), and the raw sum z behind it. */
  function score(scorer, text, context) {
    var model = scorer.model;
    var toks = tokens(text);
    var counts = new Map();
    function add(term) {
      if (scorer.index.has(term)) { counts.set(term, (counts.get(term) || 0) + 1); }
    }
    for (var i = 0; i < toks.length; i++) {
      add(toks[i]);
      if (i + 1 < toks.length) { add(toks[i] + ' ' + toks[i + 1]); }
    }

    var weighted = [];
    var sumSquares = 0;
    counts.forEach(function (count, term) {
      var j = scorer.index.get(term);
      var v = (1 + Math.log(count)) * model.idf[j];
      weighted.push([j, v]);
      sumSquares += v * v;
    });
    var z = model.intercept;
    if (sumSquares > 0) {
      var norm = Math.sqrt(sumSquares);
      weighted.forEach(function (p) { z += model.text_weights[p[0]] * p[1] / norm; });
    }

    var ctx = model.context;
    for (var k = 0; k < ctx.columns.length; k++) {
      var raw = context ? context[ctx.columns[k]] : undefined;
      if (typeof raw !== 'number' || !isFinite(raw) || raw < 0) { throw new Error('bad context value: ' + ctx.columns[k]); }
      z += ctx.weights[k] * (Math.log1p(raw) - ctx.mean[k]) / ctx.scale[k];
    }
    var p = z >= 0 ? 1 / (1 + Math.exp(-z)) : Math.exp(z) / (1 + Math.exp(z));
    return { score: p, z: z };
  }

  var api = { tokens: tokens, prepare: prepare, score: score };

  root.APA = root.APA || {};
  root.APA.argusScore = api;

  if (typeof module !== 'undefined' && module.exports) { module.exports = api; }
})(typeof globalThis !== 'undefined' ? globalThis : self);
