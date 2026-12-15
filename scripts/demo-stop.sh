#!/usr/bin/env bash
# Detiene el entorno local aislado de Peaje 402 sin eliminar volúmenes ajenos.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck disable=SC1091
source scripts/demo-secrets.sh

PID_FILE=".demo-state/demo-server.pid"
if [[ -f "$PID_FILE" ]]; then
  PID="$(cat "$PID_FILE")"
  if kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null || true
  fi
  rm -f "$PID_FILE"
fi

docker compose -p peaje402-demo -f docker-compose.demo.yml down
echo "Entorno local de Peaje 402 detenido (volúmenes conservados)."
