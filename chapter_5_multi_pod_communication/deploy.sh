#!/usr/bin/env bash
# =====================================================================
# Kubernetes Deployment Script
# =====================================================================
#
# This script deploys all resources for the FastAPI Mastery microservices
# architecture to a Kubernetes cluster.
#
# It applies resources in the correct order:
#   1. Namespace (must exist before anything else)
#   2. ConfigMap and Secrets (must exist before Deployments reference them)
#   3. Services (should exist before Deployments for DNS readiness)
#   4. Deployments (reference ConfigMaps, Secrets, and Services)
#   5. HPA (references Deployments)
#   6. Ingress (references Services)
#
# Usage:
#   chmod +x deploy.sh
#   ./deploy.sh              # Deploy everything
#   ./deploy.sh --delete     # Delete everything
#   ./deploy.sh --status     # Check status
#
# Prerequisites:
#   - kubectl configured and connected to a cluster
#   - Container images built and available to the cluster:
#     - For Minikube: eval $(minikube docker-env) && docker build ...
#     - For kind: kind load docker-image ...
#     - For cloud: docker push to a container registry
# =====================================================================

set -euo pipefail

# ─────────────────────────────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────────────────────────────
NAMESPACE="fastapi-mastery"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
K8S_DIR="${SCRIPT_DIR}/k8s"

# Colors for output.
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# ─────────────────────────────────────────────────────────────────────
# Helper Functions
# ─────────────────────────────────────────────────────────────────────

log_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

log_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $1"
}

log_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

separator() {
    echo ""
    echo "══════════════════════════════════════════════════════════════"
    echo "  $1"
    echo "══════════════════════════════════════════════════════════════"
    echo ""
}

# Check if kubectl is available and connected.
check_prerequisites() {
    separator "Checking Prerequisites"

    if ! command -v kubectl &> /dev/null; then
        log_error "kubectl is not installed. Please install it first."
        log_info "  macOS: brew install kubectl"
        log_info "  Linux: https://kubernetes.io/docs/tasks/tools/install-kubectl-linux/"
        exit 1
    fi
    log_success "kubectl found: $(kubectl version --client --short 2>/dev/null || kubectl version --client)"

    # Check cluster connectivity.
    if ! kubectl cluster-info &> /dev/null; then
        log_error "Cannot connect to Kubernetes cluster."
        log_info "  Start Minikube: minikube start"
        log_info "  Or kind: kind create cluster"
        exit 1
    fi
    log_success "Connected to Kubernetes cluster"

    # Show current context.
    local context
    context=$(kubectl config current-context)
    log_info "Current context: ${context}"
}

# ─────────────────────────────────────────────────────────────────────
# Deploy Function
# ─────────────────────────────────────────────────────────────────────

deploy() {
    check_prerequisites

    # ── Step 1: Create Namespace ──
    separator "Step 1/6: Creating Namespace"
    kubectl apply -f "${K8S_DIR}/namespace.yaml"
    log_success "Namespace '${NAMESPACE}' created/updated"

    # ── Step 2: Apply ConfigMap and Secrets ──
    separator "Step 2/6: Applying ConfigMap and Secrets"
    kubectl apply -f "${K8S_DIR}/configmap.yaml"
    log_success "ConfigMap 'app-config' applied"

    kubectl apply -f "${K8S_DIR}/secret.yaml"
    log_success "Secret 'app-secret' applied"
    log_warning "Remember to replace placeholder secrets with real values in production!"

    # ── Step 3: Apply Services ──
    # Services are created BEFORE Deployments so that DNS entries
    # are available when Pods start (for service discovery).
    separator "Step 3/6: Creating Services"
    kubectl apply -f "${K8S_DIR}/service-a-service.yaml"
    log_success "Service 'service-a' (LoadBalancer) created"

    kubectl apply -f "${K8S_DIR}/service-b-service.yaml"
    log_success "Service 'service-b' (ClusterIP) created"

    kubectl apply -f "${K8S_DIR}/service-c-service.yaml"
    log_success "Service 'service-c-grpc' (ClusterIP) created"

    # ── Step 4: Apply Deployments ──
    separator "Step 4/6: Deploying Applications"
    kubectl apply -f "${K8S_DIR}/service-b-deployment.yaml"
    log_success "Deployment 'service-b' applied (2 replicas)"

    kubectl apply -f "${K8S_DIR}/service-c-deployment.yaml"
    log_success "Deployment 'service-c' applied (2 replicas)"

    kubectl apply -f "${K8S_DIR}/service-a-deployment.yaml"
    log_success "Deployment 'service-a' applied (2 replicas)"

    # ── Step 5: Apply HPA ──
    separator "Step 5/6: Configuring Autoscaling"
    kubectl apply -f "${K8S_DIR}/hpa.yaml"
    log_success "HPA 'service-a-hpa' applied (min: 2, max: 10, target CPU: 70%)"

    # ── Step 6: Apply Ingress ──
    separator "Step 6/6: Configuring Ingress"
    kubectl apply -f "${K8S_DIR}/ingress.yaml"
    log_success "Ingress 'fastapi-mastery-ingress' applied"

    # ── Wait for Rollouts ──
    separator "Waiting for Deployments to be Ready"
    log_info "Waiting for service-b rollout..."
    kubectl rollout status deployment/service-b -n "${NAMESPACE}" --timeout=120s
    log_success "service-b is ready ✅"

    log_info "Waiting for service-c rollout..."
    kubectl rollout status deployment/service-c -n "${NAMESPACE}" --timeout=120s
    log_success "service-c is ready ✅"

    log_info "Waiting for service-a rollout..."
    kubectl rollout status deployment/service-a -n "${NAMESPACE}" --timeout=120s
    log_success "service-a is ready ✅"

    # ── Show Status ──
    show_status
}

# ─────────────────────────────────────────────────────────────────────
# Status Function
# ─────────────────────────────────────────────────────────────────────

show_status() {
    separator "Deployment Status"

    log_info "Pods:"
    kubectl get pods -n "${NAMESPACE}" -o wide
    echo ""

    log_info "Services:"
    kubectl get services -n "${NAMESPACE}"
    echo ""

    log_info "Deployments:"
    kubectl get deployments -n "${NAMESPACE}"
    echo ""

    log_info "HPA:"
    kubectl get hpa -n "${NAMESPACE}"
    echo ""

    log_info "Ingress:"
    kubectl get ingress -n "${NAMESPACE}"
    echo ""

    separator "Access Information"
    log_info "For Minikube, access the gateway with:"
    log_info "  minikube service service-a -n ${NAMESPACE}"
    echo ""
    log_info "For kind with Ingress, add to /etc/hosts:"
    log_info "  127.0.0.1 fastapi-mastery.local"
    log_info "Then access: http://fastapi-mastery.local/health"
    echo ""
    log_info "Useful commands:"
    log_info "  kubectl logs -f deployment/service-a -n ${NAMESPACE}"
    log_info "  kubectl logs -f deployment/service-b -n ${NAMESPACE}"
    log_info "  kubectl logs -f deployment/service-c -n ${NAMESPACE}"
    log_info "  kubectl describe pod <pod-name> -n ${NAMESPACE}"
    log_info "  kubectl top pods -n ${NAMESPACE}"
}

# ─────────────────────────────────────────────────────────────────────
# Delete Function
# ─────────────────────────────────────────────────────────────────────

delete_all() {
    separator "Deleting All Resources"

    log_warning "This will delete ALL resources in namespace '${NAMESPACE}'"
    read -p "Are you sure? (y/N): " confirm
    if [[ "${confirm}" != "y" && "${confirm}" != "Y" ]]; then
        log_info "Cancelled."
        exit 0
    fi

    # Deleting the namespace removes EVERYTHING inside it.
    # This is why namespaces are great for cleanup!
    log_info "Deleting namespace '${NAMESPACE}' (and all resources within it)..."
    kubectl delete namespace "${NAMESPACE}" --ignore-not-found
    log_success "All resources deleted."
}

# ─────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────

case "${1:-}" in
    --delete|-d)
        delete_all
        ;;
    --status|-s)
        show_status
        ;;
    --help|-h)
        echo "Usage: $0 [--delete|--status|--help]"
        echo ""
        echo "  (no args)  Deploy all resources to Kubernetes"
        echo "  --delete   Delete all resources (removes namespace)"
        echo "  --status   Show current deployment status"
        echo "  --help     Show this help message"
        ;;
    *)
        deploy
        ;;
esac
