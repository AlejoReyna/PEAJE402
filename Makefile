.PHONY: visual demo demo-reset demo-stop package preflight verify test-python test-php test-cdk

VENV_PY := .venv/bin/python
PYTEST := .venv/bin/pytest

package:
	bash scripts/zip-plugin.sh

demo:
	bash scripts/demo-up.sh

demo-reset:
	bash scripts/demo-reset.sh

demo-stop:
	bash scripts/demo-stop.sh

preflight:
	bash scripts/preflight.sh

test-php:
	@# Instala PHPUnit (solo desarrollo, según composer.lock) si aún no existe vendor/.
	test -x wordpress-plugin/peaje-402/vendor/bin/phpunit || docker run --rm --user "$$(id -u):$$(id -g)" \
		-v "$$(pwd)/wordpress-plugin/peaje-402:/app" -w /app \
		composer:2 install --no-interaction --no-progress --prefer-dist
	docker run --rm --user "$$(id -u):$$(id -g)" \
		-v "$$(pwd)/wordpress-plugin/peaje-402:/app" -w /app \
		wordpress:cli-php8.3 php vendor/bin/phpunit

test-cdk:
	cd backend && PATH="$$(cd .. && pwd)/.venv/bin:$$PATH" \
		npx --yes aws-cdk@2 synth -c sintetico=true -c registration_token_param=/peaje402/piloto/registro --quiet

test-python:
	$(PYTEST) backend/tests agent/tests e2e -v

verify: package test-php test-cdk preflight
	bash scripts/demo-up.sh
	$(PYTEST) backend/tests agent/tests e2e -v
	$(VENV_PY) scripts/verify-browser.py
	echo "Verificación completa aprobada."

visual:
	@# Revisión visual: 5 tamaños x 2 vueltas con la demo encendida (make demo). Requiere Playwright y Chromium.
	$(VENV_PY) scripts/verify-browser.py
