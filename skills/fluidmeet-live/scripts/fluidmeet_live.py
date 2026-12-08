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
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 47733
DEFAULT_CURSOR_FILE = "/tmp/fluidmeet-live-cursor.json"
DEFAULT_TIMEOUT = 5.0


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
    url = f"http://{host}:{port}{path}{qs}"
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Host": f"{host}:{port}",
            "Accept": "application/json, text/markdown, text/plain",
            "User-Agent": "fluidmeet-live-skill/1.1",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, resp.read(), ctype
    except urllib.error.HTTPError as exc:
        ctype = exc.headers.get("Content-Type", "") if exc.headers else ""
        if exc.code == 304:
            return 304, b"", ctype
        body = exc.read() if hasattr(exc, "read") else b""
        return exc.code, body, ctype
    except urllib.error.URLError as exc:
        raise ConnectionError(
            f"Cannot reach FluidVoice Local API at http://{host}:{port} ({exc.reason}). "
            "Verify FluidVoice (v1.6.13+) is running and Local API is enabled in Settings."
        ) from exc


def format_timestamp(seconds: float | int | None) -> str:
    if seconds is None:
        return "00:00"
    total = max(0, int(round(float(seconds))))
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
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def format_utterance_line(item: dict[str, Any], partial: bool = False) -> str:
    ts = format_timestamp(item.get("start"))
    speaker = str(item.get("speaker") or "unknown").capitalize()
    text = str(item.get("text") or "").strip()
    prefix = "[LIVE] " if partial else ""
    return f"{prefix}[{ts}] {speaker}: {text}"


def cmd_health(args: argparse.Namespace, host: str, port: int) -> int:
    status, body, _ = api_get(host, port, "/v1/health", timeout=args.timeout)
    if status != 200:
        print(f"ERROR: HTTP {status}: {body.decode('utf-8', errors='replace')}", file=sys.stderr)
        return 1
    data = json.loads(body.decode("utf-8"))
    if args.json:
        print(json.dumps({"url": f"http://{host}:{port}", **data}, indent=2))
    else:
        print(f"OK FluidVoice {data.get('version', 'unknown')} at http://{host}:{port}")
    return 0


def poll_once(
    host: str,
    port: int,
    cursor_path: Path | None,
    full: bool,
    timeout: float,
) -> dict[str, Any]:
    prev = load_cursor(cursor_path) if (cursor_path and not full) else {}
    prev_session = prev.get("sessionID")
    prev_revision = prev.get("revision")
    seen_ids = set(prev.get("seenUtteranceIDs") or [])

    query: dict[str, str] = {}
    if not full and prev_session and prev_revision is not None:
        query["session"] = str(prev_session)
        query["since"] = str(prev_revision)

    status, body, _ = api_get(host, port, "/v1/meetings/live", query=query or None, timeout=timeout)

    if status == 304:
        return {
            "status": "unchanged",
            "sessionID": prev_session,
            "revision": prev_revision,
            "newUtterances": [],
            "partials": [],
        }

    if status != 200:
        raise RuntimeError(f"HTTP {status}: {body.decode('utf-8', errors='replace')}")

    payload = json.loads(body.decode("utf-8"))
    session_id = payload.get("sessionID")
    revision = payload.get("revision", 0)
    availability = payload.get("availability") or {"state": "unknown", "reason": None}
    utterances = payload.get("utterances") or []
    partials = payload.get("partials") or []

    # Active session transitioned to idle (meeting ended).
    if session_id is None:
        ended_session = prev_session
        if cursor_path:
            save_cursor(
                cursor_path,
                {"sessionID": None, "revision": 0, "seenUtteranceIDs": [], "lastEndedSessionID": ended_session},
            )
        return {
            "status": "ended" if ended_session else "idle",
            "endedSessionID": ended_session,
            "sessionID": None,
            "revision": revision,
            "availability": availability,
            "newUtterances": [],
            "partials": [],
        }

    session_changed = bool(prev_session and prev_session != session_id)
    if full or session_changed:
        seen_ids = set()

    new_utterances = [u for u in utterances if u.get("id") not in seen_ids]
    all_seen_ids = [u.get("id") for u in utterances if u.get("id")]

    if cursor_path:
        save_cursor(
            cursor_path,
            {
                "sessionID": session_id,
                "revision": revision,
                "seenUtteranceIDs": all_seen_ids,
            },
        )

    return {
        "status": "active",
        "sessionChanged": session_changed,
        "previousSessionID": prev_session if session_changed else None,
        "sessionID": session_id,
        "revision": revision,
        "availability": availability,
        "totalUtterances": len(utterances),
        "newUtterances": new_utterances,
        "partials": partials,
    }


def render_poll_text(result: dict[str, Any], include_partials: bool) -> str:
    st = result["status"]
    lines: list[str] = []
    if st == "unchanged":
        lines.append(f"UNCHANGED session={result['sessionID']} revision={result['revision']}")
        return "\n".join(lines)

    if st == "idle":
        reason = (result.get("availability") or {}).get("reason") or "No meeting is recording."
        lines.append(f"IDLE ({reason})")
        return "\n".join(lines)

    if st == "ended":
        lines.append(f"ENDED previous_session={result.get('endedSessionID')}")
        return "\n".join(lines)

    avail = result.get("availability") or {}
    avail_state = avail.get("state", "unknown")
    avail_note = f" ({avail.get('reason')})" if avail.get("reason") else ""
    header = (
        f"ACTIVE session={result['sessionID']} revision={result['revision']} "
        f"availability={avail_state}{avail_note} "
        f"new={len(result['newUtterances'])}/{result.get('totalUtterances', 0)}"
    )
    lines.append(header)
    if result.get("sessionChanged"):
        lines.append(f"NOTE: Switched from previous session {result.get('previousSessionID')}")
    for u in result["newUtterances"]:
        lines.append(format_utterance_line(u, partial=False))
    if include_partials:
        for p in result["partials"]:
            lines.append(format_utterance_line(p, partial=True))
    return "\n".join(lines)


def cmd_poll(args: argparse.Namespace, host: str, port: int) -> int:
    cursor_path = None if args.no_cursor else Path(args.cursor_file)
    result = poll_once(host, port, cursor_path, full=args.full, timeout=args.timeout)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(render_poll_text(result, include_partials=args.include_partials))
    return 0


def cmd_watch(args: argparse.Namespace, host: str, port: int) -> int:
    cursor_path = None if args.no_cursor else Path(args.cursor_file)
    deadline = time.monotonic() + args.duration if args.duration > 0 else None
    last_partials_key: str | None = None
    first = True

    while True:
        result = poll_once(host, port, cursor_path, full=(args.full and first), timeout=args.timeout)
        first = False
        st = result["status"]

        if st == "active":
            partials_key = json.dumps(result["partials"], sort_keys=True) if args.include_partials else ""
            has_new = bool(result["newUtterances"]) or (
                args.include_partials and partials_key != last_partials_key and bool(result["partials"])
            )
            if has_new or (result.get("availability") or {}).get("state") != "available":
                if args.json:
                    print(json.dumps(result), flush=True)
                else:
                    print(render_poll_text(result, include_partials=args.include_partials), flush=True)
                last_partials_key = partials_key
        elif st == "ended":
            if args.json:
                print(json.dumps(result), flush=True)
            else:
                print(render_poll_text(result, include_partials=False), flush=True)
            if args.stop_on_end:
                return 0
        elif st == "idle" and args.verbose_idle:
            if args.json:
                print(json.dumps(result), flush=True)
            else:
                print(render_poll_text(result, include_partials=False), flush=True)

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
        print(f"ERROR: HTTP {status}: {body.decode('utf-8', errors='replace')}", file=sys.stderr)
        return 1
    data = json.loads(body.decode("utf-8"))
    if args.json:
        print(json.dumps(data, indent=2))
        return 0
    items = data.get("items") or []
    if not items:
        print("No saved meetings found.")
        return 0
    for item in items:
        dur = format_timestamp(item.get("durationSeconds"))
        started = str(item.get("startedAt") or "")[:16].replace("T", " ")
        title = item.get("title") or "(untitled)"
        state = item.get("state") or ""
        print(f"{item.get('id')} | {started} | {dur} | {state} | {title}")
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
            items = json.loads(body.decode("utf-8")).get("items") or []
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
    # Fallback from markdown to text for builds prior to PR #1334.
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
        print(f"ERROR: HTTP {status}: {body.decode('utf-8', errors='replace')}", file=sys.stderr)
        return 1
    print(body.decode("utf-8", errors="replace"))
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
    p_poll.add_argument("--full", action="store_true", help="Return all utterances in the current session")
    p_poll.add_argument("--include-partials", action="store_true", help="Include in-progress partial captions")
    p_poll.add_argument("--json", action="store_true", help="Emit JSON output")

    p_watch = sub.add_parser("watch", help="Continuously poll live captions for a duration or until end")
    p_watch.add_argument("--interval", type=float, default=2.0, help="Seconds between polls (default: 2.0)")
    p_watch.add_argument("--duration", type=float, default=30.0, help="Seconds to watch (0 = unlimited)")
    p_watch.add_argument("--cursor-file", default=DEFAULT_CURSOR_FILE, help="Cursor file path")
    p_watch.add_argument("--no-cursor", action="store_true", help="Do not read or write a cursor file")
    p_watch.add_argument("--full", action="store_true", help="Include existing session utterances on first poll")
    p_watch.add_argument("--include-partials", action="store_true", help="Include in-progress partial captions")
    p_watch.add_argument("--stop-on-end", action="store_true", default=True, help="Exit when active meeting ends")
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
    except (ConnectionError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
