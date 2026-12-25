/*
 * Inactivity alarm and session refresh, loaded into the service worker with importScripts().
 * Rules are in lib/idle.js (pure, tested); this file is the I/O around them.
 *
 * State is in chrome.storage.session on purpose: it outlives the worker but not a browser
 * restart, so yesterday's last input cannot ring the alarm this morning.
 */
'use strict';

importScripts('lib/idle.js');

(function (root) {
  var IDLE = root.APA.idle;
  var ALARM = 'apa.idle.tick';
  var STATE_KEY = 'apa.idle';
  var SETTINGS_KEY = 'apa.settings';
  var OLD_SITE = 'https://dispatch.alertpage.net/*';
  var ALERTPAGE = [OLD_SITE, 'https://compute.mithraslabs.ai/*'];   // the alarm rings only while one is open
  var DASHBOARD = 'https://dispatch.alertpage.net/web/dashboard/';

  // One at a time, so input that arrives while the alarm is starting still stops it.
  var chain = Promise.resolve();
  function serial(fn) {
    chain = chain.then(fn).catch(function (err) { console.warn('[AlertPage Assist] inactivity:', err); });
  }

  async function readState() { return (await chrome.storage.session.get(STATE_KEY))[STATE_KEY]; }
  function writeState(state) { return chrome.storage.session.set({ [STATE_KEY]: state }); }

  async function isRinging() {
    return (await chrome.runtime.getContexts({ contextTypes: ['OFFSCREEN_DOCUMENT'] })).length > 0;
  }

  /**
   * One GET of the Lead Dashboard so the server sees the session in use. The browser attaches
   * the cookie; nothing here reads it. redirect: 'manual' because a redirect could lead to the
   * Working Screen, which hands out a lead; it normally means the session is already gone.
   */
  async function refreshSession() {
    try {
      var res = await fetch(DASHBOARD, { credentials: 'include', cache: 'no-store', redirect: 'manual' });
      if (res.body) { res.body.cancel(); }
      console.info('[AlertPage Assist] session refresh:',
        res.type === 'opaqueredirect' ? 'redirected, probably signed out' : 'HTTP ' + res.status);
    } catch (err) {
      console.warn('[AlertPage Assist] session refresh failed:', err);
      serial(async function () {   // let the next input try again
        await writeState(Object.assign({}, await readState(), { refreshedAt: null }));
      });
    }
  }

  async function onInput() {
    var ringing = await isRinging();
    if (ringing) { await chrome.offscreen.closeDocument(); }
    var next = IDLE.afterInput(await readState(), ringing, Date.now());
    // The refresh is for the old site's session, so it needs an old-site tab. "Lead Processed"
    // shows on whichever page loads next, and the counters read it there: while one is loading,
    // leave it alone; the next input asks again.
    var old = await chrome.tabs.query({ url: OLD_SITE });
    if (next.refresh && old.length && old.every(function (t) { return t.status !== 'loading'; })) {
      next.state.refreshedAt = Date.now();
      refreshSession();
    }
    await writeState(next.state);
  }

  async function tick() {
    var tabs = await chrome.tabs.query({ url: ALERTPAGE });
    var settings = (await chrome.storage.local.get(SETTINGS_KEY))[SETTINGS_KEY] || {};
    var next = IDLE.check(await readState(), {
      now: Date.now(),
      tabOpen: tabs.length > 0,
      enabled: settings.idleAlarmEnabled !== false,
      minutes: settings.idleAlarmMinutes
    });
    await writeState(next.state);
    var ringing = await isRinging();
    if (next.ring && !ringing) {
      await chrome.offscreen.createDocument({
        url: 'idle/offscreen.html',
        reasons: ['AUDIO_PLAYBACK'],
        justification: 'Plays the inactivity alarm.'
      });
    } else if (!next.ring && ringing) {
      await chrome.offscreen.closeDocument();
    }
  }

  chrome.runtime.onMessage.addListener(function (message) {
    if (message && message.type === 'apa.input') { serial(onInput); }
    return false;
  });
  chrome.alarms.onAlarm.addListener(function (a) { if (a.name === ALARM) { serial(tick); } });
  chrome.tabs.onRemoved.addListener(function () { serial(tick); });
  chrome.storage.onChanged.addListener(function (changes, area) {
    if (area === 'local' && changes[SETTINGS_KEY]) { serial(tick); }
  });

  chrome.alarms.get(ALARM, function (a) {
    if (!a) { chrome.alarms.create(ALARM, { periodInMinutes: 0.5 }); }   // Chrome's shortest period
  });
})(self);
