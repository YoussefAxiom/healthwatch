"""Tests against a local HTTP server: no network, no real endpoints."""

from __future__ import annotations

import io
import json
import threading
import time
import unittest
import urllib.request
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from healthwatch.alerts import AlertConfig, build_payload, send
from healthwatch.checks import CheckConfig, run_check
from healthwatch.cli import Monitor, main as cli_main
from healthwatch.metrics import render
from healthwatch.store import Store


class _Handler(BaseHTTPRequestHandler):
    status = 200
    body = b"ok"
    delay = 0.0

    def log_message(self, fmt, *args):
        return

    def do_GET(self):  # noqa: N802
        if _Handler.delay:
            time.sleep(_Handler.delay)
        if self.path == "/slow":
            time.sleep(2)
        self.send_response(_Handler.status)
        self.send_header("Content-Length", str(len(_Handler.body)))
        self.end_headers()
        self.wfile.write(_Handler.body)


class ServerFixture:
    def __enter__(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"


class CheckTests(unittest.TestCase):
    def test_healthy_endpoint_passes(self):
        with ServerFixture() as srv:
            _Handler.status, _Handler.body = 200, b"ok"
            result = run_check(CheckConfig(name="ok", url=srv.base + "/", retries=0))
        self.assertTrue(result.ok)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.attempts, 1)

    def test_wrong_status_fails(self):
        with ServerFixture() as srv:
            _Handler.status = 500
            result = run_check(CheckConfig(name="bad", url=srv.base + "/", retries=0))
        self.assertFalse(result.ok)
        self.assertIn("expected status 200", result.error or "")

    def test_body_substring_is_checked(self):
        with ServerFixture() as srv:
            _Handler.status, _Handler.body = 200, b"unhealthy"
            result = run_check(CheckConfig(name="body", url=srv.base + "/", expect_body="ok", retries=0))
        self.assertFalse(result.ok)
        self.assertIn("body does not contain", result.error or "")

    def test_retries_are_counted(self):
        with ServerFixture() as srv:
            _Handler.status = 503
            result = run_check(CheckConfig(name="retry", url=srv.base + "/", retries=2,
                                           retry_delay_seconds=0))
        self.assertFalse(result.ok)
        self.assertEqual(result.attempts, 3)

    def test_unreachable_host_fails_without_raising(self):
        result = run_check(CheckConfig(name="dead", url="http://127.0.0.1:9/", retries=0,
                                       timeout_seconds=1))
        self.assertFalse(result.ok)
        self.assertIsNone(result.status_code)


class TargetSchemeTests(unittest.TestCase):
    """A check target must be a network address, never a local file."""

    def test_file_url_is_refused(self):
        with self.assertRaises(ValueError):
            CheckConfig.from_dict({"name": "local", "url": "file:///etc/passwd"})

    def test_scheme_without_host_is_refused(self):
        with self.assertRaises(ValueError):
            CheckConfig.from_dict({"name": "nohost", "url": "https://"})

    def test_http_and_https_are_accepted(self):
        self.assertEqual(CheckConfig.from_dict({"name": "a", "url": "http://127.0.0.1:9/x"}).url,
                         "http://127.0.0.1:9/x")
        self.assertEqual(CheckConfig.from_dict({"name": "b", "url": "https://example.com"}).url,
                         "https://example.com")

    def test_webhook_url_is_held_to_the_same_rule(self):
        with self.assertRaises(ValueError):
            AlertConfig.from_dict({"webhook_url": "file:///tmp/hook"})


class StoreTests(unittest.TestCase):
    def test_state_change_is_detected_once(self):
        store = Store(":memory:")
        from healthwatch.checks import CheckResult

        first = store.record(CheckResult("a", "http://x", True, 200, 5.0, 1))
        self.assertFalse(first.changed)  # nothing to compare against yet
        second = store.record(CheckResult("a", "http://x", False, 500, 5.0, 3, "boom"))
        self.assertTrue(second.changed)
        third = store.record(CheckResult("a", "http://x", False, 500, 5.0, 3, "boom"))
        self.assertFalse(third.changed)

    def test_uptime_counts(self):
        store = Store(":memory:")
        from healthwatch.checks import CheckResult

        for ok in (True, True, False, True):
            store.record(CheckResult("a", "http://x", ok, 200 if ok else 500, 1.0, 1))
        good, total = store.uptime("a", 0)
        self.assertEqual((good, total), (3, 4))

    def test_purge_removes_old_rows(self):
        store = Store(":memory:")
        from healthwatch.checks import CheckResult

        old = CheckResult("a", "http://x", True, 200, 1.0, 1, checked_at=time.time() - 40 * 86400)
        store.record(old)
        self.assertEqual(store.purge(30), 1)


class MetricsTests(unittest.TestCase):
    def test_prometheus_output_has_types_and_labels(self):
        from healthwatch.checks import CheckResult

        result = CheckResult("api", "http://x/health", True, 200, 12.5, 1)
        text = render([result], {"api": (9, 10)})
        self.assertIn("# TYPE healthwatch_up gauge", text)
        self.assertIn('healthwatch_up{name="api",url="http://x/health"} 1', text)
        self.assertIn('healthwatch_checks_total{name="api"} 10', text)
        self.assertIn('healthwatch_checks_failed_total{name="api"} 1', text)

    def test_labels_are_escaped(self):
        from healthwatch.checks import CheckResult

        text = render([CheckResult('we"ird', "http://x", False, None, 1.0, 1)], {})
        self.assertIn('name="we\\"ird"', text)


class AlertTests(unittest.TestCase):
    def test_payload_shape(self):
        from healthwatch.checks import CheckResult

        payload = build_payload(CheckResult("api", "http://x", False, 500, 10.0, 3, "boom"), True, 123.0)
        self.assertEqual(payload["event"], "down")
        self.assertEqual(payload["check"], "api")
        self.assertEqual(payload["status_code"], 500)

    def test_webhook_receives_the_payload(self):
        received = {}

        class Hook(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_POST(self):  # noqa: N802
                length = int(self.headers["Content-Length"])
                received["body"] = json.loads(self.rfile.read(length))
                self.send_response(204)
                self.end_headers()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Hook)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/hook"
            ok = send(AlertConfig(webhook_url=url), {"event": "recovered", "check": "api"})
        finally:
            server.shutdown()
            server.server_close()
        self.assertTrue(ok)
        self.assertEqual(received["body"]["event"], "recovered")

    def test_no_webhook_is_not_an_error(self):
        self.assertFalse(send(AlertConfig(webhook_url=None), {"event": "down"}))


class CliTests(unittest.TestCase):
    def test_once_exits_zero_when_everything_is_up(self):
        with ServerFixture() as srv:
            _Handler.status = 200
            config = {"checks": [{"name": "ok", "url": srv.base + "/", "retries": 0}]}
            path = "/tmp/hw-test-config.json"
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(config, handle)
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = cli_main(["once", "--config", path, "--db", ":memory:"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(buffer.getvalue())[0]["ok"])

    def test_once_exits_one_when_a_check_is_down(self):
        with ServerFixture() as srv:
            _Handler.status = 500
            path = "/tmp/hw-test-config-down.json"
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"checks": [{"name": "bad", "url": srv.base + "/", "retries": 0}]}, handle)
            with redirect_stdout(io.StringIO()):
                code = cli_main(["once", "--config", path, "--db", ":memory:"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
