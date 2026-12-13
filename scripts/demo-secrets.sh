#!/usr/bin/env bash
# Genera (una sola vez) credenciales sintéticas y locales para la demo en .demo-state/demo.env (0600).
# Nunca hay contraseñas fijas en el repositorio: cada máquina tiene las suyas.
# Uso: source scripts/demo-secrets.sh   (exporta las variables en el shell actual)
set -euo pipefail
_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
_state="${_root}/.demo-state"
_env="${_state}/demo.env"

if [[ ! -f "${_env}" ]]; then
  ( umask 077
    mkdir -p "${_state}"
    _rand() { python3 -c "import secrets,sys; print(secrets.token_urlsafe(int(sys.argv[1])))" "$1"; }
    _whsec() { python3 -c "import secrets,base64; print('whsec_' + base64.b64encode(secrets.token_bytes(24)).decode())"; }
    {
      echo "# Credenciales sintéticas SOLO para la demo local. No son de producción. Se regeneran borrando este archivo."
      echo "WP_DB_PASSWORD=$(_rand 24)"
      echo "WP_DB_ROOT_PASSWORD=$(_rand 24)"
      echo "PEAJE402_REG_TOKEN=reg_$(_rand 24)"
      echo "PEAJE402_SIM_TOKEN=sim_$(_rand 24)"
      echo "PEAJE_DEMO_WHSEC=$(_whsec)"
      echo "WP_DEMO_ADMIN_PASSWORD=$(_rand 18)"
    } > "${_env}"
  )
  echo "Credenciales locales sintéticas generadas en .demo-state/demo.env (permisos 0600)."
fi
chmod 700 "${_state}" 2>/dev/null || true
chmod 600 "${_env}"
set -a
# shellcheck disable=SC1090
source "${_env}"
set +a
