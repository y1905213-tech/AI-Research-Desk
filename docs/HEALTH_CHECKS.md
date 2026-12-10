# Health checks and operational probes

The FastAPI service exposes separate probes so a process restart is not confused with a database outage.

| Endpoint | Purpose | Database required | Failure action |
| --- | --- | --- | --- |
| `/api/v1/health/live` | Process liveness | No | Restart the container if it fails repeatedly. |
| `/api/v1/health/ready` | Traffic readiness | Yes | Remove the instance from traffic; investigate PostgreSQL/network/migrations. |
| `/api/v1/health` | Backward-compatible deep health | Yes | Treat HTTP 503/5xx as unhealthy. |
| `/api/v1/provider-health` | Provider configuration/verification report | No provider call | Review provider credentials, terms, and verification status. |

The same paths are available under the legacy `/api` prefix for compatibility.

## Expected responses

Liveness returns HTTP 200 while the Python process is serving:

```json
{"status":"ok","service":"AI Research Desk API","version":"0.2.0"}
```

Readiness returns HTTP 200 only after `SELECT 1` succeeds:

```json
{"status":"ok","service":"AI Research Desk API","version":"0.2.0","fixture_mode":false,"database":"ready"}
```

When PostgreSQL is unavailable, readiness returns HTTP 503 with `status=not_ready` and does not expose database credentials or driver details.

## Container and edge checks

The backend image checks liveness on its loopback interface. The frontend nginx image checks `/`. The external load balancer should check the public HTTPS readiness URL, not the private PostgreSQL port.

```bash
curl -fsS https://research.example.com/api/v1/health/live
curl -fsS https://research.example.com/api/v1/health/ready
curl -fsS https://research.example.com/api/v1/provider-health
```

## Incident interpretation

- Liveness fails and readiness fails: the process or image is unhealthy; inspect container logs and restart policy.
- Liveness passes and readiness fails: keep the instance out of traffic and inspect PostgreSQL connectivity, credentials, TLS, connection limits, and migration state.
- Readiness passes and provider health is `not_configured` or `verified=false`: the application can serve fixture/metadata paths, but live provider functionality is not approved.
- Repeated 5xx with readiness passing: inspect request logs by `X-Request-ID`, backend traces, provider errors, and worker queue status.
