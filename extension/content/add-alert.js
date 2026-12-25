/*
 * Add Alert page: the ID pill (from "Your ID", apa.dispatcherId) next to the Internal
 * Notes label, as on the Working Screen. Only that pill; no collector, nothing else.
 * DOM read live 2026-12-15: div.form-group > label.control-label + textarea#internal-notes.
 */
(function () {
  'use strict';

  var APA = window.APA || {};
  var S = APA.selectors || {};

  // Send Supervisor -> "<county> sent" in the chat. The page's own inline onclick runs first
  // (checkFormData, then it disables the buttons and submits), so a disabled button means
  // the alert really went out; an enabled one means validation failed - send nothing.
  var sendBtn = document.querySelector('#send-supervisor-btn');
  if (sendBtn) {
    sendBtn.addEventListener('click', function () {
      if (!sendBtn.disabled) { return; }
      var county = document.querySelector('#countyname');
      var text = APA.notes.countyChatText(county && county.value);
      var input = document.querySelector((S.chatInput && S.chatInput.sel) || '#chat-text-box-1');
      var send = document.querySelector((S.chatSendButton && S.chatSendButton.sel) || '#msg-submit-1');
      if (!text || !input || !send) { return; }
      input.value = text;
      send.click();
    });
  }

  // City -> Jurisdiction, as on the Working Screen. Polled because AlertPage fills City with
  // jQuery .val(), which fires no event. Writes only when City changes, so a hand-typed
  // Jurisdiction stays; never blanks it.
  var city = document.querySelector((S.cityName && S.cityName.sel) || '#cityname');
  var jurisdiction = document.querySelector((S.jurisdiction && S.jurisdiction.sel) || '#jurisdiction');
  if (city && jurisdiction) {
    var lastCity = null;
    setInterval(function () {
      var value = city.value.trim();
      if (value === lastCity) { return; }
      lastCity = value;
      if (value) { jurisdiction.value = value; }
    }, 500);
  }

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
