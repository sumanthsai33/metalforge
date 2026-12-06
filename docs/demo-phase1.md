# Phase 1 demo: inventory API

Commands and unedited output, captured 2026-12-06. All data is invented.

## Tests and lint

```console
$ .venv/bin/pytest -q
.....................                                                    [100%]
=============================== warnings summary ===============================
.venv/lib/python3.14/site-packages/fastapi/telemetry/_api.py:10
  /home/sumanth/metalforge/.venv/lib/python3.14/site-packages/fastapi/telemetry/_api.py:10: DeprecationWarning: The opentelemetry._logs module is deprecated since version 1.46.0 and will be removed in a future release. Use opentelemetry.logs instead.
    from opentelemetry._logs import Logger, LoggerProvider, SeverityNumber

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
21 passed, 1 warning in 0.40s
```

```console
$ .venv/bin/ruff check . && .venv/bin/ruff format --check .
All checks passed!
9 files already formatted
```

## Start the container

Build first: `docker build -t metalforge-api:dev .`

```console
$ docker images metalforge-api:dev --format '{{.Repository}}:{{.Tag}} {{.Size}}'
metalforge-api:dev 223MB
$ docker inspect -f 'user={{.Config.User}}' metalforge-api:dev
user=10001:10001
```

```console
$ docker run -d --rm --name metalforge-api-demo -p 8000:8000 metalforge-api:dev
788df1a7df857ed47db67b0ce76ba898d0908f34c8347f99fa4502ea2a8be49a
```

Numbers: image 223 MB. `docker run` to `healthy`: **31.0 s before, 1.7 s after** adding
`--start-period=10s --start-interval=1s` to the HEALTHCHECK. The app itself was serving about 1 ms
after the process started; the 31 s was the first probe waiting out `--interval=30s`. The
container IDs and log timestamps below come from the 31 s run; the 1.7 s figure is a second
run of the rebuilt image with the same code.

```console
$ docker inspect -f '{{.State.Health.Status}}' metalforge-api-demo
healthy
```

```console
$ docker exec metalforge-api-demo id
uid=10001 gid=10001 groups=10001
```

## API

```console
$ curl -sS -w ' %{http_code}\n' localhost:8000/health
{"status":"ok"} 200
```

```console
$ curl -sS -w ' %{http_code}\n' -H 'content-type: application/json' -d '{"name":"node-01","cores":4}' localhost:8000/servers
{"name":"node-01","role":"unassigned","power":"unknown","status":"new","cores":4,"memory_gib":0,"storage_gb":0} 201
```

```console
$ curl -sS -w ' %{http_code}\n' -H 'content-type: application/json' -d '{"name":"node-01"}' localhost:8000/servers
{"detail":"server 'node-01' already exists"} 409
```

```console
$ curl -sS -w ' %{http_code}\n' localhost:8000/servers
[{"name":"node-01","role":"unassigned","power":"unknown","status":"new","cores":4,"memory_gib":0,"storage_gb":0}] 200
```

```console
$ curl -sS -w ' %{http_code}\n' -X PATCH -H 'content-type: application/json' -d '{"power":"on","status":"deployed"}' localhost:8000/servers/node-01
{"name":"node-01","role":"unassigned","power":"on","status":"deployed","cores":4,"memory_gib":0,"storage_gb":0} 200
```

```console
$ curl -sS -w ' %{http_code}\n' -X PATCH -H 'content-type: application/json' -d '{"cores":null}' localhost:8000/servers/node-01
{"detail":[{"type":"value_error","loc":["body"],"msg":"Value error, fields cannot be null: cores","input":{"cores":null},"ctx":{"error":{}}}]} 422
```

```console
$ curl -sS -w ' %{http_code}\n' -X DELETE localhost:8000/servers/node-01
 204
```

```console
$ curl -sS -w ' %{http_code}\n' localhost:8000/servers/node-01
{"detail":"server 'node-01' not found"} 404
```

## Metrics and logs

```console
$ curl -sS localhost:8000/metrics | grep '^http_requests_total'
http_requests_total{method="GET",route="unmatched",status="404"} 2.0
http_requests_total{method="GET",route="/health",status="200"} 2.0
http_requests_total{method="POST",route="/servers",status="201"} 1.0
http_requests_total{method="POST",route="/servers",status="409"} 1.0
http_requests_total{method="GET",route="/servers",status="200"} 1.0
http_requests_total{method="PATCH",route="/servers/{name}",status="200"} 1.0
http_requests_total{method="PATCH",route="/servers/{name}",status="422"} 1.0
http_requests_total{method="DELETE",route="/servers/{name}",status="204"} 1.0
http_requests_total{method="GET",route="/servers/{name}",status="404"} 1.0
```

```console
$ docker logs metalforge-api-demo
{"time": "2026-12-06T09:38:01.304545+00:00", "level": "INFO", "logger": "uvicorn.error", "message": "Started server process [1]"}
{"time": "2026-12-06T09:38:01.304688+00:00", "level": "INFO", "logger": "uvicorn.error", "message": "Waiting for application startup."}
{"time": "2026-12-06T09:38:01.305423+00:00", "level": "INFO", "logger": "uvicorn.error", "message": "Application startup complete."}
{"time": "2026-12-06T09:38:01.305634+00:00", "level": "INFO", "logger": "uvicorn.error", "message": "Uvicorn running on http://0.0.0.0:8000 (Press CTRL+C to quit)"}
{"time": "2026-12-06T09:38:04.912489+00:00", "level": "INFO", "logger": "metalforge.api", "message": "request", "method": "GET", "path": "/", "status_code": 404, "duration_ms": 0.27}
{"time": "2026-12-06T09:38:05.279521+00:00", "level": "INFO", "logger": "metalforge.api", "message": "request", "method": "GET", "path": "/favicon.ico", "status_code": 404, "duration_ms": 0.26}
{"time": "2026-12-06T09:38:30.676023+00:00", "level": "INFO", "logger": "metalforge.api", "message": "request", "method": "GET", "path": "/health", "status_code": 200, "duration_ms": 1.15}
{"time": "2026-12-06T09:38:31.355414+00:00", "level": "INFO", "logger": "metalforge.api", "message": "request", "method": "GET", "path": "/health", "status_code": 200, "duration_ms": 0.6}
{"time": "2026-12-06T09:38:31.360792+00:00", "level": "INFO", "logger": "metalforge.api", "message": "request", "method": "POST", "path": "/servers", "status_code": 201, "duration_ms": 0.75}
{"time": "2026-12-06T09:38:31.365537+00:00", "level": "INFO", "logger": "metalforge.api", "message": "request", "method": "POST", "path": "/servers", "status_code": 409, "duration_ms": 0.62}
{"time": "2026-12-06T09:38:31.370454+00:00", "level": "INFO", "logger": "metalforge.api", "message": "request", "method": "GET", "path": "/servers", "status_code": 200, "duration_ms": 0.49}
{"time": "2026-12-06T09:38:31.376088+00:00", "level": "INFO", "logger": "metalforge.api", "message": "request", "method": "PATCH", "path": "/servers/node-01", "status_code": 200, "duration_ms": 0.72}
{"time": "2026-12-06T09:38:31.381011+00:00", "level": "INFO", "logger": "metalforge.api", "message": "request", "method": "PATCH", "path": "/servers/node-01", "status_code": 422, "duration_ms": 0.51}
{"time": "2026-12-06T09:38:31.385850+00:00", "level": "INFO", "logger": "metalforge.api", "message": "request", "method": "DELETE", "path": "/servers/node-01", "status_code": 204, "duration_ms": 0.43}
{"time": "2026-12-06T09:38:31.390703+00:00", "level": "INFO", "logger": "metalforge.api", "message": "request", "method": "GET", "path": "/servers/node-01", "status_code": 404, "duration_ms": 0.53}
{"time": "2026-12-06T09:38:31.396507+00:00", "level": "INFO", "logger": "metalforge.api", "message": "request", "method": "GET", "path": "/metrics", "status_code": 200, "duration_ms": 1.48}
```

```console
$ docker stop metalforge-api-demo
metalforge-api-demo
```
