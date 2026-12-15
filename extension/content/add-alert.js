/*
 * Add Alert page: the ID pill (from "Your ID", apa.dispatcherId) next to the Internal
 * Notes label, as on the Working Screen. Only that pill; no collector, nothing else.
 * DOM read live 2026-12-15: div.form-group > label.control-label + textarea#internal-notes.
 */
(function () {
  'use strict';

  var APA = window.APA || {};
  var S = APA.selectors || {};

  chrome.storage.local.get('apa.dispatcherId', function (got) {
    if (chrome.runtime.lastError) { return; }
    var text = APA.notes.idPillText(got['apa.dispatcherId']);
    var textarea = document.querySelector((S.internalNotes && S.internalNotes.sel) || '#internal-notes');
    var label = textarea && textarea.closest('.form-group') && textarea.closest('.form-group').querySelector('label.control-label');
    if (!text || !label || label.dataset.apaPills === '1') { return; }
    label.dataset.apaPills = '1';
    label.classList.add('apa-notes-label-row');
    label.style.justifyContent = 'flex-start'; // Working Screen pushes pills right; here they sit beside the label

    // type="button": inside AlertPage's <form> a default button would submit the alert.
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'apa-pill';
    btn.textContent = text;
    btn.addEventListener('click', function () {
      textarea.value = text;
      textarea.dispatchEvent(new Event('change', { bubbles: true }));
    });

    var row = document.createElement('span');
    row.className = 'apa-notes-pills';
    row.appendChild(btn);
    label.appendChild(row);
  });
})();
