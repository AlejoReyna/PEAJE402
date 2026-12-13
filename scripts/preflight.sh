#!/usr/bin/env bash
# Verificación previa a producción SIN acceso real a AWS ni pey (nunca despliega ni cobra).
set -euo pipefail
cd "$(dirname "$0")/.."

echo "=== Preflight Peaje 402 (sin acceso productivo ni despliegues) ==="

echo "1. Verificando paquete ZIP y checksum SHA-256..."
bash scripts/zip-plugin.sh
(cd dist && if command -v shasum >/dev/null; then shasum -a 256 -c peaje-402.zip.sha256; else sha256sum -c peaje-402.zip.sha256; fi)

echo "2. Verificando que la plantilla de configuración no contiene secretos reales..."
test -f .env.production.example
if grep -Eq 'sk_live_|whsec_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}' .env.production.example; then
  echo "ERROR: .env.production.example parece contener una credencial real" >&2
  exit 1
fi

echo "3. Sintetizando CDK de ambos entornos con contexto sintético (sin deploy, sin credenciales)..."
(
  cd backend
  PATH="$(cd .. && pwd)/.venv/bin:$PATH" \
    npx --yes aws-cdk@2 synth \
      -c sintetico=true \
      -c registration_token_param=/peaje402/piloto/registro \
      --quiet
)

echo "4. Auditando plantilla CloudFormation sintetizada (cero modo centavos, cero /dev/pey, cero secretos en claro)..."
TEMPLATE="backend/cdk.out/Peaje402Piloto.template.json"
test -f "backend/cdk.out/Peaje402DemoPublica.template.json"
test -f "$TEMPLATE"
if grep -Eq 'DEMO_CENT_MODE|/dev/pey|PEY_MODE|ALLOW_OPEN_REGISTRATION|ALLOW_PLAIN_CRYPTO' "$TEMPLATE"; then
  echo "ERROR: La plantilla productiva contiene banderas o rutas de simulación" >&2
  exit 1
fi

echo "5. Ejecutando pruebas de infraestructura y seguridad..."
.venv/bin/pytest backend/tests/test_infra.py backend/tests/test_cdk.py backend/tests/test_hardening.py agent/tests/test_agent.py -q

echo "=== Preflight APROBADO (listo para relevo productivo con autorización posterior) ==="
