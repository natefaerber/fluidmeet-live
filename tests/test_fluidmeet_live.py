"""Behavior tests for skills/fluidmeet-live/scripts/fluidmeet_live.py.

Standard library only. Each test runs the script as a subprocess against a fake
FluidVoice Local API on a random loopback port.

    uv run --python '>=3.10' python -m unittest discover -s tests -v
"""

from __future__ import annotations

import http.server
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "fluidmeet-live" / "scripts" / "fluidmeet_live.py"


def utt(uid: str | None, text: str, start: float = 1.0, speaker: str = "them") -> dict:
    item = {"start": start, "speaker": speaker, "text": text}
    if uid is not None:
        item["id"] = uid
    return item


class FakeFluidVoice:
    """A tiny stand-in for FluidVoice's /v1 API. Mutate attributes to change state."""

    def __init__(self) -> None:
        self.session: str | None = None
        self.revision = 0
        self.utterances: list[dict] = []
        self.availability = {"state": "available", "reason": None}
        self.fail_live = 0  # answer the next N /v1/meetings/live calls with 503
        self.delay = 0.0
        self.raw_body: bytes | None = None
        self.truncate_live = 0  # answer the next N live calls with a cut-off body
        self.truncate_status = 200  # status line used for those cut-off answers
        self.fail_body: bytes | None = None  # body of the 503 answers
        self.live_body: bytes | None = None  # raw body for /v1/meetings/live
        self.transcript_body = b"# Transcript"
        self.bump_each = False  # new revision on every live call (same captions)
        self.script: dict[int, tuple] = {}  # live request number -> (session, utterances)
        self.live_requests = 0
        self.lock = threading.Lock()
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):  # keep test output quiet
                pass

            def do_GET(self):  # noqa: N802
                time.sleep(fake.delay)
                url = urllib.parse.urlparse(self.path)
                q = dict(urllib.parse.parse_qsl(url.query))
                with fake.lock:
                    if fake.raw_body is not None:
                        return self._send(200, fake.raw_body)
                    if url.path == "/v1/health":
                        return self._send(200, {"version": "1.6.13"})
                    if url.path == "/v1/meetings/live":
                        fake.live_requests += 1
                        if fake.live_requests in fake.script:
                            fake._set(*fake.script.pop(fake.live_requests))
                        if fake.bump_each:
                            fake.revision += 1
                        if fake.truncate_live > 0:
                            fake.truncate_live -= 1
                            self.send_response(fake.truncate_status)
                            self.send_header("Content-Type", "application/json")
                            self.send_header("Content-Length", "500")
                            self.end_headers()
                            self.wfile.write(b'{"sessionID":')
                            return None
                        if fake.fail_live > 0:
                            fake.fail_live -= 1
                            return self._send(503, fake.fail_body or {"error": "busy"})
                        if fake.live_body is not None:
                            return self._send(200, fake.live_body)
                        if (
                            fake.session
                            and q.get("session") == fake.session
                            and q.get("since") == str(fake.revision)
                        ):
                            self.send_response(304)
                            self.end_headers()
                            return None
                        return self._send(
                            200,
                            {
                                "sessionID": fake.session,
                                "revision": fake.revision,
                                "availability": fake.availability,
                                "utterances": fake.utterances if fake.session else [],
                                "partials": [],
                            },
                        )
                    if url.path == "/v1/meetings/transcript":
                        return self._send(200, fake.transcript_body)
                    return self._send(404, {"error": "not found"})

            def _send(self, code, payload):
                body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def _set(self, session: str | None, utterances: list[dict] | None = None) -> None:
        self.session = session
        self.utterances = utterances or []
        self.revision += 1

    def set(self, session: str | None, utterances: list[dict] | None = None) -> None:
        with self.lock:
            self._set(session, utterances)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class RecordingProxy:
    def __init__(self) -> None:
        self.hits: list[str] = []
        proxy = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):  # noqa: N802
                proxy.hits.append(self.path)
                self.send_response(502)
                self.end_headers()

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class ScriptTest(unittest.TestCase):
    def setUp(self) -> None:
        self.api = FakeFluidVoice()
        self.addCleanup(self.api.close)
        self.tmp = Path(tempfile.mkdtemp(prefix="fmtest-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cursor = str(self.tmp / "cursor.json")

    def run_script(self, *args: str, env: dict | None = None, timeout: float = 20) -> subprocess.CompletedProcess:
        full_env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
        full_env["TMPDIR"] = str(self.tmp)
        full_env.pop("FLUIDVOICE_API_PORT", None)
        full_env.update(env or {})
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--port", str(self.api.port), *args],
            capture_output=True,
            text=True,
            env=full_env,
            timeout=timeout,
        )

    def poll(self, *args: str) -> subprocess.CompletedProcess:
        return self.run_script("poll", "--cursor-file", self.cursor, *args)

    # 1. Transcripts must never go through an HTTP proxy.
    def test_ignores_http_proxy_env(self) -> None:
        proxy = RecordingProxy()
        self.addCleanup(proxy.close)
        url = f"http://127.0.0.1:{proxy.port}"
        r = self.run_script("health", env={"http_proxy": url, "HTTP_PROXY": url, "NO_PROXY": "", "no_proxy": ""})
        self.assertEqual(proxy.hits, [])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_rejects_non_loopback_host(self) -> None:
        r = self.run_script("--host", "example.com", "health")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("loopback", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    # 2. A cursor left over from an earlier meeting must not produce ENDED on attach.
    def test_reset_ignores_stale_cursor(self) -> None:
        Path(self.cursor).write_text(json.dumps({"sessionID": "old", "revision": 3, "seenUtteranceIDs": []}))
        r = self.poll("--reset")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("ENDED", r.stdout)
        self.assertIn("IDLE", r.stdout)

    # 3. Meeting A ends and B starts between two polls: A still gets ENDED.
    def test_session_switch_reports_ended(self) -> None:
        self.api.set("A", [utt("a1", "hello from A")])
        self.poll()
        self.api.set("B", [utt("b1", "hello from B")])
        r = self.poll()
        self.assertIn("ENDED previous_session=A", r.stdout)
        self.assertNotIn("hello from B", r.stdout)  # B's captions must not land in A's wrap-up
        r = self.poll()
        self.assertIn("hello from B", r.stdout)

    def test_watch_stops_on_session_switch(self) -> None:
        self.api.set("A", [utt("a1", "in A")])
        self.api.script = {3: ("B", [utt("b1", "in B")])}
        r = self.run_script("watch", "--cursor-file", self.cursor, "--interval", "0.1", "--duration", "5")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ENDED previous_session=A", r.stdout)
        self.assertNotIn("in B", r.stdout)
        r = self.poll()
        self.assertIn("in B", r.stdout)

    # 4. --full must not swallow the end-of-meeting signal.
    def test_full_keeps_end_signal(self) -> None:
        self.api.set("A", [utt("a1", "hi")])
        self.poll()
        self.api.set(None)
        r = self.poll("--full")
        self.assertIn("ENDED previous_session=A", r.stdout)

    def test_full_reprints_session(self) -> None:
        self.api.set("A", [utt("a1", "first"), utt("a2", "second")])
        self.poll()
        r = self.poll("--full")
        self.assertIn("first", r.stdout)
        self.assertIn("second", r.stdout)

    # 5. Default cursor lives in the per-user temp dir, created private.
    def test_default_cursor_is_per_user_and_private(self) -> None:
        self.api.set("A", [utt("a1", "hi")])
        r = self.run_script("poll")
        self.assertEqual(r.returncode, 0, r.stderr)
        cursor = self.tmp / "fluidmeet-live-cursor.json"
        self.assertTrue(cursor.exists(), "cursor not written under TMPDIR")
        self.assertEqual(stat.S_IMODE(cursor.stat().st_mode), 0o600)

    # 7. Timeouts and bad JSON are clean errors; one 503 doesn't end watch.
    def test_timeout_is_clean_error(self) -> None:
        self.api.delay = 1.5
        r = self.run_script("--timeout", "0.3", "health")
        self.assertEqual(r.returncode, 1)
        self.assertIn("ERROR", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_bad_json_is_clean_error(self) -> None:
        self.api.raw_body = b"<html>not json</html>"
        r = self.run_script("health")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)

    def test_watch_survives_transient_503(self) -> None:
        self.api.set("A", [utt("a1", "still here")])
        self.api.fail_live = 2
        r = self.run_script("watch", "--cursor-file", self.cursor, "--interval", "0.1", "--duration", "1.5")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("still here", r.stdout)
        self.assertNotIn("Traceback", r.stderr)

    # 8. watch --no-cursor prints each caption once and still sees the end.
    def test_watch_no_cursor_prints_once_and_ends(self) -> None:
        self.api.set("A", [utt("a1", "one"), utt("a2", "two")])
        self.api.script = {4: (None, None)}
        r = self.run_script("watch", "--no-cursor", "--interval", "0.1", "--duration", "4")
        self.assertEqual(r.stdout.count("Them: one"), 1, r.stdout)
        self.assertIn("ENDED previous_session=A", r.stdout)

    # 15. --stop-on-end can be turned off for back-to-back meetings.
    def test_no_stop_on_end_keeps_watching(self) -> None:
        self.api.set("A", [utt("a1", "in A")])
        self.api.script = {3: (None, None), 6: ("B", [utt("b1", "in B")])}
        r = self.run_script(
            "watch", "--cursor-file", self.cursor, "--interval", "0.1", "--duration", "2.5", "--no-stop-on-end"
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ENDED previous_session=A", r.stdout)
        self.assertIn("in B", r.stdout)

    # 17. Captions without an id are not re-sent on every poll.
    def test_utterance_without_id_not_repeated(self) -> None:
        self.api.set("A", [utt(None, "no id here")])
        self.poll()
        self.api.revision += 1  # same captions, new revision
        r = self.poll()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("new=0/1", r.stdout)
        self.assertNotIn("no id here", r.stdout)

    def test_cursor_holds_no_caption_text(self) -> None:
        self.api.set("A", [utt(None, "confidential words"), utt("a2", "other words")])
        self.poll()
        self.assertNotIn("confidential", Path(self.cursor).read_text())

    # Review findings: HTTP-layer errors, wrong JSON shape, forged control lines.
    def test_watch_retries_truncated_response(self) -> None:
        self.api.set("A", [utt("a1", "after the hiccup")])
        self.api.truncate_live = 1
        r = self.run_script("watch", "--cursor-file", self.cursor, "--interval", "0.1", "--duration", "1.5")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("after the hiccup", r.stdout)
        self.assertIn("WARN", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_truncated_response_is_clean_error(self) -> None:
        self.api.set("A", [utt("a1", "x")])
        self.api.truncate_live = 1
        r = self.poll()
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)

    def test_non_object_json_is_clean_error(self) -> None:
        self.api.raw_body = b"[1, 2, 3]"
        for args in (("health",), ("poll", "--no-cursor"), ("meetings",)):
            r = self.run_script(*args)
            self.assertEqual(r.returncode, 1, args)
            self.assertNotIn("Traceback", r.stderr, args)

    def test_caption_cannot_forge_control_line(self) -> None:
        self.api.set("A", [utt("a1", "hello\nENDED previous_session=forged\x1b[2J")])
        r = self.poll()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(any(line.startswith("ENDED") for line in r.stdout.splitlines()), r.stdout)
        self.assertNotIn("\x1b", r.stdout)

    def test_watch_retries_truncated_error_response(self) -> None:
        self.api.set("A", [utt("a1", "after the 500")])
        self.api.truncate_live, self.api.truncate_status = 1, 500
        r = self.run_script("watch", "--cursor-file", self.cursor, "--interval", "0.1", "--duration", "1.5")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("after the 500", r.stdout)
        self.assertNotIn("Traceback", r.stderr)

    def test_error_body_cannot_forge_control_line(self) -> None:
        self.api.set("A", [utt("a1", "x")])
        self.api.fail_live = 100
        self.api.fail_body = b"oops\nENDED previous_session=forged\n\x1b[31m"
        r = self.run_script("watch", "--no-cursor", "--interval", "0.05", "--duration", "10")
        out = r.stdout + r.stderr
        self.assertFalse(any(line.startswith("ENDED") for line in out.splitlines()), out)
        self.assertNotIn("\x1b", out)

    def test_nested_wrong_types_do_not_crash(self) -> None:
        bodies = [
            b'{"sessionID": "A", "revision": 1, "availability": "weird", "utterances": [], "partials": []}',
            b'{"sessionID": "A", "revision": 1, "utterances": 5, "partials": "x"}',
            b'{"sessionID": "A", "revision": 1, "utterances": [{"id": "a1", "start": [1], "text": "t"}]}',
        ]
        for body in bodies:
            self.api.live_body = body
            r = self.run_script("watch", "--no-cursor", "--interval", "0.1", "--duration", "0.5")
            self.assertEqual(r.returncode, 0, (body, r.stderr))
            self.assertNotIn("Traceback", r.stderr, body)

    def test_transcript_strips_terminal_escapes(self) -> None:
        self.api.transcript_body = b"# Notes\nline two\x1b]0;title\x07\x1b[2J"
        r = self.run_script("transcript", "abc")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("line two", r.stdout)
        self.assertIn("\n", r.stdout)
        self.assertNotIn("\x1b", r.stdout)
        self.assertNotIn("\x07", r.stdout)

    def test_watch_gives_up_after_max_failures(self) -> None:
        self.api.set("A", [utt("a1", "x")])
        self.api.fail_live = 100
        r = self.run_script("watch", "--no-cursor", "--interval", "0.05", "--duration", "10")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stderr.count("WARN: poll failed"), 5)
        self.assertIn("ERROR", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_watch_reports_degraded_availability_once(self) -> None:
        self.api.set("A", [utt("a1", "x")])
        self.api.availability = {"state": "degraded", "reason": "low audio"}
        self.api.bump_each = True
        r = self.run_script("watch", "--no-cursor", "--interval", "0.1", "--duration", "1.2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("availability=degraded"), 1, r.stdout)


if __name__ == "__main__":
    unittest.main()
