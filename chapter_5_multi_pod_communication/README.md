# Chapter 5: Multi-Pod Communication in Kubernetes

## Table of Contents

1. [Introduction](#introduction)
2. [Kubernetes Fundamentals](#kubernetes-fundamentals)
3. [Service Discovery in Kubernetes](#service-discovery-in-kubernetes)
4. [Service Types: ClusterIP vs NodePort vs LoadBalancer vs Ingress](#service-types)
5. [Inter-Pod Communication Patterns: REST vs gRPC](#inter-pod-communication-patterns)
6. [gRPC Fundamentals](#grpc-fundamentals)
7. [When to Use REST vs gRPC](#when-to-use-rest-vs-grpc)
8. [Horizontal Pod Autoscaler (HPA)](#horizontal-pod-autoscaler)
9. [Resource Requests and Limits](#resource-requests-and-limits)
10. [Rolling Updates and Rollback Strategies](#rolling-updates-and-rollback-strategies)
11. [Testing Locally with Minikube or kind](#testing-locally)
12. [Project Architecture](#project-architecture)
13. [Running the Project](#running-the-project)

---

## Introduction

In modern microservices architectures, applications are decomposed into small, independently
deployable services. Kubernetes (K8s) is the industry-standard orchestration platform that
manages these services — handling deployment, scaling, networking, and self-healing.

This chapter builds a **three-service architecture**:

```
                    ┌─────────────────────────┐
    External        │   Service A (Gateway)   │
    Clients ───────>│   FastAPI REST API       │
                    │   Port 8000              │
                    └──────┬──────────┬────────┘
                           │ REST     │ gRPC
                           │ (HTTP)   │ (HTTP/2)
                           ▼          ▼
                    ┌──────────┐  ┌──────────────┐
                    │Service B │  │  Service C    │
                    │Orders    │  │  Inventory    │
                    │REST API  │  │  gRPC Server  │
                    │Port 8000 │  │  Port 50051   │
                    └──────────┘  └──────────────┘
```

- **Service A (Gateway)**: FastAPI REST API that acts as the entry point. It forwards
  requests to internal services using both REST and gRPC.
- **Service B (Orders)**: A simple FastAPI order management service, accessed via REST.
- **Service C (Inventory)**: A gRPC-based inventory service demonstrating Protocol Buffers
  and high-performance inter-service communication.

---

## Kubernetes Fundamentals

### Pods

A **Pod** is the smallest deployable unit in Kubernetes. It represents one or more containers
that share networking and storage. In most cases, a Pod runs a single container (your app).

```yaml
# A Pod is like a "wrapper" around your container.
# Containers in the same Pod share:
#   - The same IP address (localhost communication)
#   - The same storage volumes
#   - The same lifecycle (created and destroyed together)
```

**Key facts about Pods:**
- Pods are **ephemeral** — they can be killed and recreated at any time.
- Each Pod gets its own **IP address** within the cluster.
- You almost never create Pods directly; you use **Deployments** to manage them.

### Deployments

A **Deployment** is a higher-level abstraction that manages Pods. It ensures that a specified
number of Pod replicas are running at all times.

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: my-app
spec:
  replicas: 3          # Run 3 identical Pods
  selector:
    matchLabels:
      app: my-app      # The Deployment manages Pods with this label
  template:
    metadata:
      labels:
        app: my-app
    spec:
      containers:
      - name: my-app
        image: my-app:1.0
```

**What Deployments give you:**
- **Self-healing**: If a Pod crashes, the Deployment creates a new one.
- **Scaling**: Change `replicas` to scale up or down.
- **Rolling updates**: Update your app with zero downtime.
- **Rollback**: Revert to a previous version if something goes wrong.

### Services

A **Service** provides a stable network endpoint for a set of Pods. Since Pods are ephemeral
(their IPs change when they restart), Services give you a **stable DNS name and IP**.

```
Without a Service:
  Client → Pod IP (10.0.1.5) → Pod dies → ❌ Connection lost!

With a Service:
  Client → Service DNS (my-service) → Service routes to healthy Pod → ✅ Always works
```

Services use **label selectors** to find which Pods to route traffic to:

```yaml
apiVersion: v1
kind: Service
metadata:
  name: my-service
spec:
  selector:
    app: my-app         # Route traffic to Pods with label "app: my-app"
  ports:
  - port: 80            # The port the Service listens on
    targetPort: 8000    # The port on the Pod to forward to
```

### Namespaces

**Namespaces** are virtual clusters within a physical cluster. They provide:

- **Isolation**: Separate environments (dev, staging, prod) on the same cluster.
- **Resource quotas**: Limit CPU/memory per namespace.
- **Access control**: RBAC policies can be scoped to a namespace.

```bash
# Common namespaces:
# default          - Where resources go if no namespace is specified
# kube-system      - Kubernetes system components
# kube-public      - Publicly accessible resources
# fastapi-mastery  - Our custom namespace for this project
```

### ConfigMaps

**ConfigMaps** store non-sensitive configuration data as key-value pairs. They decouple
configuration from your container image so you can change settings without rebuilding.

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: app-config
data:
  LOG_LEVEL: "INFO"
  DATABASE_HOST: "postgres.default.svc.cluster.local"
```

**How to use ConfigMaps in Pods:**
1. **Environment variables**: Inject individual keys as env vars.
2. **Volume mounts**: Mount the entire ConfigMap as files in a directory.
3. **Command-line arguments**: Use ConfigMap values in container commands.

### Secrets

**Secrets** are like ConfigMaps but for sensitive data (passwords, API keys, TLS certs).
They are base64-encoded (NOT encrypted by default — use tools like Sealed Secrets or
Vault for real encryption).

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: app-secret
type: Opaque
data:
  # Values must be base64-encoded:
  # echo -n "my-password" | base64 → bXktcGFzc3dvcmQ=
  DB_PASSWORD: bXktcGFzc3dvcmQ=
```

---

## Service Discovery in Kubernetes

When Service A needs to talk to Service B, it needs to **discover** where Service B is.
Kubernetes provides two mechanisms:

### DNS-Based Service Discovery (Recommended)

Every Service in Kubernetes gets a DNS entry automatically. The format is:

```
<service-name>.<namespace>.svc.cluster.local
```

**Examples:**
```
# Within the SAME namespace, you can use just the service name:
http://service-b:8000/orders

# Across namespaces, use the full DNS name:
http://service-b.fastapi-mastery.svc.cluster.local:8000/orders
```

This is the **preferred** method because:
- It's simple and intuitive.
- It works across namespaces.
- It automatically updates when Services change.
- It integrates with CoreDNS, which is built into every K8s cluster.

### Environment Variable-Based Discovery

Kubernetes also injects environment variables for each Service into every Pod:

```bash
# For a Service named "service-b" on port 8000:
SERVICE_B_SERVICE_HOST=10.96.0.5
SERVICE_B_SERVICE_PORT=8000
```

**Limitations:**
- Only works for Services created **before** the Pod starts.
- Variable names can collide with application variables.
- Doesn't work across namespaces.
- DNS-based discovery is preferred in almost all cases.

---

## Service Types

Kubernetes offers four ways to expose your Services:

### ClusterIP (Default)

```
┌──────────────────── Cluster ────────────────────┐
│                                                   │
│  Client Pod ──→ ClusterIP Service ──→ App Pods   │
│                  (10.96.0.5:80)                   │
│                                                   │
└───────────────────────────────────────────────────┘
  ❌ Not accessible from outside the cluster
```

- **Internal only** — accessible only within the cluster.
- Gets a virtual IP (cluster-internal) that load-balances across Pods.
- Perfect for: internal microservice communication (Service B, Service C).

### NodePort

```
External Client ──→ Node IP:30080 ──→ ClusterIP Service ──→ App Pods
```

- Exposes the Service on a **static port (30000-32767)** on every Node.
- Accessible from outside via `<NodeIP>:<NodePort>`.
- Not ideal for production (port range limits, no SSL termination).
- Good for: development, quick testing.

### LoadBalancer

```
External Client ──→ Cloud LB (public IP) ──→ NodePort ──→ ClusterIP ──→ Pods
```

- Provisions a **cloud load balancer** (AWS ELB, GCP LB, Azure LB).
- Gives you a public IP/DNS name automatically.
- Each LoadBalancer Service gets its own external IP (can be expensive).
- Good for: exposing individual services in production.

### Ingress

```
                         ┌─────────────────────────────────┐
                         │         Ingress Controller       │
External ──→ LB ──→     │  /api/orders  → Service B       │
                         │  /api/inventory → Service C     │
                         │  /           → Service A        │
                         └─────────────────────────────────┘
```

- **Not a Service type** — it's a separate resource that manages external access.
- Provides: **path-based routing**, **SSL termination**, **virtual hosts**.
- Uses a single LoadBalancer for multiple Services (cost-effective).
- Requires an **Ingress Controller** (NGINX, Traefik, HAProxy, etc.).
- Good for: production HTTP(S) routing.

### Comparison Table

| Feature        | ClusterIP  | NodePort      | LoadBalancer | Ingress        |
|----------------|-----------|---------------|-------------|----------------|
| External access | ❌         | ✅ (via port) | ✅ (via IP)  | ✅ (via domain) |
| SSL/TLS        | N/A       | Manual        | Cloud LB     | Built-in       |
| Path routing   | N/A       | ❌            | ❌           | ✅             |
| Cost           | Free      | Free          | $$$ per svc  | $ (shared LB)  |
| Use case       | Internal  | Dev/Test      | Single svc   | Multiple svcs  |

---

## Inter-Pod Communication Patterns

### REST (HTTP/1.1)

```
Service A ──HTTP POST /orders──→ Service B
           ←── JSON Response ───
```

REST is the most common communication pattern:
- Uses standard HTTP methods (GET, POST, PUT, DELETE).
- JSON payloads (human-readable, self-describing).
- Well-understood by every developer.
- Supported by every language and framework.

### gRPC (HTTP/2)

```
Service A ──gRPC Call (binary protobuf)──→ Service C
           ←── Binary Response ──────────
```

gRPC is a high-performance RPC framework by Google:
- Uses HTTP/2 (multiplexing, header compression, bidirectional streaming).
- Binary serialization with Protocol Buffers (smaller, faster than JSON).
- Strongly typed contracts via `.proto` files.
- Code generation for clients and servers.

---

## gRPC Fundamentals

### Protocol Buffers (Protobuf)

Protocol Buffers are Google's language-neutral data serialization format. You define your
data structures in `.proto` files:

```protobuf
// Define a message (like a struct/class)
message Product {
  string id = 1;           // Field number 1
  string name = 2;         // Field number 2
  int32 quantity = 3;      // Field number 3
  double price = 4;        // Field number 4
}
```

**Why Protobuf?**
- **10x smaller** than JSON (binary encoding).
- **10x faster** to serialize/deserialize.
- **Schema evolution**: Add fields without breaking existing clients.
- **Code generation**: Auto-generate classes in Python, Go, Java, etc.

### Service Definitions

gRPC services are defined in `.proto` files:

```protobuf
service InventoryService {
  // Unary RPC: one request, one response
  rpc CheckStock(StockRequest) returns (StockResponse);

  // Server streaming: one request, stream of responses
  rpc WatchInventory(WatchRequest) returns (stream InventoryUpdate);

  // Client streaming: stream of requests, one response
  rpc BulkUpdate(stream UpdateRequest) returns (UpdateSummary);

  // Bidirectional streaming: both sides stream
  rpc LiveSync(stream SyncRequest) returns (stream SyncResponse);
}
```

### Streaming Types

1. **Unary**: Simple request/response (like REST).
2. **Server streaming**: Client sends one request, server streams back multiple responses
   (e.g., real-time stock price updates).
3. **Client streaming**: Client streams multiple requests, server sends one response
   (e.g., uploading chunks of data).
4. **Bidirectional streaming**: Both sides stream independently
   (e.g., chat applications).

---

## When to Use REST vs gRPC

| Criteria            | REST                          | gRPC                           |
|--------------------|-------------------------------|--------------------------------|
| **Latency**        | Higher (JSON text parsing)    | Lower (binary protobuf)        |
| **Payload size**   | Larger (JSON text)            | Smaller (binary)               |
| **Schema**         | Optional (OpenAPI/Swagger)    | Required (`.proto` files)      |
| **Streaming**      | Limited (SSE, WebSocket)      | Native (4 streaming patterns)  |
| **Browser support**| ✅ Native                     | ⚠️ Requires grpc-web proxy     |
| **Debugging**      | Easy (curl, Postman)          | Harder (need grpcurl/grpcui)   |
| **Learning curve** | Low                           | Medium                         |
| **Code generation**| Optional                      | Built-in (required)            |
| **Adoption**       | Universal                     | Growing (Google, Netflix, etc.)|

### Decision Guide

**Use REST when:**
- Building public-facing APIs (browser clients).
- You need maximum interoperability.
- Your team is more comfortable with REST.
- Simple CRUD operations with moderate traffic.

**Use gRPC when:**
- Service-to-service communication (no browser).
- Low latency is critical (real-time systems).
- You need streaming (bidirectional data flow).
- You want strict API contracts and code generation.
- High-throughput scenarios (thousands of RPS per service).

**Our architecture uses BOTH:**
- REST for the external gateway (Service A) — browser-friendly.
- REST for Service A → Service B — simple CRUD operations.
- gRPC for Service A → Service C — high-performance inventory checks.

---

## Horizontal Pod Autoscaler

The **HPA** automatically scales the number of Pod replicas based on observed metrics.

```
              CPU Usage > 70%
                    │
                    ▼
┌──────┐    ┌──────┐    ┌──────┐    ┌──────┐
│ Pod 1│    │ Pod 2│    │ Pod 3│    │ Pod 4│  ← HPA added Pods 3 & 4
└──────┘    └──────┘    └──────┘    └──────┘

              CPU Usage < 30%
                    │
                    ▼
┌──────┐    ┌──────┐
│ Pod 1│    │ Pod 2│  ← HPA removed Pods 3 & 4 (scale down)
└──────┘    └──────┘
```

```yaml
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: my-app-hpa
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: my-app
  minReplicas: 2       # Never go below 2 Pods
  maxReplicas: 10      # Never exceed 10 Pods
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70  # Scale up when avg CPU > 70%
```

**Requirements:**
- Metrics Server must be installed in the cluster.
- Pods must have CPU/memory **resource requests** defined.

---

## Resource Requests and Limits

Every container should declare how much CPU and memory it needs:

```yaml
resources:
  requests:          # Minimum guaranteed resources
    cpu: "100m"      # 100 millicores = 0.1 CPU core
    memory: "128Mi"  # 128 mebibytes of RAM
  limits:            # Maximum allowed resources
    cpu: "500m"      # 500 millicores = 0.5 CPU core
    memory: "256Mi"  # 256 mebibytes of RAM
```

**Understanding CPU units:**
- `1` = 1 full CPU core
- `500m` = 0.5 cores (m = millicores)
- `100m` = 0.1 cores

**What happens when limits are hit:**
- **CPU limit**: The container is **throttled** (slowed down, not killed).
- **Memory limit**: The container is **OOM-killed** (terminated and restarted).

**Best practices:**
- Always set **requests** (needed for scheduling and HPA).
- Set **limits** to prevent runaway containers from starving others.
- Start with `requests = limits` and tune based on actual usage.

---

## Rolling Updates and Rollback Strategies

### Rolling Update (Default)

Kubernetes replaces Pods gradually to ensure zero downtime:

```
Step 1: [Old v1] [Old v1] [Old v1]     ← 3 old Pods running
Step 2: [Old v1] [Old v1] [New v2]     ← 1 new Pod created
Step 3: [Old v1] [New v2] [New v2]     ← 1 old Pod terminated
Step 4: [New v2] [New v2] [New v2]     ← All Pods updated ✅
```

```yaml
strategy:
  type: RollingUpdate
  rollingUpdate:
    maxSurge: 1        # Allow 1 extra Pod during update
    maxUnavailable: 0  # Never reduce below desired count
```

### Rollback

```bash
# Check rollout history:
kubectl rollout history deployment/my-app

# Rollback to previous version:
kubectl rollout undo deployment/my-app

# Rollback to specific revision:
kubectl rollout undo deployment/my-app --to-revision=2
```

### Other Strategies

- **Recreate**: Kill all old Pods, then create new ones (downtime!).
  Use only when you can't run two versions simultaneously.
- **Blue-Green**: Run old and new versions side by side, switch traffic at once.
  Implemented via Service selector changes (not native to K8s).
- **Canary**: Route a small percentage of traffic to the new version.
  Implemented via Ingress annotations or service mesh (Istio, Linkerd).

---

## Testing Locally

### Using Minikube

```bash
# Install Minikube
brew install minikube   # macOS
# or: curl -LO https://storage.googleapis.com/minikube/releases/latest/minikube-linux-amd64

# Start a local cluster
minikube start --cpus=4 --memory=4096

# Enable required addons
minikube addons enable ingress         # NGINX Ingress Controller
minikube addons enable metrics-server  # Required for HPA

# Use Minikube's Docker daemon (so images are available to K8s)
eval $(minikube docker-env)

# Build images (they'll be available in Minikube)
docker build -t service-a-gateway:latest ./service_a_gateway/
docker build -t service-b-orders:latest ./service_b_orders/
docker build -t service-c-inventory:latest ./service_c_inventory/

# Deploy
./deploy.sh

# Access your app
minikube service service-a -n fastapi-mastery

# Open the Kubernetes dashboard
minikube dashboard
```

### Using kind (Kubernetes in Docker)

```bash
# Install kind
brew install kind   # macOS
# or: go install sigs.k8s.io/kind@latest

# Create a cluster with Ingress-ready configuration
cat <<EOF | kind create cluster --config=-
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
nodes:
- role: control-plane
  kubeadmConfigPatches:
  - |
    kind: InitConfiguration
    nodeRegistration:
      kubeletExtraArgs:
        node-labels: "ingress-ready=true"
  extraPortMappings:
  - containerPort: 80
    hostPort: 80
    protocol: TCP
  - containerPort: 443
    hostPort: 443
    protocol: TCP
EOF

# Load images into kind (no need for a registry)
kind load docker-image service-a-gateway:latest
kind load docker-image service-b-orders:latest
kind load docker-image service-c-inventory:latest

# Install NGINX Ingress Controller for kind
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/main/deploy/static/provider/kind/deploy.yaml

# Deploy
./deploy.sh
```

### Using Docker Compose (Simplest)

For quick local testing without Kubernetes:

```bash
docker-compose up --build
```

This runs all three services with networking that mimics K8s service names.

---

## Project Architecture

```
chapter_5_multi_pod_communication/
├── README.md                          # This file
├── docker-compose.yml                 # Local testing without K8s
├── deploy.sh                          # K8s deployment script
│
├── service_a_gateway/                 # API Gateway (REST + gRPC client)
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── main.py                        # FastAPI app with routing
│   ├── config.py                      # Service URLs and settings
│   └── clients/
│       ├── rest_client.py             # HTTP client for Service B
│       └── grpc_client.py             # gRPC client for Service C
│
├── service_b_orders/                  # Order Service (REST)
│   ├── Dockerfile
│   ├── requirements.txt
│   └── main.py                        # FastAPI CRUD for orders
│
├── service_c_inventory/               # Inventory Service (gRPC)
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── server.py                      # gRPC server implementation
│   ├── generate_proto.sh              # Proto compilation script
│   └── proto/
│       └── inventory.proto            # Protocol Buffer definitions
│
└── k8s/                               # Kubernetes manifests
    ├── namespace.yaml
    ├── configmap.yaml
    ├── secret.yaml
    ├── service-a-deployment.yaml
    ├── service-a-service.yaml
    ├── service-b-deployment.yaml
    ├── service-b-service.yaml
    ├── service-c-deployment.yaml
    ├── service-c-service.yaml
    ├── hpa.yaml
    └── ingress.yaml
```

---

## Running the Project

### Prerequisites

- Docker and Docker Compose
- Python 3.11+
- kubectl (for K8s deployment)
- Minikube or kind (for local K8s)
- grpcurl (optional, for gRPC debugging)

### Quick Start with Docker Compose

```bash
# 1. Generate gRPC code for Service C
cd service_c_inventory && bash generate_proto.sh && cd ..

# 2. Start all services
docker-compose up --build

# 3. Test the gateway
curl http://localhost:8000/health
curl -X POST http://localhost:8000/api/orders -H "Content-Type: application/json" \
  -d '{"product_id": "prod-1", "quantity": 2}'
curl http://localhost:8000/api/inventory/prod-1
```

### Deploy to Kubernetes

```bash
# 1. Build images (use Minikube's Docker or push to a registry)
eval $(minikube docker-env)
docker build -t service-a-gateway:latest ./service_a_gateway/
docker build -t service-b-orders:latest ./service_b_orders/
docker build -t service-c-inventory:latest ./service_c_inventory/

# 2. Deploy all resources
chmod +x deploy.sh
./deploy.sh

# 3. Check status
kubectl get all -n fastapi-mastery
```

---

## Key Takeaways

1. **Pods are ephemeral** — always use Deployments and Services for reliability.
2. **DNS-based service discovery** is the standard way services find each other in K8s.
3. **ClusterIP for internal, Ingress for external** — this is the production pattern.
4. **REST for simplicity, gRPC for performance** — use both where appropriate.
5. **Always set resource requests** — they're required for scheduling and autoscaling.
6. **Health probes are critical** — liveness and readiness probes enable self-healing.
7. **Rolling updates give you zero-downtime deployments** — the default in K8s.
8. **Test locally first** — Docker Compose → Minikube → Production cluster.

---

## Further Reading

- [Kubernetes Official Documentation](https://kubernetes.io/docs/)
- [gRPC Python Documentation](https://grpc.io/docs/languages/python/)
- [Protocol Buffers Language Guide](https://protobuf.dev/programming-guides/proto3/)
- [FastAPI Documentation](https://fastapi.tiangolo.com/)
- [The Twelve-Factor App](https://12factor.net/)
