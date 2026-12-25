/*
 * The inactivity alarm. This document existing is the alarm ringing: idle/watch.js opens it
 * to start and closes it to stop. First ring at half volume, then full.
 */
'use strict';

var FULL = 0.35;     // alarm.mp3 is mastered at -4 LUFS; this brings it to about -13, as loud as music
var GAP_MS = 3000;   // Chrome closes the document after 30 s without audio, so keep this short

var audio = new Audio('alarm.mp3');
audio.volume = FULL / 2;
audio.addEventListener('ended', function () {
  setTimeout(function () {
    audio.volume = FULL;
    audio.play();
  }, GAP_MS);
});
audio.play();
