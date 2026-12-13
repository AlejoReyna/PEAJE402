#!/usr/bin/env bash
# Instala WordPress real (idempotente), instala dist/peaje-402.zip y siembra los 3 artículos de Monterrey.
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PEAJE_COMPOSE_PROJECT:-peaje402-demo}"
COMPOSE_FILE="${PEAJE_COMPOSE_FILE:-docker-compose.demo.yml}"
COMPOSE="docker compose -p ${PROJECT} -f ${COMPOSE_FILE}"
# Local por defecto; la demo pública (deploy/cloud-demo) pasa su dominio HTTPS.
WP_URL="${PEAJE_WP_URL:-http://127.0.0.1:8401}"
API_PUBLIC="${PEAJE_API_PUBLIC:-http://127.0.0.1:8402}"

# shellcheck disable=SC1091
source scripts/demo-secrets.sh

wpcli() {
  ${COMPOSE} run --rm --no-deps wpcli wp "$@"
}

if ! wpcli core is-installed >/dev/null 2>&1; then
  echo "Instalando WordPress limpio en ${WP_URL} ..."
  wpcli core install \
    --url="${WP_URL}" \
    --title="Crónica Regia · Demo Peaje 402" \
    --admin_user="editor_demo" \
    --admin_password="${WP_DEMO_ADMIN_PASSWORD}" \
    --admin_email="editor@cronica-regia.ejemplo" \
    --skip-email
fi

# Enlaces permanentes y preservación de Authorization en Apache
wpcli option update blogdescription "Medio local ficticio de Monterrey · Demo Peaje 402" >/dev/null
wpcli rewrite structure '/%year%/%monthnum%/%postname%/' --hard >/dev/null
wpcli rewrite flush --hard >/dev/null

# Asegura que Apache pase el encabezado Authorization a PHP en todas las rutas
${COMPOSE} exec -T wordpress bash -c '
  HT=/var/www/html/.htaccess
  touch "$HT"
  if ! grep -q "HTTP_AUTHORIZATION" "$HT"; then
    printf "\n# Peaje 402: pasar cabecera Authorization a PHP\nSetEnvIf Authorization \"(.*)\" HTTP_AUTHORIZATION=\$1\n" >> "$HT"
  fi
  chown www-data:www-data "$HT"
'

# Instala el ZIP empaquetado (dist/peaje-402.zip), nunca una carpeta de desarrollo montada
echo "Instalando plugin desde dist/peaje-402.zip ..."
wpcli plugin install /opt/peaje-dist/peaje-402.zip --force --activate

# Conecta con el backend local y siembra los 3 artículos de Monterrey
echo "Sembrando artículos editoriales y conectando el plugin al backend..."
# El catálogo (con el secreto del sitio local) sale por stdout en una línea marcada y se guarda
# aquí con permisos 0600; el contenedor ya no necesita escribir en una carpeta del host.
SEED_OUT="$(${COMPOSE} run --rm --no-deps -T \
  -e PEAJE_WP_BACKEND_INTERNAL="http://backend:8402" \
  -e PEAJE_WP_BACKEND_PUBLIC="${API_PUBLIC}" \
  -e PEAJE402_REG_TOKEN \
  -e PEAJE_DEMO_WHSEC \
  wpcli wp eval-file /opt/peaje-scripts/seed-wordpress.php)"
grep -v '^PEAJE_CATALOG ' <<<"${SEED_OUT}" || true
CATALOG_B64="$(grep '^PEAJE_CATALOG ' <<<"${SEED_OUT}" | tail -1 | cut -d' ' -f2)"
if [[ -z "${CATALOG_B64}" ]]; then
  echo "ERROR: la siembra no devolvió el catálogo." >&2
  exit 1
fi
( umask 077; python3 -c "import base64,sys; sys.stdout.write(base64.b64decode(sys.argv[1]).decode())" "${CATALOG_B64}" > .demo-state/catalog.json )
chmod 600 .demo-state/catalog.json
echo "WordPress real listo en ${WP_URL}/"
