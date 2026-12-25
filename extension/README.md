# AlertPage Working Screen Assist (extension)

Part of the [AlertPage project](../README.md).

A Chrome MV3 extension that reformats AlertPage's Working Screen for faster triage and
links each lead straight through to the matching Data Feed search.

## Features

- **Cleaner lead details** — transcript, source, category, and keywords reordered into a readable block
- **Keyword highlighting** in the transcript
- **Inline audio player** for the transmission link
- **Jurisdiction auto-fill** from City, closing a gap in AlertPage's own address autocomplete
- **Reworked footer buttons** making it intuitive
- **Monitor button** that fills the chat with `/m <county>` in one click
- **Add Alert page** — Jurisdiction auto-fill from City, your ID pill next to Internal Notes, and **Send Supervisor** shows how many alerts you have sent (back to 0 after 3 hours without one) and posts `<county> sent` (first word of a 2-word county, else first 2 words) to the chat
- **Data Feed link** that opens the Data Feed pre-filtered to a lead's system, county, and time window, reusing one tab across leads
- **Inactivity alarm** — rings when you have not used the mouse or keyboard on AlertPage for 10 minutes (adjustable)
- **Session refresh** — while you are working, keeps your AlertPage session in use in the background

## Install

```bash
chrome://extensions → Developer mode → Load unpacked → select this extension/ folder
```

Then open a lead at `https://dispatch.alertpage.net/web/working-queue/<lead id>/`.

The Data Feed link needs you signed in to `ap-portal.alertpage.net` in the same browser.
If you aren't, the link still works — it just opens the Data Feed unfiltered.

**One-time setup:** open the toolbar popup → **Your ID**, and enter your
company ID (for example `ap422`). It is the ID pill next to Internal Notes.

## Update

Double-click `Update AlertPage.bat` (see [tools/README.md](../tools/README.md)), or download the
latest zip from GitHub and extract it over the **same** folder. Then click the reload icon on
the extension in `chrome://extensions`. Your settings are kept.

## Usage

Open a lead and the layout, highlighting, audio player, and jurisdiction auto-fill are
already applied — nothing to turn on.

- **Monitor** fills the chat with `/m <county>` for you to review and send, or sends it at once if
  that was switched on before its popup switch was removed.
- **Data Feed ↗** opens the Data Feed pre-filtered to that lead's system, county, and
  time window, reusing one tab across leads instead of piling up new ones.
- The toolbar icon is the only settings surface: the inactivity alarm, Your ID
  and dark mode — everything saves as you type.

## Inactivity alarm and session refresh

The alarm covers `dispatch.alertpage.net` and the new page, `compute.mithraslabs.ai`. AlertPage flags you after 30 minutes of inactivity. The alarm rings before that: after 10 minutes
by default, or 5, 15 or any number up to 29, set under **Inactivity alarm** in the popup.

- Any mouse or key use on either site or the Data Feed counts, in any tab. Only the fact that you
  did something is noted, never which key or what you clicked. Use of other sites does not count.
- It rings only while a tab of either site is open, including one left on the sign-in page.
  The first ring is at half volume, the rest at full, and it repeats until you use the mouse or
  keyboard on one of those pages.
- Sound: [Alarm.wav](https://freesound.org/people/Tempouser/sounds/259537/) by Tempouser on Freesound, CC0
  (`idle/alarm.mp3`).
- After you update or reload the extension, reload your open AlertPage and Data Feed tabs. Until
  then they cannot report your activity.

The session refresh is for `dispatch.alertpage.net` only, and runs only while one of its tabs is open. It asks AlertPage for the Lead Dashboard in the background, at most every 3 minutes
and only after real mouse or key use. The first input after the alarm triggers one at once. It sends
nothing while you are away, never reloads a page, and never reads your session cookie. It has no
switch of its own. If sessions last 15 minutes, an alarm set to 12 minutes or more can ring too late to save one.

It cannot stop the Working Screen's own 15-minute countdown, which signs you out when it ends.

## Network

- `GET /get_systems` on `ap-portal.alertpage.net`, to turn a lead's feed name into the
  Data Feed's system id. Cached for 12 hours.
- `GET /web/dashboard/` on `dispatch.alertpage.net` — the session refresh, only after real input.

No third-party calls, and no AI.

## Tests

From the repository root:

```bash
node tests/run-tests.js            # lib/ and config/ (no browser)
node server/test/ingest.test.mjs   # Worker + D1, runs locally with wrangler
```

Release zip: `node tools/build-release.mjs` (writes `dist/`; see [tools/README.md](../tools/README.md)).
