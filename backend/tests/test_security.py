"""Seguridad del backend en modo producción (sin rutas ni atajos de simulación)."""
from __future__ import annotations

import pytest

from helpers import call, signed
from peaje.api import App
from peaje.crypto import PlainCryptoForTests
from peaje.pey import MockPey
from peaje.service import Service, Settings
from peaje.store import Store


@pytest.fixture
def prod_app(ddb):
    MockPey.reset()
    settings = Settings(public_url="https://api.test", environment="production", registration_token="tok_sintetico")
    return App(Service(Store("peaje402", ddb), MockPey(), PlainCryptoForTests(), settings))


def _register(app):
    status, site = call(app, "POST", "/sites", {"name": "Blog", "url": "https://blog.test", "pey_api_key": "k",
                                                "webhook_secret": "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"},
                        {"x-peaje-registration-token": "tok_sintetico"})
    assert status == 201, site
    return site


def test_registration_is_closed_without_token(prod_app):
    status, body = call(prod_app, "POST", "/sites", {"name": "x", "url": "https://x.test", "pey_api_key": "k"})
    assert status == 401 and body["error"] == "registration_closed"


def test_production_rejects_http_site_url(prod_app):
    status, body = call(prod_app, "POST", "/sites", {"name": "x", "url": "http://x.test", "pey_api_key": "k"},
                        {"x-peaje-registration-token": "tok_sintetico"})
    assert status == 400


def test_production_rejects_master_agent_key_at_blog(prod_app):
    site = _register(prod_app)
    status, agent = call(prod_app, "POST", "/agents", {"phone": "8112345678"})
    status, out = signed(prod_app, site, "POST", "/charge",
                         {"account_key": agent["agent_key"], "post_id": "1", "price": "5.00"})
    assert out == {"ok": False, "reason": "master_key_not_allowed"}


def test_responses_carry_correlation_id_and_no_secrets(prod_app):
    resp = prod_app.dispatch("GET", "/health", {}, b"")
    assert resp["headers"]["x-peaje-correlation-id"].startswith("c_")
    resp = prod_app.dispatch("POST", "/charge", {"x-peaje-site": "site_" + "0" * 28}, b"{}")
    assert resp["statusCode"] == 404 and "correlation_id" in resp["body"]


def test_production_health_has_no_simulation_label(prod_app):
    status, body = call(prod_app, "GET", "/health")
    assert body["simulation"] is False and body["simulation_label"] == "" and body["registration_open"] is False
