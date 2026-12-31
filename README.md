# healthwatch

**A small uptime monitor you can actually read.**

It probes a list of HTTP endpoints on an interval, records every result in SQLite, exposes the current state as Prometheus metrics, and posts a webhook exactly once when a check goes down and once when it comes back.

Python 3.10+, standard library only, one process, one SQLite file.

[![ci](https://github.com/YoussefAxiom/healthwatch/actions/workflows/ci.yml/badge.svg)](https://github.com/YoussefAxiom/healthwatch/actions/workflows/ci.yml)

## What it does

- **Checks** an endpoint for an expected status code and, optionally, a substring in the body, with a timeout and a retry count. A check is only down after every attempt fails.
- **Records** every result (status, latency, attempts, error) in SQLite, so "was it down last night?" has an answer instead of a memory.
- **Alerts once per state change.** A check that stays down for an hour sends one webhook, not sixty. The payload says `down` or `recovered`, with the status, latency, attempts and the error.
- **Exposes Prometheus metrics** at `/metrics` (`healthwatch_up`, `healthwatch_latency_milliseconds`, `healthwatch_checks_total`, `healthwatch_checks_failed_total`, `healthwatch_checks_processed_total`) with correct `# HELP`/`# TYPE` lines and escaped labels. The two 24-hour totals are **gauges** because a rolling window goes up and down; the monotonic per-process count is the counter.
- **Separates liveness from readiness.** `/health` answers `200` as long as the process is serving, so the container's healthcheck never fails because a *monitored site* is down. `/ready` answers `503` with the list of down checks, `/status` returns the full per-check report, and `/metrics` carries the same numbers to Prometheus.

## Run it

```bash
python -m pip install -e .
cp checks.example.json checks.json     # edit the endpoints
healthwatch once --config checks.json --db healthwatch.db      # one round, exit 1 if anything is down
healthwatch run  --config checks.json --db /data/healthwatch.db --interval 30 --port 9090
```

Docker:

```bash
docker build -t healthwatch .
docker run -p 9090:9090 -v "$PWD/checks.json:/app/checks.json:ro" -v hw:/data healthwatch
```

## Config

## Live instance

<https://healthwatch-bc18.onrender.com> - Python web service on Render's free plan, Oregon, started with `run --interval 60`. It monitors five endpoints: shortlink-api, mongo-catalog, shopdesk-api, ticket-triage-api and my GitHub profile. Checked on 31 Dec 2026:

```
$ curl -s https://healthwatch-bc18.onrender.com/health
{"status":"ok"}
$ curl -s https://healthwatch-bc18.onrender.com/metrics | head -4
# HELP healthwatch_up 1 when the last check passed, 0 otherwise
# TYPE healthwatch_up gauge
healthwatch_up{name="shortlink-api",url="https://shortlink-api-hv4c.onrender.com/health"} 1
healthwatch_up{name="mongo-catalog",url="https://mongo-catalog.onrender.com/health"} 1
```

`/status` shows the latest result per check.

What it does not do, on this instance: the SQLite history lives in `/tmp` on an ephemeral disk, so
history resets on every redeploy or wake. A free instance also sleeps after about 15 minutes without
traffic, and while it sleeps nothing is checked - every service behind it sleeps too. That is why the
chain is kept awake from outside: this instance probes the five endpoints above every 60 seconds, and
the scheduled job in `.github/workflows/keepalive.yml` pings `/health` here every 5 minutes.

That job is a ping, not monitoring, and it is temporary: GitHub delays scheduled runs under load
(usually minutes, sometimes more), disables schedules after 60 days without repository activity, and
a failed ping only leaves a warning on the run. A dedicated uptime monitor with real alerts will
replace it. If healthwatch itself is asleep, redeploy it to bring the chain back.

```json
{
  "checks": [
    {
      "name": "shortlink-api",
      "url": "https://shortlink-api-hv4c.onrender.com/health",
      "expect_status": 200,
      "expect_body": "\"status\":\"ok\"",
      "timeout_seconds": 10,
      "retries": 2,
      "retry_delay_seconds": 0.5
    }
  ]
}
```

Only `name` and `url` are required.

## A real run

`healthwatch once` against the two endpoints in `checks.example.json` (the deployed shortener and my GitHub profile):

```
$ healthwatch once --config checks.example.json --db /tmp/hw.db
[
  {
    "name": "shortlink-api",
    "url": "https://shortlink-api-hv4c.onrender.com/health",
    "ok": true,
    "status_code": 200,
    "latency_ms": 193.0,
    "attempts": 1,
    "error": null
  },
  {
    "name": "github",
    "url": "https://github.com/YoussefAxiom",
    "ok": true,
    "status_code": 200,
    "latency_ms": 499.7,
    "attempts": 1,
    "error": null
  }
]
$ echo $?
0
```

The Prometheus output for a check that is down looks like this:

```
# HELP healthwatch_up 1 when the last check passed, 0 otherwise
# TYPE healthwatch_up gauge
healthwatch_up{name="api",url="http://x/health"} 0
# HELP healthwatch_latency_milliseconds Latency of the last check
# TYPE healthwatch_latency_milliseconds gauge
healthwatch_latency_milliseconds{name="api",url="http://x/health"} 12.5
# HELP healthwatch_checks_total Checks recorded in the last 24 hours (window, not a counter)
# TYPE healthwatch_checks_total gauge
healthwatch_checks_total{name="api"} 10
# HELP healthwatch_checks_failed_total Failed checks in the last 24 hours (window, not a counter)
# TYPE healthwatch_checks_failed_total gauge
healthwatch_checks_failed_total{name="api"} 1
# HELP healthwatch_checks_processed_total Checks recorded since this process started
# TYPE healthwatch_checks_processed_total counter
healthwatch_checks_processed_total{name="api"} 10
```

`rate()` and `increase()` only work on the last one. The 24-hour totals move in both directions by
design, so they are exported as gauges; a counter that decreases would make every rate calculation on
a dashboard lie.

## Design notes

- **One alert per transition, not per check.** The store compares the new verdict with the previous one for that check; `changed` is true only on an actual flip. The alert payload carries `state_since` so the receiver knows how long the state has held.
- **Retries before declaring down.** A single timeout is usually a network hiccup; the default is two retries with a short delay, and the reported `attempts` makes the difference visible.
- **Latency measured with `time.perf_counter()`**, not wall-clock time, so a clock adjustment does not produce a negative latency.
- **No secrets in the log.** Webhook failures print one line saying delivery failed, never the URL's query string or a token.
- **Retention.** `--retention-days` (default 30) deletes old rows at startup.
- **The container runs as uid 10001** and keeps its database on a volume at `/data`.

## Tests

```bash
python -m unittest discover -s tests -v    # 19 tests
```

Every test runs against a throwaway local HTTP server: healthy endpoint, wrong status, missing body substring, retry counting, unreachable host, state transitions (first result is not a "change", a repeat is not either), uptime maths, retention purge, Prometheus format, metric types and label escaping, liveness staying `200` while a monitored site is down, readiness flipping to `503` (before the first round too), alert payload shape, a webhook actually receiving the POST, the CLI exit codes, and a target or webhook that is not an http(s) address being refused before anything is opened. CI runs the suite on Python 3.10 and 3.12, then builds the Docker image and waits for `/metrics` to answer.

## License

MIT

---

## بالعربي

**مراقب تشغيل صغير وواضح.**

بيفحص قائمة روابط HTTP كل فترة، بيسجّل كل نتيجة في SQLite، بيطلع الحالة الحالية كـPrometheus metrics، وبيبعت webhook مرة واحدة بس لما الفحص يقع ومرة لما يرجع.

**المميزات**

- فحص الحالة المتوقعة + نص مطلوب في الـbody، مع timeout وعدد محاولات — والفحص ميتحسبش "واقع" غير لما كل المحاولات تفشل.
- تنبيه واحد لكل تغيّر حالة (مش كل فحص)، والـpayload فيه الحالة والزمن والمحاولات والخطأ.
- مقاييس Prometheus جاهزة (`healthwatch_up`, `healthwatch_latency_milliseconds`, `healthwatch_checks_total`, `healthwatch_checks_failed_total`, `healthwatch_checks_processed_total`) بأسطر TYPE/HELP صحيحة وتغطية للـlabels. العدّادات ذات نافذة ٢٤ ساعة معرّفة **gauge** (نافذة متحركة بتزيد وتنقص، فمش counter)، والعدّاد الحقيقي هو `healthwatch_checks_processed_total`.
- **liveness منفصل عن readiness:** `/health` بيرجع 200 طول ما العملية شغالة (فالـHEALTHCHECK مش هيفشل لمجرد إن موقع مراقب واقع)، و`/ready` بيرجع 503 مع قائمة المواقع الواقعة، و`/status` تقرير كامل، و`/metrics` نفس الأرقام لـPrometheus.
- صورة Docker بحساب غير root، وسياسة احتفاظ (`--retention-days`) بتحذف القديم عند التشغيل.

**التشغيل**

```bash
python -m pip install -e .
healthwatch once --config checks.json --db healthwatch.db
healthwatch run  --config checks.json --db /data/healthwatch.db --interval 30 --port 9090
```

**مثال حقيقي:** على الـAPI المنشور وبروفايل GitHub — الاتنين `ok: true`، الأول 193ms والتاني 500ms، والكود الخارج `0`.

**الاختبارات:** ١٥ اختبار كلهم على سيرفر محلي مؤقت (مفيش إنترنت): حالات النجاح والفشل، الـretries، الانتقالات، حساب الـuptime، صيغة Prometheus، والـwebhook بيستقبل فعليًا.

## License

MIT

## Interview question

**The monitor alerts once per state change, not on every failed check. What does that buy you, and what does it cost?**

It buys an alert stream a human will still read: a check down for an hour sends one webhook instead of sixty. The cost is that nobody is reminded while something stays down, and a single lost webhook is lost - so a real deployment needs a repeat or escalation rule on top, which this project deliberately does not have.
