"""Run one HTTP check and turn the result into a verdict."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

ALLOWED_SCHEMES = {"http", "https"}


def checked_url(value: str, field: str = "url") -> str:
    """Only http(s): urllib would happily open file:// and report a local file as up."""
    parsed = urlparse(value)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES or not parsed.netloc:
        raise ValueError(f"{field} must be an http:// or https:// address")
    return value


@dataclass(frozen=True)
class CheckConfig:
    name: str
    url: str
    method: str = "GET"
    expect_status: int = 200
    expect_body: str | None = None
    timeout_seconds: float = 5.0
    retries: int = 2
    retry_delay_seconds: float = 0.5

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CheckConfig":
        if "name" not in data or "url" not in data:
            raise ValueError("each check needs a name and a url")
        return cls(
            name=str(data["name"]),
            url=checked_url(str(data["url"])),
            method=str(data.get("method", "GET")).upper(),
            expect_status=int(data.get("expect_status", 200)),
            expect_body=data.get("expect_body"),
            timeout_seconds=float(data.get("timeout_seconds", 5.0)),
            retries=int(data.get("retries", 2)),
            retry_delay_seconds=float(data.get("retry_delay_seconds", 0.5)),
        )


@dataclass
class CheckResult:
    name: str
    url: str
    ok: bool
    status_code: int | None
    latency_ms: float
    attempts: int
    error: str | None = None
    checked_at: float = field(default_factory=time.time)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "url": self.url,
            "ok": self.ok,
            "status_code": self.status_code,
            "latency_ms": round(self.latency_ms, 1),
            "attempts": self.attempts,
            "error": self.error,
            "checked_at": self.checked_at,
        }


def _probe(config: CheckConfig) -> tuple[bool, int | None, str | None, float]:
    """One HTTP attempt. Returns (ok, status, error, latency_ms)."""
    started = time.perf_counter()
    request = urllib.request.Request(config.url, method=config.method)
    try:
        with urllib.request.urlopen(request, timeout=config.timeout_seconds) as response:
            status = response.status
            body = response.read(65536).decode("utf-8", "replace") if config.expect_body else ""
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = ""
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return False, None, str(getattr(exc, "reason", exc))[:200], (time.perf_counter() - started) * 1000
    latency_ms = (time.perf_counter() - started) * 1000

    if status != config.expect_status:
        return False, status, f"expected status {config.expect_status}, got {status}", latency_ms
    if config.expect_body and config.expect_body not in body:
        return False, status, f"body does not contain {config.expect_body!r}", latency_ms
    return True, status, None, latency_ms


def run_check(config: CheckConfig) -> CheckResult:
    """Probe with retries; a check is only down after every attempt fails."""
    attempts = 0
    last_error: str | None = None
    last_status: int | None = None
    latency = 0.0
    for attempt in range(config.retries + 1):
        attempts = attempt + 1
        ok, status, error, latency = _probe(config)
        last_status, last_error = status, error
        if ok:
            return CheckResult(config.name, config.url, True, status, latency, attempts)
        if attempt < config.retries:
            time.sleep(config.retry_delay_seconds)
    return CheckResult(config.name, config.url, False, last_status, latency, attempts, last_error)


def load_config(path: str) -> list[CheckConfig]:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    checks = data.get("checks") if isinstance(data, dict) else data
    if not isinstance(checks, list) or not checks:
        raise ValueError("config must contain a non-empty 'checks' list")
    return [CheckConfig.from_dict(item) for item in checks]
