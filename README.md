<div align="center">
  <img src="assets/icon.png" width="80" alt="AlertPage icon">

  # AlertPage triage assist
</div>

Tools for a fire-station dispatcher who triages incident leads on AlertPage. Three parts:

1. A **Chrome extension** that makes the Working Screen faster to work with and records, passively,
   what the dispatcher sees and decides.
2. A **collection backend** that receives those records.
3. A local **machine-learning** pipeline that learns, from the recorded decisions, which leads are noise
   (Mark As Duplicate, Do Not Send) and which need attention (Send Supervisor). Its first use will be to
   put a "likely spam" label on the lead heading, never to reorder or hide.

Collection ended on 15 December 2026: the backend rejects uploads and the collector was removed from the
extension. Parts 2 and 3 are kept as an archive.

AlertPage's own servers are not changed; everything runs in the browser, on our own Cloudflare Worker,
or on a local laptop.

## How the parts fit

```
 AlertPage Working Screen ──► extension/ ──collector batches──► server/ (Cloudflare Worker + D1)
   (dispatch.alertpage.net)    reformat, Monitor,                  ingest, daily reconcile,
                               Data Feed link, collector           90-day retention
                                                                          │
                                                 D1 export (local, by hand)│
                                                                          ▼
                                                   ml/  (laptop only: snapshots, experiments, report)
```

## Components

| Folder | What it is | Documentation |
|---|---|---|
| [`extension/`](extension/) | Chrome MV3 extension (load this folder unpacked) | [extension/README.md](extension/README.md) |
| [`server/`](server/) | Cloudflare Worker `apc-ingest` + D1 `apc_core`: collector ingest, cron, check-in page | [server/README.md](server/README.md) |
| [`ml/`](ml/) | ML research and pipeline for the Argus models: dataset build, experiments, run records, model registry, HTML report | [ml/README.md](ml/README.md) |
| [`tools/`](tools/) | Double-click updater for the dispatcher, release zip builder | [tools/README.md](tools/README.md) |
| [`tests/`](tests/) | Extension `lib/` and `config/` tests (`node tests/run-tests.js`) | |
| [`assets/`](assets/) | Icon source | |

Local only, never in git: `captures/` (raw captures, database snapshots, per-lead predictions),
`docs/` (design, decisions, research log), `ml/report/` (generated report), `dist/` (release builds).

## Tests

```bash
node tests/run-tests.js                 # extension lib/ + config/
node server/test/ingest.test.mjs        # Worker + D1, locally with wrangler
cd ml && uv run pytest                  # ML pipeline
```

## Privacy

The collector never reads passwords, cookies, CSRF tokens, the chat input box or keystrokes. Data that
contains transcripts or chat is only analysed on the local laptop, never uploaded to a cloud service.
