# FluidVoice Local API Reference (Meetings & Live Captions)

FluidVoice (macOS v1.6.13+) exposes a loopback-only HTTP server for local tools and agents.

## Connection & Security

- **Base URL:** `http://127.0.0.1:47733` (default port `47733`).
- **Enabling:** Disabled by default (`LocalAPIEnabled = false`). Enable Local API in FluidVoice Settings.
- **Custom port:** Stored in macOS UserDefaults (`LocalAPIPort`). `uv run scripts/fluidmeet_live.py` checks `FLUIDVOICE_API_PORT` first, then macOS `defaults read` for FluidVoice's `LocalAPIPort`, then falls back to `47733`.
- **DNS-rebinding guard (v1.6.13+):**
  - `Host` must be `127.0.0.1:<port>`, `localhost:<port>`, or `[::1]:<port>`.
  - Requests with an `Origin` header (browser fetches) are rejected with `403`.
  - Runs on loopback only; cloud-sandboxed web agents without local network access cannot reach `127.0.0.1`.

## Endpoints

### `GET /v1/health`

Returns `200 OK`:

```json
{
  "status": "ok",
  "version": "1.6.13"
}
```

### `GET /v1/meetings/live`

Returns FluidMeet's in-memory live captions for the currently recording meeting. Every response includes `Cache-Control: no-store`.

**Optional query parameters:**
- `session`: UUID of the last seen meeting session.
- `since`: Non-negative integer `revision` last seen for that session.

**Responses:**
- `304 Not Modified` (empty body): returned only when **both** `session` and `since` match the active reading. Revisions restart per meeting, so both parameters are required for `304`.
- `200 OK`: JSON snapshot:

```json
{
  "availability": {
    "reason": null,
    "state": "available"
  },
  "partials": [
    {
      "id": "UUID",
      "speaker": "you",
      "start": 12.4,
      "text": "in-progress phrase"
    }
  ],
  "revision": 42,
  "sessionID": "UUID-or-null",
  "utterances": [
    {
      "end": 4.75,
      "id": "UUID",
      "speaker": "them",
      "start": 3.0,
      "text": "Finalized caption text"
    }
  ]
}
```

- When **no meeting is recording** (or immediately after Stop): `200 OK` with `"sessionID": null`, `"revision": 0`, empty arrays, and `"availability": {"state": "unavailable", "reason": "No meeting is recording."}`.
- `availability.state`: `"available"`, `"degraded"`, or `"unavailable"`.
- `speaker`: `"you"` (local mic) or `"them"` (system/remote audio). Live captions do not distinguish individual remote participants and are English-only.
- `start` / `end`: seconds since recording start (`Double`).
- `400 Bad Request`: invalid `since` integer or invalid `session` UUID.
- `405 Method Not Allowed`: non-`GET` request.

### `GET /v1/meetings`

Lists saved meetings. Optional `?limit=N` (default `100`, max `1000`).

```json
{
  "count": 1,
  "items": [
    {
      "durationSeconds": 1820.5,
      "endedAt": "2026-11-13T18:30:20Z",
      "hasNotes": true,
      "id": "UUID",
      "languageCode": "en",
      "segmentCount": 145,
      "startedAt": "2026-11-13T18:00:00Z",
      "state": "completed",
      "title": "Weekly Sync",
      "transcriptIsComplete": true,
      "updatedAt": "2026-11-13T18:31:00Z"
    }
  ]
}
```

### `GET /v1/meetings/transcript`

Fetches a saved meeting's finalized transcript.

- Required query: `id=<meeting-uuid>`
- Optional query: `format=json|text|markdown` (default `json`; `markdown` requires builds including PR #1334 or newer, and `uv run scripts/fluidmeet_live.py` automatically falls back to `text` on `400`).

## Other Local API Routes (FYI)

- `GET /v1/history`
- `GET|POST /v1/dictionary/replacements`
- `GET|POST /v1/dictionary/custom-words`
- `POST /v1/transcribe` (up to 500 MB)
- `POST /v1/postprocess`
