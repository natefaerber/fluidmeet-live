# Changelog

## Unreleased

### Changed
- `uv` is the one documented way to run the script and the tests; the `python3` fallback is gone. In a sandbox, call `uv` by its full path and point `UV_CACHE_DIR` at a writable directory. The test command pins Python 3.10+.

## 1.2.0

### Fixed
- Requests to FluidVoice no longer go through `http_proxy` / `HTTPS_PROXY`; `--host` must be a loopback address.
- `poll --reset` / `watch --reset` ignore a cursor left from an earlier meeting, so attaching no longer reports that meeting as `ENDED`.
- When one meeting ends and another starts between two polls, the script prints `ENDED previous_session=<id>` for the first one.
- `--full` reprints the session without losing the end-of-meeting signal.
- The default cursor lives in the per-user temp directory and is written privately (`0600`, random temp name).
- Timeouts and non-JSON replies print a one-line `ERROR` instead of a traceback; `watch` retries up to 5 failed polls in a row.
- `watch --no-cursor` prints each caption once and detects the end of the meeting.
- `--stop-on-end` can be turned off with `--no-stop-on-end`.
- Captions without an `id` are no longer repeated on every poll, and the cursor stores a hash for them, never caption text.
- A response cut off mid-way (FluidVoice restarting), or JSON of an unexpected shape, is a retried poll in `watch` and a one-line `ERROR` elsewhere, not a traceback.
- Caption text, speaker names, IDs and HTTP error bodies are printed on one line with control characters removed, and saved transcripts without terminal escapes, so server text cannot forge an `ENDED` line or escape sequences.
- A session switch prints `ENDED` alone; the new meeting's captions come on the next poll, never in the previous meeting's output.
- Captions are marked seen only after they are printed; a failed cursor save in `watch` is a warning.

### Changed
- The skill looks things up on its own only for questions you ask; questions from others on the call are offered, not run, and workspace contents never go into web searches.
- The skill resolves the script's absolute path and follows the call with a background `watch --duration 0` where it can.
- The README now covers public HTTPS install, privacy and troubleshooting.
- Added tests (`python3 -m unittest discover -s tests`).
- Added an MIT LICENSE.

## 1.1.0

- First release: Claude Code, Codex and Gemini CLI packaging.
