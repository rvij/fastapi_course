# Chapter 6: Observability — Seeing Inside Your Running System

## Introduction

You've built a FastAPI application with authentication, database access, background tasks,
and a clean architecture. You deploy it to production and... then what? How do you know
it's working? How do you find out *why* it's slow? How do you trace a single user's
request as it flows through multiple services?

**Observability** is the answer. It's not just "monitoring" — monitoring tells you *when*
something is wrong. Observability tells you *why*.

> "Observability is a measure of how well you can understand the internal state of a
> system from its external outputs." — Charity Majors

This chapter teaches you to instrument a FastAPI application with production-grade
observability using structured logging, distributed tracing, metrics, and health checks.

---

## The Three Pillars of Observability

Modern observability rests on three complementary pillars. Each answers different
questions, and you need all three for a complete picture.

```
┌─────────────────────────────────────────────────────────────┐
│                    OBSERVABILITY                            │
│                                                             │
│   ┌─────────────┐  ┌──────────────┐  ┌─────────────────┐   │
│   │    LOGS      │  │   METRICS    │  │    TRACES       │   │
│   │             │  │              │  │                 │   │
│   │ What        │  │ How much /   │  │ How does a      │   │
│   │ happened?   │  │ How many?    │  │ request flow?   │   │
│   │             │  │              │  │                 │   │
│   │ Discrete    │  │ Aggregated   │  │ Request-scoped  │   │
│   │ events      │  │ numbers      │  │ causality chain │   │
│   └─────────────┘  └──────────────┘  └─────────────────┘   │
│                                                             │
│   "User 123 got   "p99 latency     "Request spent 80ms    │
│    a 500 error     is 240ms"        in DB, 30ms in cache, │
│    at 14:32:07"                      20ms in serialization"│
└─────────────────────────────────────────────────────────────┘
```

### Pillar 1: Logs — What Happened?

Logs are discrete, timestamped records of events. They're the oldest form of
observability and the one developers reach for first.

#### Structured vs Unstructured Logging

**Unstructured (bad for production):**
```
INFO 2024-01-15 14:32:07 - User 123 placed order #456 for $99.99
```

This looks readable to humans, but try answering: "Show me all orders over $50 from
user 123 in the last hour." You'd need fragile regex parsing.

**Structured JSON (good for production):**
```json
{
  "timestamp": "2024-01-15T14:32:07.123Z",
  "level": "info",
  "event": "order_placed",
  "user_id": 123,
  "order_id": 456,
  "amount": 99.99,
  "currency": "USD",
  "trace_id": "abc123def456",
  "span_id": "789ghi",
  "service": "order-service"
}
```

**Why structured logs matter:**

1. **Queryable**: Filter by `user_id=123` or `amount > 100` in any log aggregator
   (Elasticsearch, Loki, CloudWatch Logs Insights, Datadog)
2. **Parseable**: Machines can parse JSON natively; regex on unstructured text is fragile
   and breaks when log formats change
3. **Correlatable**: The `trace_id` field links this log entry to the distributed trace
   and to every other log line produced by the same request across every service
4. **Consistent**: Every log entry has the same shape — no surprises in production
5. **Indexable**: Log aggregators can build efficient indexes on specific fields for
   sub-second queries over terabytes of logs

We use **structlog** in this chapter because it's the best structured logging library
for Python. It's fast (minimal overhead), composable (processor pipeline architecture),
and integrates cleanly with Python's standard `logging` module.

### Pillar 2: Metrics — How Much / How Many?

Metrics are aggregated numerical measurements over time. Unlike logs (one per event),
metrics summarize behavior: "We handled 1,247 requests in the last minute with a
p99 latency of 240ms."

**Three fundamental metric types:**

| Type | What it measures | Example | When to use |
|------|-----------------|---------|-------------|
| **Counter** | Cumulative total (only goes up) | `http_requests_total` | Counting events: requests, errors, orders |
| **Histogram** | Distribution of values in buckets | `http_request_duration_seconds` | Latency, response sizes, queue depths |
| **Gauge** | Current value (goes up and down) | `active_connections` | Resource utilization, queue length, temperature |

**Counter example**: You track `http_requests_total`. At 14:00 it's 1,000,000. At
14:01 it's 1,001,247. Prometheus computes the rate: `rate(http_requests_total[1m])` =
1,247 req/min. You never reset a counter — Prometheus handles resets gracefully.

**Histogram example**: You track `http_request_duration_seconds`. The histogram
maintains buckets: how many requests took <10ms, <25ms, <50ms, <100ms, <250ms, etc.
From these buckets, Prometheus can compute percentiles: p50, p95, p99.

**Gauge example**: You track `active_requests`. It goes up when a request starts
and down when it finishes. Unlike counters, gauges can decrease.

**Why not just use logs for metrics?**

Logs are per-event. At 10,000 requests/second, that's 10,000 log entries/second. Storing,
indexing, and querying this is expensive. Metrics aggregate into a handful of numbers
per scrape interval (typically 15-30 seconds). This is orders of magnitude cheaper to
store, query, and alert on. Use metrics for "how is the system doing?" and logs for
"what exactly happened for this specific request?"

### Pillar 3: Traces — How Does a Request Flow?

A **distributed trace** follows a single request as it flows through your system —
across services, databases, caches, and message queues.

```
Trace: abc123def456
│
├── Span: HTTP GET /api/orders/456          [0ms ─────────── 350ms]
│   ├── Span: auth.validate_token           [5ms ── 15ms]
│   ├── Span: db.query SELECT orders        [20ms ──── 120ms]
│   │   └── Span: connection_pool.acquire   [20ms ─ 25ms]
│   ├── Span: cache.get order_456           [125ms ─ 128ms]
│   ├── Span: HTTP GET inventory-service    [130ms ────── 300ms]
│   │   ├── Span: db.query SELECT stock     [135ms ── 250ms]  ← slow!
│   │   └── Span: cache.set stock_456       [255ms ─ 260ms]
│   └── Span: serialize_response            [305ms ─ 340ms]
```

**Key concepts:**

- **Trace**: The entire journey of a request. Identified by a globally unique
  `trace_id` (128-bit hex string). All spans in a trace share this ID.
- **Span**: A single unit of work within a trace. Has a name, start time, duration,
  status, attributes (key-value metadata), events (timestamped annotations), and a
  parent span. A trace is a tree (or DAG) of spans.
- **Root Span**: The first span in a trace — usually the HTTP handler.
- **Context Propagation**: When Service A calls Service B, it passes the `trace_id`
  and current `span_id` in HTTP headers using the W3C `traceparent` format:
  `traceparent: 00-<trace_id>-<span_id>-<flags>`. Service B extracts this and creates
  child spans under the same trace. This is how you get a unified view across services.
- **Baggage**: Key-value pairs that propagate alongside the trace context. Useful for
  passing `tenant_id`, `region`, or feature flags across service boundaries without
  changing API contracts. Use sparingly — baggage is sent with every inter-service call.

---

## OpenTelemetry: The Standard

**OpenTelemetry (OTel)** is the CNCF project that provides a vendor-neutral standard
for instrumenting, generating, collecting, and exporting telemetry data. It's the
merger of OpenTracing and OpenCensus and is the second-most-active CNCF project
(after Kubernetes).

### Architecture

```
┌──────────────────────────────────────────────────────────────┐
│                     YOUR APPLICATION                         │
│                                                              │
│  ┌────────────┐  ┌────────────┐  ┌────────────────────────┐  │
│  │  OTel API   │  │  OTel SDK  │  │  Auto-Instrumentation  │  │
│  │ (interfaces)│  │ (impl)     │  │  (FastAPI, httpx, etc) │  │
│  └──────┬─────┘  └──────┬─────┘  └───────────┬────────────┘  │
│         │               │                     │              │
│         └───────────────┼─────────────────────┘              │
│                         │                                    │
│                   ┌─────▼──────┐                             │
│                   │  Exporter  │                             │
│                   └─────┬──────┘                             │
└─────────────────────────┼────────────────────────────────────┘
                          │ OTLP (gRPC/HTTP)
                    ┌─────▼──────┐
                    │    OTel    │
                    │ Collector  │
                    └──┬───┬──┬─┘
                       │   │  │
              ┌────────┘   │  └────────┐
              ▼            ▼           ▼
         ┌────────┐  ┌──────────┐  ┌────────┐
         │ Jaeger │  │Prometheus│  │  Loki  │
         │(traces)│  │(metrics) │  │ (logs) │
         └────────┘  └──────────┘  └────────┘
```

**Components explained:**

- **API**: Interfaces only — no implementation. Libraries instrument against the API
  so they don't take a dependency on a specific SDK. This means if you use a library
  that's instrumented with OTel, you get tracing for free when you configure the SDK.
- **SDK**: The actual implementation. This is where you configure sampling, export
  destinations, resource attributes (service name, version, environment), and
  processors. You configure the SDK once at application startup.
- **Auto-Instrumentation**: Pre-built instrumentations for popular libraries. For
  FastAPI, this automatically creates spans for every HTTP request, records status
  codes, HTTP method, route, and more — with zero code changes to your handlers.
  For `httpx`, it automatically propagates trace context on outbound HTTP calls.
- **Exporter**: Sends telemetry data to a backend. OTLP (OpenTelemetry Protocol) is
  the native wire format; there are also exporters for Jaeger, Zipkin, Prometheus, etc.
- **Collector**: An optional (but strongly recommended) proxy that receives telemetry,
  processes it (batching, filtering, sampling, enrichment), and forwards it to backends.

### Why Use the Collector?

You *could* export directly from your app to Jaeger/Prometheus. But the Collector gives:

1. **Decoupling**: Switch from Jaeger to Grafana Tempo without touching application code
2. **Buffering**: If a backend is temporarily down, the Collector can buffer and retry
3. **Processing**: Tail-based sampling, attribute enrichment, PII redaction, batching
4. **Fan-out**: Send traces to Jaeger AND a data lake from one pipeline
5. **Connection reduction**: 100 app instances → 1 Collector → backends (instead of
   100 × N backend connections)

---

## Health Checks: Liveness, Readiness, and Startup Probes

Health checks tell orchestrators (Kubernetes, ECS, Docker Swarm) about your application's
state. There are three distinct types, and confusing them causes real outages.

### The Three Probes

```
Application Lifecycle:
                                                              
  ┌─────────┐    ┌──────────┐    ┌───────────┐    ┌─────────┐
  │ Starting │───▶│  Started  │───▶│   Ready   │───▶│ Running │
  │          │    │          │    │           │    │         │
  │ startup  │    │ liveness │    │ readiness │    │  all 3  │
  │ probe    │    │ probe    │    │ probe     │    │ probes  │
  └─────────┘    └──────────┘    └───────────┘    └─────────┘
       │              │               │                │
       │         If fails:       If fails:        If liveness
       │         K8s RESTARTS    K8s stops         fails:
       │         the pod         sending traffic   K8s RESTARTS
       │                                           the pod
  If fails after
  threshold:
  K8s RESTARTS
```

| Probe | Question it answers | What happens on failure | What it checks |
|-------|--------------------|-----------------------|-------------|
| **Startup** | "Has the app finished initializing?" | K8s waits (won't run liveness/readiness yet) | One-time init: DB migrations, cache warming, ML model loading |
| **Liveness** | "Is the process alive and not deadlocked?" | K8s **kills and restarts** the pod | Process health only — NOT external dependencies |
| **Readiness** | "Can this instance handle traffic right now?" | K8s **removes from load balancer** (no restart) | Dependencies: DB, Redis, required external services |

### Critical Mistake: Don't Check Dependencies in Liveness

If your liveness probe checks the database and the database goes down:
1. Liveness probe fails for all pods
2. Kubernetes restarts ALL your pods
3. Pods come back up, still can't reach DB
4. Liveness fails again → restart again
5. **Cascading failure**: DB is down AND your entire service is restart-looping

**Liveness = "is MY process OK?" (cheap, fast, no external calls)**
**Readiness = "can I serve traffic?" (check dependencies here)**

### When Kubernetes Calls Each Probe

```yaml
# Kubernetes pod spec (for context — not part of our app code)
livenessProbe:
  httpGet:
    path: /health/live
    port: 8000
  initialDelaySeconds: 5     # Wait 5s after startup probe succeeds
  periodSeconds: 10          # Check every 10 seconds
  failureThreshold: 3        # 3 consecutive failures → restart

readinessProbe:
  httpGet:
    path: /health/ready
    port: 8000
  initialDelaySeconds: 5
  periodSeconds: 5           # Check more frequently than liveness
  failureThreshold: 1        # 1 failure → remove from LB immediately

startupProbe:
  httpGet:
    path: /health/startup
    port: 8000
  periodSeconds: 2           # Check every 2 seconds during startup
  failureThreshold: 30       # Allow up to 60 seconds for startup (2s × 30)
```

---

## Correlation: Tying It All Together

The real power of observability comes from **correlation** — connecting a log entry
to the trace that generated it, and to the metrics that changed because of it.

```
User reports: "My order is stuck"
        ↓
Search logs: event="order_placed" user_id=123
        ↓
Found: { "trace_id": "abc123", "event": "order_placed", ... }
        ↓
Open trace abc123 in Jaeger:
  GET /orders → validate → db.insert [OK] → notify [TIMEOUT 30s] ← found it!
        ↓
Check metrics: notification_service_latency_p99 = 29s (normally 50ms)
        ↓
Root cause: notification service is overloaded
```

The `trace_id` is the universal join key. Every log entry, every span, every metric
exemplar should include it. Our middleware (see `middleware/observability.py`) ensures
this automatically.

---

## Alerting Strategies

Metrics without alerts are just pretty dashboards. But bad alerts cause **alert fatigue**
— the #1 reason on-call engineers start ignoring pages.

### The USE Method (for infrastructure resources)

- **U**tilization: % of resource capacity being used (CPU at 85%)
- **S**aturation: Amount of queued/waiting work (10 requests in queue)
- **E**rrors: Error count or rate (disk I/O errors)

### The RED Method (for request-driven services — what we use)

- **R**ate: Requests per second
- **E**rrors: Error rate as a percentage of total requests
- **D**uration: Latency distribution (p50, p95, p99)

### Golden Rules

1. **Alert on symptoms, not causes**: Alert when p99 latency > 500ms (users feel this),
   not when CPU > 80% (might be transient and harmless)
2. **Every alert must be actionable**: If the on-call engineer can't do anything about
   it, it shouldn't page them
3. **Use severity levels**: Page for "site is down", Slack for "latency is elevated"
4. **Include runbook links**: Every alert should link to a document explaining what
   to check and how to remediate

---

## Debugging Production Issues: A Workflow

Here's how these tools work together in a real incident:

1. **Alert fires**: "p99 latency > 500ms for order-service" (from Prometheus/Grafana)
2. **Check dashboard**: Grafana shows latency spike started at 14:30 UTC
3. **Narrow down**: `http_request_duration_seconds` by endpoint — only `/api/orders` is slow
4. **Find example trace**: In Jaeger, search for traces on `GET /api/orders` with
   duration > 500ms around 14:30
5. **Inspect trace waterfall**: See that the `db.query` span takes 450ms (normally 20ms)
6. **Read correlated logs**: Filter by `trace_id` in log aggregator — find
   `"event": "connection_pool_wait", "wait_time_ms": 400`
7. **Root cause**: A new feature deployed at 14:28 added a query without a database
   index, causing full table scans that saturated the connection pool
8. **Fix**: Add the missing index, deploy, watch latency return to normal in Grafana
9. **Post-mortem**: Add a metric for connection pool wait time, alert if > 50ms

Without observability, step 1 would be "a customer tweets that checkout is broken"
and you'd spend hours adding print statements and deploying debug builds.

---

## Project Structure

```
chapter_6_observability/
├── README.md                              ← You are here
├── requirements.txt                       ← Pinned dependencies
├── docker-compose.yml                     ← Full observability stack
├── otel-collector-config.yaml             ← OTel Collector pipeline config
├── prometheus.yml                         ← Prometheus scrape targets
├── grafana/
│   └── provisioning/
│       └── datasources/
│           └── datasources.yaml           ← Auto-provision Grafana datasources
├── app/
│   ├── __init__.py
│   ├── main.py                            ← Application entry point & wiring
│   ├── logging_config.py                  ← Structured logging (structlog)
│   ├── telemetry.py                       ← OpenTelemetry SDK setup
│   ├── health.py                          ← Health check system (live/ready/startup)
│   ├── middleware/
│   │   ├── __init__.py
│   │   └── observability.py               ← Request-level observability middleware
│   └── services/
│       ├── __init__.py
│       └── example_service.py             ← Example instrumented business logic
└── tests/
    ├── __init__.py
    └── test_health.py                     ← Health check tests
```

## Running the Full Stack

```bash
# Start the entire observability stack
docker-compose up -d

# View your API docs
open http://localhost:8000/docs

# View traces in Jaeger UI
open http://localhost:16686

# View raw metrics in Prometheus
open http://localhost:9090

# View dashboards in Grafana (default: admin/admin)
open http://localhost:3000

# Generate some traffic to see telemetry
curl http://localhost:8000/api/orders
curl http://localhost:8000/api/orders/42
curl http://localhost:8000/health/ready

# Watch structured logs
docker-compose logs -f api
```

## Running Without Docker

```bash
# Install dependencies
pip install -r requirements.txt

# Run with development logging (pretty-printed, colored)
ENVIRONMENT=development uvicorn app.main:app --reload --port 8000

# Run with production logging (JSON)
ENVIRONMENT=production uvicorn app.main:app --port 8000
```

Note: Without Docker, traces/metrics won't export (no Collector running), but the app
will still run — exporters fail gracefully.

---

## Key Takeaways

1. **Structured logging** (JSON) is non-negotiable in production — use structlog
2. **Traces** show you the *shape* of a request; **metrics** show you the *aggregate*;
   **logs** show you the *details*
3. **OpenTelemetry** is the standard — vendor-neutral, widely adopted, future-proof
4. **Health checks** must be designed carefully — liveness ≠ readiness (getting this
   wrong causes cascading failures)
5. **Correlation IDs** (`trace_id`) are the glue that ties logs, traces, and metrics
   together into a coherent debugging experience
6. **Alert on symptoms** (latency, error rate), not causes (CPU, memory)
7. The **OTel Collector** decouples your app from observability backends — use it
8. **Instrument first, optimize later** — you can't fix what you can't see
