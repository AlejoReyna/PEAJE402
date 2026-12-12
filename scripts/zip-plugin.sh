#!/usr/bin/env bash
# Arma dist/peaje-402.zip listo para subir en WordPress > Plugins > Añadir nuevo > Subir plugin.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p dist
rm -f dist/peaje-402.zip
cd wordpress-plugin
zip -rq ../dist/peaje-402.zip peaje-402 \
  -x 'peaje-402/tests/*' 'peaje-402/vendor/*' 'peaje-402/composer.*' 'peaje-402/phpunit.xml.dist' 'peaje-402/.phpunit.result.cache'
echo "dist/peaje-402.zip"
