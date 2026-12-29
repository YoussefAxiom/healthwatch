# Status

| item | status | evidence |
| --- | --- | --- |
| HTTP checks with retry, timeout and body match | done | `healthwatch/`, config in `checks.example.json` |
| SQLite history and state-change webhook | done | every result recorded, one alert per transition |
| Prometheus `/metrics`, `/health`, `/status` | done | README lists the metric names |
| Tests and CI | done | `tests/`, `.github/workflows/ci.yml`, Dockerfile |
| Live use | done | it monitors shortlink-api on Render |

## Mastery

| level | state | evidence |
| --- | --- | --- |
| Uploaded | done | this repository |
| Explained | done | the README explains the retry rule, the alert-once rule and the metric set |
| Practiced | **not recorded** | the rule is that this level needs Youssef to have solved an exercise himself; nothing stored here is evidence of that |
| Mastered | **not recorded** | needs evidence beyond the level above, and the cell stays empty without it |
