#!/usr/bin/env bash
# =====================================================================
# Proto Compilation Script
# =====================================================================
#
# This script compiles .proto files into Python code using the protoc
# compiler (via grpc_tools). It generates two files:
#
#   inventory_pb2.py       — Message classes (StockRequest, StockResponse, etc.)
#                            These are Python classes with serialization methods.
#
#   inventory_pb2_grpc.py  — gRPC stubs and servicers:
#                            - InventoryServiceStub: Client-side stub
#                            - InventoryServiceServicer: Server-side interface
#                            - add_InventoryServiceServicer_to_server: Registration
#
# When to re-run this script:
#   - After modifying inventory.proto
#   - When setting up a new development environment
#   - During Docker build (see Dockerfile)
#
# The generated files should be committed to version control so that
# other services (Service A) can import them without running protoc.
# In larger projects, you'd publish the generated code as a package
# or use a monorepo with shared proto definitions.
# =====================================================================

set -euo pipefail  # Exit on error, undefined vars, and pipe failures.

# Determine the script's directory (works even when called from elsewhere).
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROTO_DIR="${SCRIPT_DIR}/proto"

echo "══════════════════════════════════════════════════════════════"
echo "  Compiling Protocol Buffers"
echo "══════════════════════════════════════════════════════════════"
echo ""
echo "  Proto directory: ${PROTO_DIR}"
echo "  Proto file:      ${PROTO_DIR}/inventory.proto"
echo ""

# Check that the proto file exists.
if [ ! -f "${PROTO_DIR}/inventory.proto" ]; then
    echo "ERROR: ${PROTO_DIR}/inventory.proto not found!"
    exit 1
fi

# Run the protoc compiler via grpc_tools.
# This is the Python-native way to compile protos (no separate protoc install needed).
#
# Arguments:
#   -m grpc_tools.protoc    — Use the protoc bundled with grpcio-tools
#   --proto_path=proto      — Where to find .proto files (import path root)
#   --python_out=proto      — Output directory for message classes (*_pb2.py)
#   --grpc_python_out=proto — Output directory for gRPC stubs (*_pb2_grpc.py)
#   proto/inventory.proto   — The .proto file to compile
#
# The output files are placed in the same directory as the .proto file
# so that Python imports work naturally:
#   from proto import inventory_pb2
#   from proto import inventory_pb2_grpc
cd "${SCRIPT_DIR}"

python -m grpc_tools.protoc \
    --proto_path=proto \
    --python_out=proto \
    --grpc_python_out=proto \
    proto/inventory.proto

# Create __init__.py if it doesn't exist (makes proto/ a Python package).
touch "${PROTO_DIR}/__init__.py"

echo "  ✅ Generated files:"
echo "     - ${PROTO_DIR}/inventory_pb2.py"
echo "     - ${PROTO_DIR}/inventory_pb2_grpc.py"
echo ""
echo "══════════════════════════════════════════════════════════════"
echo "  Done! Proto compilation successful."
echo "══════════════════════════════════════════════════════════════"
