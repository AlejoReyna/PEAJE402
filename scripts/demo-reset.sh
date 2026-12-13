#!/usr/bin/env bash
# Reinicia únicamente el escenario ficticio de Peaje 402 (DynamoDB local + sesiones de demo + re-siembra).
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck disable=SC1091
source scripts/demo-secrets.sh

SIM_TOKEN="${PEAJE402_SIM_TOKEN}"

if curl -fsS http://127.0.0.1:8402/health >/dev/null 2>&1; then
  echo "Reiniciando tabla DynamoDB local y simulador pey..."
  curl -fsS -X POST -H "X-Peaje-Sim-Token: ${SIM_TOKEN}" http://127.0.0.1:8402/_sim/reset >/dev/null
fi

# Re-siembra idempotente (reconecta sitio en DynamoDB limpia y restaura los 3 artículos con sus precios)
bash scripts/demo-up.sh
echo "Escenario ficticio de Peaje 402 reiniciado limpiamente."
