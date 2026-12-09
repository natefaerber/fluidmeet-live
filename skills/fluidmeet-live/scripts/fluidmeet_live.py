#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Zero-dependency uv client for FluidVoice's Local API live meeting transcripts.

Works with FluidVoice v1.6.13+ on macOS (default http://127.0.0.1:47733).
Uses only Python 3 standard library modules and never sends an Origin header.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 47733
# Per-user on macOS ($TMPDIR); honors TMPDIR elsewhere.
DEFAULT_CURSOR_FILE = os.path.join(tempfile.gettempdir(), "fluidmeet-live-cursor.json")
DEFAULT_TIMEOUT = 5.0
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}
WATCH_MAX_FAILURES = 5

# Never route loopback traffic through http_proxy/HTTPS_PROXY: transcripts must stay on this Mac.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def detect_port(explicit_port: int | None) -> int:
    if explicit_port is not None:
        return explicit_port
    env_port = os.environ.get("FLUIDVOICE_API_PORT")
    if env_port:
        try:
            port = int(env_port)
            if 1 <= port <= 65535:
                return port
        except ValueError:
            pass

    # Best-effort check of FluidVoice macOS UserDefaults if running on Darwin.
    if sys.platform == "darwin":
        for domain in ("com.FluidApp.app", "com.altic.FluidVoice", "com.fluidvoice.app", "FluidVoice"):
            try:
                out = subprocess.check_output(
                    ["defaults", "read", domain, "LocalAPIPort"],
                    stderr=subprocess.DEVNULL,
                    text=True,
                    timeout=1.0,
                ).strip()
                port = int(out)
                if 1 <= port <= 65535:
                    return port
            except (subprocess.SubprocessError, ValueError, FileNotFoundError):
                continue
    return DEFAULT_PORT


def api_get(
    host: str,
    port: int,
    path: str,
    query: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> tuple[int, bytes, str]:
    qs = f"?{urllib.parse.urlencode(query)}" if query else ""
    netloc = f"[{host}]" if ":" in host and not host.startswith("[") else host
    url = f"http://{netloc}:{port}{path}{qs}"
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Accept": "application/json, text/markdown, text/plain",
            "User-Agent": "fluidmeet-live-skill/1.2",
        },
    )
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, resp.read(), ctype
    except urllib.error.HTTPError as exc:
        ctype = exc.headers.get("Content-Type", "") if exc.headers else ""
        if exc.code == 304:
            return 304, b"", ctype
        try:
            body = exc.read() if hasattr(exc, "read") else b""
        except (http.client.HTTPException, OSError):
            body = b""  # error body cut off; the status code is enough
        return exc.code, body, ctype
    except http.client.HTTPException as exc:
        # IncompleteRead, BadStatusLine, ...: FluidVoice restarting mid-response.
        raise ConnectionError(f"Bad response from FluidVoice Local API at {url.split('/v1')[0]}: {exc!r}") from exc
    except urllib.error.URLError as exc:
        raise ConnectionError(
            f"Cannot reach FluidVoice Local API at {url.split('/v1')[0]} ({exc.reason}). "
            "Verify FluidVoice (v1.6.13+) is running and Local API is enabled in Settings."
        ) from exc


def format_timestamp(seconds: float | int | None) -> str:
    if seconds is None:
        return "00:00"
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        return "00:00"
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def load_cursor(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_cursor(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # mkstemp: random name, O_EXCL, mode 0600, so nobody else can plant or read it.
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def utterance_key(item: dict[str, Any]) -> str:
    """Stable identity for a caption. Without an id, a hash of its content (no caption text on disk)."""
    uid = item.get("id")
    if uid is not None and uid != "":
        return str(uid)
    content = f"{item.get('start')}|{item.get('speaker')}|{item.get('text')}"
    return "h:" + hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]


_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def clean(value: Any) -> str:
    """Untrusted text on one line: control characters (newlines, escapes) become spaces."""
    return _CONTROL_CHARS.sub(" ", str(value))


_CONTROL_CHARS_KEEP_LINES = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def body_text(body: bytes) -> str:
    """An HTTP error body for a one-line message, made safe to print."""
    return clean(body.decode("utf-8", errors="replace"))


def dicts(value: Any) -> list[dict[str, Any]]:
    """The dict items of a list from the API; anything else is treated as empty."""
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def parse_object(body: bytes) -> dict[str, Any]:
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"unexpected response from FluidVoice: expected a JSON object, got {type(data).__name__}")
    return data


def format_utterance_line(item: dict[str, Any], partial: bool = False) -> str:
    ts = format_timestamp(item.get("start"))
    speaker = clean(item.get("speaker") or "unknown").strip().capitalize()
    text = clean(item.get("text") or "").strip()
    prefix = "[LIVE] " if partial else ""
    return f"{prefix}[{ts}] {speaker}: {text}"


def cmd_health(args: argparse.Namespace, host: str, port: int) -> int:
    status, body, _ = api_get(host, port, "/v1/health", timeout=args.timeout)
    if status != 200:
        print(f"ERROR: HTTP {status}: {body_text(body)}", file=sys.stderr)
        return 1
    data = parse_object(body)
    if args.json:
        print(json.dumps({"url": f"http://{host}:{port}", **data}, indent=2))
    else:
        print(f"OK FluidVoice {clean(data.get('version', 'unknown'))} at http://{host}:{port}")
    return 0


def poll_once(
    host: str,
    port: int,
    prev: dict[str, Any],
    full: bool,
    timeout: float,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Poll /v1/meetings/live once. Takes the previous cursor state, returns (result, new state).

    `full` reprints every caption of the current session but still uses the previous
    state to detect a meeting that ended.
    """
    prev_session = prev.get("sessionID")
    prev_revision = prev.get("revision")
    seen_ids = set() if full else {str(x) for x in prev.get("seenUtteranceIDs") or []}

    query: dict[str, str] = {}
    if not full and prev_session and prev_revision is not None:
        query["session"] = str(prev_session)
        query["since"] = str(prev_revision)

    status, body, _ = api_get(host, port, "/v1/meetings/live", query=query or None, timeout=timeout)

    if status == 304:
        result = {
            "status": "unchanged",
            "sessionID": prev_session,
            "revision": prev_revision,
            "newUtterances": [],
            "partials": [],
        }
        return result, prev

    if status != 200:
        raise RuntimeError(f"HTTP {status}: {body_text(body)}")

    payload = parse_object(body)
    session_id = payload.get("sessionID")
    revision = payload.get("revision", 0)
    availability = payload.get("availability")
    if not isinstance(availability, dict):
        availability = {"state": "unknown", "reason": None}
    utterances = dicts(payload.get("utterances"))
    partials = dicts(payload.get("partials"))

    # Idle now, or a different session (the previous meeting ended between two polls):
    # report ENDED alone. A new session's captions come on the next poll, so they never
    # mix into the previous meeting's wrap-up.
    if session_id is None or (prev_session and prev_session != session_id):
        state = {"sessionID": None, "revision": 0, "seenUtteranceIDs": [], "lastEndedSessionID": prev_session}
        result = {
            "status": "ended" if prev_session else "idle",
            "endedSessionID": prev_session,
            "sessionID": None,
            "revision": revision,
            "availability": availability,
            "newUtterances": [],
            "partials": [],
        }
        return result, state

    new_utterances = [u for u in utterances if utterance_key(u) not in seen_ids]
    state = {
        "sessionID": session_id,
        "revision": revision,
        "seenUtteranceIDs": [utterance_key(u) for u in utterances],
    }
    result = {
        "status": "active",
        "sessionID": session_id,
        "revision": revision,
        "availability": availability,
        "totalUtterances": len(utterances),
        "newUtterances": new_utterances,
        "partials": partials,
    }
    return result, state


def render_poll_text(result: dict[str, Any], include_partials: bool) -> str:
    st = result["status"]
    lines: list[str] = []
    if st == "unchanged":
        lines.append(clean(f"UNCHANGED session={result['sessionID']} revision={result['revision']}"))
        return "\n".join(lines)

    if st == "idle":
        reason = (result.get("availability") or {}).get("reason") or "No meeting is recording."
        lines.append(clean(f"IDLE ({reason})"))
        return "\n".join(lines)

    if st == "ended":
        lines.append(clean(f"ENDED previous_session={result.get('endedSessionID')}"))
        return "\n".join(lines)

    avail = result.get("availability") or {}
    avail_state = avail.get("state", "unknown")
    avail_note = f" ({avail.get('reason')})" if avail.get("reason") else ""
    header = (
        f"ACTIVE session={result['sessionID']} revision={result['revision']} "
        f"availability={avail_state}{avail_note} "
        f"new={len(result['newUtterances'])}/{result.get('totalUtterances', 0)}"
    )
    lines.append(clean(header))
    for u in result["newUtterances"]:
        lines.append(format_utterance_line(u, partial=False))
    if include_partials:
        for p in result["partials"]:
            lines.append(format_utterance_line(p, partial=True))
    return "\n".join(lines)


def emit(result: dict[str, Any], args: argparse.Namespace, include_partials: bool, one_line: bool) -> None:
    if args.json:
        print(json.dumps(result) if one_line else json.dumps(result, indent=2), flush=True)
    else:
        print(render_poll_text(result, include_partials=include_partials), flush=True)


def cmd_poll(args: argparse.Namespace, host: str, port: int) -> int:
    cursor_path = None if args.no_cursor else Path(args.cursor_file)
    prev = load_cursor(cursor_path) if (cursor_path and not args.reset) else {}
    result, state = poll_once(host, port, prev, full=args.full, timeout=args.timeout)
    # Print first: captions are marked seen only once they have been shown.
    emit(result, args, include_partials=args.include_partials, one_line=False)
    if cursor_path:
        save_cursor(cursor_path, state)
    return 0


def cmd_watch(args: argparse.Namespace, host: str, port: int) -> int:
    # State lives in memory for the whole run (so --no-cursor works) and is saved
    # after each poll when a cursor file is in use.
    cursor_path = None if args.no_cursor else Path(args.cursor_file)
    state = load_cursor(cursor_path) if (cursor_path and not args.reset) else {}
    deadline = time.monotonic() + args.duration if args.duration > 0 else None
    last_partials_key: str | None = None
    last_avail_state: str | None = None
    first = True
    failures = 0

    while True:
        try:
            result, state = poll_once(host, port, state, full=(args.full and first), timeout=args.timeout)
            failures = 0
        except (OSError, ValueError, RuntimeError) as exc:
            failures += 1
            print(f"WARN: poll failed ({failures}/{WATCH_MAX_FAILURES}): {exc}", file=sys.stderr, flush=True)
            if failures >= WATCH_MAX_FAILURES:
                raise
            result = None
        else:
            first = False

        st = result["status"] if result else None
        if st == "active":
            partials_key = json.dumps(result["partials"], sort_keys=True) if args.include_partials else ""
            avail_state = (result.get("availability") or {}).get("state")
            has_new = bool(result["newUtterances"]) or (
                args.include_partials and partials_key != last_partials_key and bool(result["partials"])
            )
            if has_new or avail_state != last_avail_state:
                emit(result, args, include_partials=args.include_partials, one_line=True)
                last_partials_key = partials_key
            last_avail_state = avail_state
        elif st == "ended":
            emit(result, args, include_partials=False, one_line=True)
            last_avail_state = None
        elif st == "idle" and args.verbose_idle:
            emit(result, args, include_partials=False, one_line=True)

        if result and cursor_path:
            try:
                save_cursor(cursor_path, state)
            except OSError as exc:
                print(f"WARN: could not save cursor {cursor_path}: {exc}", file=sys.stderr, flush=True)
        if st == "ended" and args.stop_on_end:
            return 0

        if deadline is not None and time.monotonic() >= deadline:
            return 0
        sleep_s = args.interval
        if deadline is not None:
            sleep_s = min(sleep_s, max(0.0, deadline - time.monotonic()))
        if sleep_s > 0:
            time.sleep(sleep_s)


def cmd_meetings(args: argparse.Namespace, host: str, port: int) -> int:
    status, body, _ = api_get(
        host, port, "/v1/meetings", query={"limit": str(args.limit)}, timeout=args.timeout
    )
    if status != 200:
        print(f"ERROR: HTTP {status}: {body_text(body)}", file=sys.stderr)
        return 1
    data = parse_object(body)
    if args.json:
        print(json.dumps(data, indent=2))
        return 0
    items = dicts(data.get("items"))
    if not items:
        print("No saved meetings found.")
        return 0
    for item in items:
        dur = format_timestamp(item.get("durationSeconds"))
        started = str(item.get("startedAt") or "")[:16].replace("T", " ")
        title = item.get("title") or "(untitled)"
        state = item.get("state") or ""
        print(clean(f"{item.get('id')} | {started} | {dur} | {state} | {title}"))
    return 0


def wait_for_saved_meeting(
    host: str,
    port: int,
    meeting_id: str,
    wait_seconds: float,
    timeout: float,
) -> None:
    """Wait until the saved meeting finishes finalizing (or deadline expires)."""
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        status, body, _ = api_get(host, port, "/v1/meetings", query={"limit": "20"}, timeout=timeout)
        if status == 200:
            items = dicts(parse_object(body).get("items"))
            match = next((it for it in items if str(it.get("id", "")).lower() == meeting_id.lower()), None)
            if match:
                state = str(match.get("state") or "").lower()
                is_complete = match.get("transcriptIsComplete")
                if state == "completed" or is_complete is True:
                    return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(2.0, remaining))


def fetch_transcript(
    host: str,
    port: int,
    meeting_id: str,
    fmt: str,
    timeout: float,
) -> tuple[int, bytes]:
    status, body, _ = api_get(
        host,
        port,
        "/v1/meetings/transcript",
        query={"id": meeting_id, "format": fmt},
        timeout=timeout,
    )
    # Older FluidVoice builds reject format=markdown with 400; fall back to text.
    if status == 400 and fmt == "markdown":
        status, body, _ = api_get(
            host,
            port,
            "/v1/meetings/transcript",
            query={"id": meeting_id, "format": "text"},
            timeout=timeout,
        )
    return status, body


def cmd_transcript(args: argparse.Namespace, host: str, port: int) -> int:
    if args.wait > 0:
        wait_for_saved_meeting(host, port, args.id, wait_seconds=args.wait, timeout=args.timeout)

    status, body = fetch_transcript(host, port, args.id, args.format, timeout=args.timeout)
    if status == 404 and args.wait > 0:
        # One final retry if FluidMeet saved right after the wait loop ended.
        time.sleep(1.0)
        status, body = fetch_transcript(host, port, args.id, args.format, timeout=args.timeout)

    if status != 200:
        print(f"ERROR: HTTP {status}: {body_text(body)}", file=sys.stderr)
        return 1
    # Keep newlines and tabs; drop other control characters (terminal escapes).
    print(_CONTROL_CHARS_KEEP_LINES.sub("", body.decode("utf-8", errors="replace")))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="FluidVoice Local API live meeting client")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Loopback host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Local API port (default: auto/47733)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="HTTP timeout in seconds")

    sub = parser.add_subparsers(dest="command", required=True)

    p_health = sub.add_parser("health", help="Check whether FluidVoice Local API is reachable")
    p_health.add_argument("--json", action="store_true", help="Emit JSON output")

    p_poll = sub.add_parser("poll", help="Poll live meeting captions once")
    p_poll.add_argument("--cursor-file", default=DEFAULT_CURSOR_FILE, help="Cursor file path")
    p_poll.add_argument("--no-cursor", action="store_true", help="Do not read or write a cursor file")
    p_poll.add_argument(
        "--full", action="store_true", help="Reprint all utterances in the current session (still detects ENDED)"
    )
    p_poll.add_argument(
        "--reset", action="store_true", help="Ignore any saved cursor and start fresh (use when attaching)"
    )
    p_poll.add_argument("--include-partials", action="store_true", help="Include in-progress partial captions")
    p_poll.add_argument("--json", action="store_true", help="Emit JSON output")

    p_watch = sub.add_parser("watch", help="Continuously poll live captions for a duration or until end")
    p_watch.add_argument("--interval", type=float, default=2.0, help="Seconds between polls (default: 2.0)")
    p_watch.add_argument("--duration", type=float, default=30.0, help="Seconds to watch (0 = unlimited)")
    p_watch.add_argument("--cursor-file", default=DEFAULT_CURSOR_FILE, help="Cursor file path")
    p_watch.add_argument("--no-cursor", action="store_true", help="Do not read or write a cursor file")
    p_watch.add_argument("--full", action="store_true", help="Include existing session utterances on first poll")
    p_watch.add_argument("--reset", action="store_true", help="Ignore any saved cursor and start fresh")
    p_watch.add_argument("--include-partials", action="store_true", help="Include in-progress partial captions")
    p_watch.add_argument(
        "--stop-on-end",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Exit when the meeting ends (default: on; --no-stop-on-end keeps watching)",
    )
    p_watch.add_argument("--verbose-idle", action="store_true", help="Print idle status lines while waiting")
    p_watch.add_argument("--json", action="store_true", help="Emit newline-delimited JSON")

    p_meetings = sub.add_parser("meetings", help="List saved FluidMeet meetings")
    p_meetings.add_argument("--limit", type=int, default=10, help="Max meetings to list (default: 10)")
    p_meetings.add_argument("--json", action="store_true", help="Emit JSON output")

    p_tx = sub.add_parser("transcript", help="Fetch a saved meeting's finalized transcript")
    p_tx.add_argument("id", help="Meeting UUID")
    p_tx.add_argument("--format", choices=("markdown", "text", "json"), default="markdown")
    p_tx.add_argument(
        "--wait",
        type=float,
        default=0.0,
        help="Wait up to N seconds for FluidMeet to finish finalizing the saved transcript",
    )

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.host.lower() not in LOOPBACK_HOSTS:
        parser.error(f"--host must be a loopback address ({', '.join(sorted(LOOPBACK_HOSTS))}), got {args.host!r}")
    port = detect_port(args.port)
    try:
        if args.command == "health":
            return cmd_health(args, args.host, port)
        if args.command == "poll":
            return cmd_poll(args, args.host, port)
        if args.command == "watch":
            return cmd_watch(args, args.host, port)
        if args.command == "meetings":
            return cmd_meetings(args, args.host, port)
        if args.command == "transcript":
            return cmd_transcript(args, args.host, port)
    except (OSError, ValueError, RuntimeError) as exc:
        # OSError covers ConnectionError and TimeoutError; ValueError covers bad JSON.
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
