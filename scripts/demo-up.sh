#!/usr/bin/env bash
# Levanta todo el entorno local aislado de Peaje 402 (idempotente).
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck disable=SC1091
source scripts/demo-secrets.sh

PROJECT="peaje402-demo"
COMPOSE="docker compose -p ${PROJECT} -f docker-compose.demo.yml"
VENV_PY="${PEAJE402_PYTHON:-.venv/bin/python}"
PID_FILE=".demo-state/demo-server.pid"
LOG_FILE=".demo-state/demo-server.log"

if [[ ! -x "$VENV_PY" ]]; then
  echo "Creando entorno virtual Python aislado en .venv..."
  PY_BIN="$(command -v python3.12 || command -v python3)"
  "$PY_BIN" -m venv .venv
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r backend/requirements-dev.txt -r backend/requirements.txt
  .venv/bin/pip install -q -e "agent[mcp,dev]"
  VENV_PY=".venv/bin/python"
fi

echo "1/4 Empaquetando dist/peaje-402.zip..."
bash scripts/zip-plugin.sh

echo "2/4 Levantando MariaDB, DynamoDB Local, backend y WordPress real..."
BUILD_FLAG="--build"
if [[ "${PEAJE402_NO_BUILD:-}" == "1" ]]; then BUILD_FLAG="--no-build"; fi  # imagen ya construida (redes con proxy)
${COMPOSE} up -d ${BUILD_FLAG} --wait

echo "3/4 Instalando dist/peaje-402.zip y sembrando artículos en WordPress real..."
bash scripts/seed-wordpress.sh

echo "4/4 Levantando aplicación interactiva /demo en http://127.0.0.1:8400/demo ..."
mkdir -p .demo-state
if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
  kill "$(cat "$PID_FILE")" 2>/dev/null || true
  sleep 0.5
fi

nohup "$VENV_PY" -m demo.server --host 127.0.0.1 --port 8400 \
  --catalog "$(pwd)/.demo-state/catalog.json" \
  --sim-control-token "${PEAJE402_SIM_TOKEN}" \
  >"$LOG_FILE" 2>&1 </dev/null &
echo $! > "$PID_FILE"

for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8400/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.4
done

if ! curl -fsS http://127.0.0.1:8400/health >/dev/null 2>&1; then
  echo "ERROR: /demo no respondió /health. Revisa $LOG_FILE" >&2
  cat "$LOG_FILE" >&2 || true
  exit 1
fi

echo ""
echo "=================================================================="
echo "Peaje 402 listo (Simulación · sin movimiento de dinero)"
echo "  Demo interactiva (jurado):  http://127.0.0.1:8400/demo"
echo "  WordPress real (blog):      http://127.0.0.1:8401/"
echo "  Panel WordPress (editor):   http://127.0.0.1:8401/wp-admin/admin.php?page=peaje402"
echo "  Backend local (salud):      http://127.0.0.1:8402/health"
echo "  Plugin ZIP:                 $(pwd)/dist/peaje-402.zip"
echo "=================================================================="
