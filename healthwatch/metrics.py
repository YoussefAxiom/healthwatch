"""Prometheus text exposition, without the client library."""

from __future__ import annotations

from .checks import CheckResult

LABELS = ("name", "url")


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render(results: list[CheckResult], uptime: dict[str, tuple[int, int]],
           processed: dict[str, int] | None = None) -> str:
    """uptime maps name -> (successful checks, total checks) over the last 24 hours.

    Those two numbers are a window, so they are exported as gauges: a value that
    goes up and down cannot be a counter, and `rate()`/`increase()` over it would
    produce nonsense. The monotonic per-process count is exported separately as a
    real counter for anyone who wants rates.
    """
    processed = processed or {}
    lines: list[str] = [
        "# HELP healthwatch_up 1 when the last check passed, 0 otherwise",
        "# TYPE healthwatch_up gauge",
    ]
    for result in results:
        label = f'name="{_escape(result.name)}",url="{_escape(result.url)}"'
        lines.append(f"healthwatch_up{{{label}}} {1 if result.ok else 0}")

    lines += [
        "# HELP healthwatch_latency_milliseconds Latency of the last check",
        "# TYPE healthwatch_latency_milliseconds gauge",
    ]
    for result in results:
        label = f'name="{_escape(result.name)}",url="{_escape(result.url)}"'
        lines.append(f"healthwatch_latency_milliseconds{{{label}}} {result.latency_ms:.1f}")

    lines += [
        "# HELP healthwatch_checks_total Checks recorded in the last 24 hours (window, not a counter)",
        "# TYPE healthwatch_checks_total gauge",
        "# HELP healthwatch_checks_failed_total Failed checks in the last 24 hours (window, not a counter)",
        "# TYPE healthwatch_checks_failed_total gauge",
        "# HELP healthwatch_checks_processed_total Checks recorded since this process started",
        "# TYPE healthwatch_checks_processed_total counter",
    ]
    for result in results:
        label = f'name="{_escape(result.name)}"'
        ok, total = uptime.get(result.name, (0, 0))
        lines.append(f"healthwatch_checks_total{{{label}}} {total}")
        lines.append(f"healthwatch_checks_failed_total{{{label}}} {total - ok}")
        lines.append(f"healthwatch_checks_processed_total{{{label}}} {processed.get(result.name, 0)}")
    return "\n".join(lines) + "\n"


CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
