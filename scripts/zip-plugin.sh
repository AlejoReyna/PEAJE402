#!/usr/bin/env bash
# Arma dist/peaje-402.zip limpio y genera dist/peaje-402.zip.sha256.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p dist
rm -f dist/peaje-402.zip dist/peaje-402.zip.sha256

VERSION="$(grep -E '^\s*\*\s*Version:' wordpress-plugin/peaje-402/peaje-402.php | head -n1 | awk '{print $NF}')"
if [[ -z "$VERSION" ]]; then
  echo "No se pudo leer la versión del plugin" >&2
  exit 1
fi

(
  cd wordpress-plugin
  zip -rq ../dist/peaje-402.zip peaje-402 \
    -x 'peaje-402/tests/*' \
       'peaje-402/vendor/*' \
       'peaje-402/composer.*' \
       'peaje-402/phpunit.xml.dist' \
       'peaje-402/.phpunit.result.cache' \
       'peaje-402/.DS_Store' \
       '*/.DS_Store'
)

# Verifica que el ZIP no incluya artefactos de pruebas ni dependencias de desarrollo
if unzip -l dist/peaje-402.zip | grep -Eq 'peaje-402/(tests|vendor|composer\.|phpunit\.xml|\.git)'; then
  echo "ERROR: dist/peaje-402.zip contiene archivos prohibidos" >&2
  exit 1
fi

if command -v shasum >/dev/null 2>&1; then
  shasum -a 256 dist/peaje-402.zip > dist/peaje-402.zip.sha256
else
  sha256sum dist/peaje-402.zip > dist/peaje-402.zip.sha256
fi
echo "dist/peaje-402.zip (v${VERSION})"
cat dist/peaje-402.zip.sha256
