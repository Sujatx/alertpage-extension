/*
 * Service worker. Two jobs here: the /get_systems fetch, and pointing the Data Feed link at
 * the right tab. The inactivity alarm with its session refresh (idle/watch.js) is loaded below.
 *
 * The toolbar button is handled entirely by action.default_popup (popup/popup.html),
 * so there is no onClicked listener here - Chrome never fires chrome.action.onClicked
 * once a default_popup is set, so one would be dead code that looks alive.
 *
 * CALLS TO ALERTPAGE, both read-only GETs: /get_systems on ap-portal (agreed 2026-09-02),
 * which turns a lead's feed string into a Data Feed system id, and /web/dashboard/ on
 * dispatch (agreed 2026-12-25, ADR-0022), which renews the session after real input.
 * Nothing else is contacted. Do not widen this without another decision.
 *
 * Why here and not in the content script: a fetch from a content script runs against
 * that page's own origin and CORS would block a cross-origin one. The worker's fetch
 * is covered by host_permissions instead, and carries her existing ap-portal session
 * cookie so the response is what her account can see.
 */
'use strict';

importScripts('config/data-feed-settings.js');
importScripts('idle/watch.js');   // inactivity alarm + session refresh

chrome.alarms.clear('apc.tick');   // left by versions that ran the collector

var DF = globalThis.APA.dataFeed;

var INDEX_KEY = 'apa.systemIndex';

// Floor on how often a `force` refetch is honoured. The Working Screen sets force after
// a failed lookup, and a system genuinely missing from her catalogue fails every time -
// without this floor, every such lead would pull the whole ~843 KB list again.
var MIN_REFETCH_MS = 5 * 60 * 1000;

// One in-flight fetch shared by every tab that asks. Two Working Screen tabs opening
// at once would otherwise pull ~843 KB twice.
var inFlight = null;

function readCache() {
  return new Promise(function (resolve) {
    try {
      chrome.storage.local.get([INDEX_KEY], function (got) {
        if (chrome.runtime.lastError) { resolve(null); return; }
        resolve((got || {})[INDEX_KEY] || null);
      });
    } catch (err) {
      resolve(null);
    }
  });
}

function writeCache(payload) {
  return new Promise(function (resolve) {
    var patch = {};
    patch[INDEX_KEY] = payload;
    try {
      chrome.storage.local.set(patch, function () { resolve(); });
    } catch (err) {
      resolve();
    }
  });
}

/**
 * Everything except ltp_id and system_name is dropped. The raw response carries
 * stream URLs, worker ids and container ids we have no use for, and storing it whole
 * would put most of a megabyte into chrome.storage.local for no reason.
 */
function slim(systems) {
  var out = [];
  if (!Array.isArray(systems)) { return out; }
  for (var i = 0; i < systems.length; i++) {
    var s = systems[i];
    if (!s || s.ltp_id == null || !s.system_name) { continue; }
    out.push({ ltp_id: s.ltp_id, system_name: String(s.system_name).trim() });
  }
  return out;
}

function fetchIndex() {
  if (inFlight) { return inFlight; }

  inFlight = fetch(DF.DATA_FEED_ORIGIN + DF.SYSTEMS_PATH, {
    method: 'GET',
    credentials: 'include',
    cache: 'no-cache'
  }).then(function (response) {
    if (!response.ok) { throw new Error('server returned ' + response.status); }
    // A signed-out session is answered with the login page, not a 401 - so a
    // non-JSON content type is the signal, not the status code.
    var type = response.headers.get('content-type') || '';
    if (type.indexOf('json') === -1) { throw new Error('not signed in to ap-portal'); }
    return response.json();
  }).then(function (systems) {
    var index = slim(systems);
    if (!index.length) { throw new Error('empty system list'); }
    var payload = { index: index, fetchedAt: Date.now() };
    return writeCache(payload).then(function () { return payload; });
  }).finally(function () {
    inFlight = null;
  });

  return inFlight;
}

/**
 * @param {boolean} force  skip the cache. The Working Screen sets this after a lookup
 *                         against the cached index came back empty, on the theory that
 *                         a system it has never seen is more likely new than absent.
 */
function getIndex(force) {
  return readCache().then(function (cached) {
    var age = Date.now() - ((cached && cached.fetchedAt) || 0);
    var usable = cached && cached.index && cached.index.length;
    var fresh = usable && age < DF.SYSTEM_INDEX_TTL_MS;

    if (fresh && (!force || age < MIN_REFETCH_MS)) { return cached; }

    return fetchIndex().catch(function (err) {
      // A stale cache still answers most lookups, and answering with it beats
      // rendering an unfiltered link because ap-portal happened to be logged out.
      if (cached && cached.index && cached.index.length) { return cached; }
      return { index: null, fetchedAt: 0, error: String(err && err.message || err) };
    });
  });
}

/**
 * Open the Data Feed in a tab that is not the Working Screen's, reusing the one that is
 * already open rather than stacking up a tab per lead.
 *
 * This lives here because the obvious version does not work. The link used to carry
 * target="apa-data-feed" and rely on the browser to find the tab by name - but the tab's
 * first navigation is cross-origin (dispatch -> ap-portal), and Chrome clears
 * window.name on cross-origin navigation. The name was gone before the second click
 * looked for it, so every click opened a new tab. chrome.tabs.query finds the tab by URL
 * instead, which also picks up a Data Feed tab she opened herself.
 *
 * No "tabs" permission: querying a pattern the extension already has host permission for
 * is enough. Nothing here is a network request - it is the browser's own tab list.
 */
function dataFeedUrl(raw) {
  var base = DF.DATA_FEED_ORIGIN + DF.DATA_FEED_PATH;
  var url = String(raw == null ? '' : raw);
  // Anything that is not a Data Feed URL collapses to the bare page rather than being
  // opened as given.
  return url.slice(0, base.length) === base ? url : base;
}

function openDataFeed(raw) {
  var url = dataFeedUrl(raw);

  return new Promise(function (resolve) {
    chrome.tabs.query({ url: DF.DATA_FEED_MATCH }, function (tabs) {
      if (chrome.runtime.lastError) { tabs = null; }
      var existing = (tabs && tabs.length) ? tabs[0] : null;

      if (!existing) {
        chrome.tabs.create({ url: url, active: true }, function () {
          void chrome.runtime.lastError;
          resolve({ ok: true, reused: false });
        });
        return;
      }

      chrome.tabs.update(existing.id, { url: url, active: true }, function () {
        if (chrome.runtime.lastError) {
          // The tab went away between the query and the update.
          chrome.tabs.create({ url: url, active: true }, function () {
            void chrome.runtime.lastError;
            resolve({ ok: true, reused: false });
          });
          return;
        }
        // Raise its window too - reusing a tab in a background window would otherwise
        // look like nothing happened.
        chrome.windows.update(existing.windowId, { focused: true }, function () {
          void chrome.runtime.lastError;
          resolve({ ok: true, reused: true });
        });
      });
    });
  });
}

// ------------------------------------------------------------------ routing

chrome.runtime.onMessage.addListener(function (message, sender, sendResponse) {
  if (!message) { return false; }

  if (message.type === 'apa.openDataFeed') {
    openDataFeed(message.url)
      .then(sendResponse)
      .catch(function (err) {
        sendResponse({ ok: false, error: String(err && err.message || err) });
      });
    return true;
  }

  if (message.type === 'apa.systemIndex') {
    getIndex(!!message.force)
      .then(sendResponse)
      .catch(function (err) {
        sendResponse({ index: null, fetchedAt: 0, error: String(err && err.message || err) });
      });
    return true;
  }

  return false;
});
