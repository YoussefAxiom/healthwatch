"""healthwatch run|once - a monitor you can read from a terminal or Prometheus."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import metrics
from .alerts import AlertConfig, build_payload, send
from .checks import CheckResult, load_config, run_check
from .store import Store


class Monitor:
    """Holds the latest results and writes them to the store."""

    def __init__(self, config_path: str, db_path: str, alerts: AlertConfig | None = None) -> None:
        self.checks = load_config(config_path)
        self.store = Store(db_path)
        self.alerts = alerts or AlertConfig()
        self.latest: dict[str, CheckResult] = {}
        self.lock = threading.Lock()
        self.uptime: dict[str, tuple[int, int]] = {}
        # Monotonic per-process count: a real counter, unlike the 24h uptime window.
        self.processed: dict[str, int] = {}

    def run_once(self) -> list[CheckResult]:
        results: list[CheckResult] = []
        for check in self.checks:
            result = run_check(check)
            state = self.store.record(result)
            if state.changed:
                payload = build_payload(result, went_down=not result.ok, since=state.since)
                delivered = send(self.alerts, payload)
                print(
                    f"alert {'sent' if delivered else 'not sent (no webhook or delivery failed)'}: "
                    f"{payload['event']} {result.name}",
                    file=sys.stderr,
                )
            results.append(result)
        with self.lock:
            for result in results:
                self.latest[result.name] = result
                self.uptime[result.name] = self.store.uptime(result.name, time.time() - 86400)
                self.processed[result.name] = self.processed.get(result.name, 0) + 1
        return results

    def snapshot(self) -> list[CheckResult]:
        with self.lock:
            return list(self.latest.values())

    def uptime_snapshot(self) -> dict[str, tuple[int, int]]:
        with self.lock:
            return dict(self.uptime)

    def processed_snapshot(self) -> dict[str, int]:
        with self.lock:
            return dict(self.processed)


def make_handler(monitor: Monitor):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:  # keep the console readable
            return

        def _send(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            if self.path.startswith("/metrics"):
                body = metrics.render(monitor.snapshot(), monitor.uptime_snapshot(),
                                      monitor.processed_snapshot()).encode()
                self._send(200, body, metrics.CONTENT_TYPE)
                return
            if self.path.startswith("/ready"):
                # Readiness is about the work, so it is the endpoint that reports 503.
                results = monitor.snapshot()
                down = [r.name for r in results if not r.ok]
                ready = bool(results) and not down
                payload = {"ready": ready, "down": down, "checks": len(results)}
                self._send(200 if ready else 503, json.dumps(payload).encode(), "application/json")
                return
            if self.path.startswith("/status"):
                results = monitor.snapshot()
                down = [r.name for r in results if not r.ok]
                payload = {
                    "checks": [r.as_dict() for r in results],
                    "all_ok": bool(results) and not down,
                    "ready": bool(results) and not down,
                    "down": down,
                }
                self._send(200, json.dumps(payload, indent=2).encode(), "application/json")
                return
            if self.path.startswith("/health"):
                # Liveness only: the process is up and serving HTTP. It deliberately
                # does not look at the monitored sites, because a monitor that reports
                # itself unhealthy when a target is down gets restarted exactly when
                # its history and alerting matter most.
                self._send(200, b'{"status":"alive"}', "application/json")
                return
            self._send(404, b'{"detail":"not found"}', "application/json")

    return Handler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="healthwatch", description="Small uptime monitor.")
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("run", "once"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--config", required=True, help="JSON file with a 'checks' list")
        cmd.add_argument("--db", default="healthwatch.db", help="SQLite file for history")
        cmd.add_argument("--retention-days", type=int, default=30)
        cmd.add_argument("--webhook", default=None, help="POST state changes to this URL")
        if name == "run":
            cmd.add_argument("--interval", type=int, default=30, help="seconds between rounds")
            cmd.add_argument("--port", type=int, default=9090)
            cmd.add_argument("--host", default="0.0.0.0")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    alerts = AlertConfig(webhook_url=args.webhook)
    monitor = Monitor(args.config, args.db, alerts)
    monitor.store.purge(args.retention_days)

    if args.command == "once":
        results = monitor.run_once()
        print(json.dumps([r.as_dict() for r in results], indent=2))
        return 0 if all(r.ok for r in results) else 1

    def loop() -> None:
        while True:
            results = monitor.run_once()
            for result in results:
                state = "ok  " if result.ok else "DOWN"
                print(f"{time.strftime('%H:%M:%S')} {state} {result.name} "
                      f"{result.latency_ms:.0f}ms attempts={result.attempts}", flush=True)
            time.sleep(args.interval)

    threading.Thread(target=loop, daemon=True).start()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(monitor))
    print(f"healthwatch listening on http://{args.host}:{args.port} "
          f"(/health liveness, /ready readiness, /status detail, /metrics)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
