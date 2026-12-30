"""Webhook alerts on state changes, with one retry and no secrets in the log."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from .checks import CheckResult, checked_url


@dataclass(frozen=True)
class AlertConfig:
    webhook_url: str | None = None
    timeout_seconds: float = 5.0
    retries: int = 1

    @classmethod
    def from_dict(cls, data: dict | None) -> "AlertConfig":
        data = data or {}
        hook = data.get("webhook_url")
        return cls(
            webhook_url=checked_url(str(hook), "webhook_url") if hook else None,
            timeout_seconds=float(data.get("timeout_seconds", 5.0)),
            retries=int(data.get("retries", 1)),
        )


def build_payload(result: CheckResult, went_down: bool, since: float) -> dict:
    return {
        "event": "down" if went_down else "recovered",
        "check": result.name,
        "url": result.url,
        "status_code": result.status_code,
        "latency_ms": round(result.latency_ms, 1),
        "attempts": result.attempts,
        "error": result.error,
        "state_since": since,
    }


def send(config: AlertConfig, payload: dict) -> bool:
    """POST the payload. Returns False when every attempt failed."""
    if not config.webhook_url:
        return False
    body = json.dumps(payload).encode("utf-8")
    for attempt in range(config.retries + 1):
        request = urllib.request.Request(
            config.webhook_url,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", "User-Agent": "healthwatch/1.0"},
        )
        try:
            with urllib.request.urlopen(request, timeout=config.timeout_seconds) as response:
                if 200 <= response.status < 300:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            continue
    return False
