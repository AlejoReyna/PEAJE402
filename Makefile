.PHONY: demo demo-reset demo-stop package preflight verify test-python test-php test-cdk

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
