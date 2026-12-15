#!/usr/bin/env bash
# Arranque de la demo pública en la instancia EC2 (lo ejecuta el user data de CDK como root).
# Uso: bash deploy/cloud-demo/bootstrap.sh <dominio-público-de-CloudFront>
# No usa llaves reales: genera credenciales sintéticas en .demo-state/demo.env (0600).
set -euo pipefail
cd "$(dirname "$0")/../.."
HOST="${1:?falta el dominio público (por ejemplo d123.cloudfront.net)}"
if [[ ! "${HOST}" =~ ^[a-z0-9.-]+$ ]]; then
  echo "Dominio inválido: ${HOST}" >&2
  exit 1
fi

export PEAJE_PUBLIC_HOST="${HOST}"
export PEAJE_COMPOSE_PROJECT="peaje402-cloud"
export PEAJE_COMPOSE_FILE="deploy/cloud-demo/docker-compose.cloud.yml"
export PEAJE_WP_URL="https://${HOST}"
export PEAJE_API_PUBLIC="https://${HOST}/api"
COMPOSE="docker compose -p ${PEAJE_COMPOSE_PROJECT} -f ${PEAJE_COMPOSE_FILE}"

# shellcheck disable=SC1091
source scripts/demo-secrets.sh

echo "1/4 Empaquetando el plugin..."
bash scripts/zip-plugin.sh

echo "2/4 Levantando MariaDB, DynamoDB Local, backend y WordPress..."
${COMPOSE} up -d --build --wait db dynamodb backend wordpress

echo "3/4 Instalando el plugin y sembrando los artículos de Crónica Regia..."
bash scripts/seed-wordpress.sh
chown 65534:65534 .demo-state/catalog.json
chmod 600 .demo-state/catalog.json

echo "4/4 Levantando /demo y el proxy..."
${COMPOSE} --profile app up -d --wait demo proxy

echo "Demo pública lista en https://${HOST}/demo (simulación, sin movimiento de dinero)."
