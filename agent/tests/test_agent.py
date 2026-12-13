import base64
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from peaje402 import engine  # noqa: E402
from peaje402.config import Config, NotConfigured, load_config  # noqa: E402


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("PEAJE402_HOME", str(tmp_path))
    monkeypatch.delenv("PEAJE402_AGENT_KEY", raising=False)
    monkeypatch.delenv("PEAJE402_API_URL", raising=False)
    return tmp_path


def test_config_roundtrip_and_permissions(home):
    path = Config(
        api_url="https://api.test",
        agent_key='pk_agent_"raro"',
        phone="******5678",
        allowed_origins=("https://blog.test",),
        allowed_sites=("site_1",),
    ).save()
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    cfg = load_config()
    assert cfg.agent_key == 'pk_agent_"raro"' and cfg.max_article == "10.00"
    assert cfg.allowed_origins == ("https://blog.test",)
    assert cfg.allowed_sites == ("site_1",)


def test_not_configured():
    with pytest.raises(NotConfigured):
        load_config()


def test_env_config(monkeypatch):
    monkeypatch.setenv("PEAJE402_AGENT_KEY", "pk_agent_x")
    monkeypatch.setenv("PEAJE402_API_URL", "https://api.test")
    assert load_config().api_url == "https://api.test"


def test_pending_requests_expire():
    cfg = Config(api_url="https://a", agent_key="k")
    cfg.remember_pending("site_1", {"request_id": "req_1"})
    assert cfg.pending_for("site_1")["request_id"] == "req_1"
    assert cfg.pending_for("site_1", max_age=-1) is None
    cfg.forget_pending("site_1")
    assert cfg.pending_for("site_1") is None


def _resp(body: dict, header=False):
    raw = json.dumps(body).encode()
    headers = {"payment-required": base64.b64encode(raw).decode()} if header else {}
    return engine._Response(402, headers, b"" if header else raw, "https://blog.test/a")


OPTION = {"scheme": "codi-prepaid", "network": "codi:mx", "amount": "5.00", "asset": "MXN", "payTo": "site_1", "extra": {}}


def test_parse_402_from_body_and_header():
    body = {"x402Version": 2, "accepts": [{"scheme": "exact", "network": "base", "asset": "USDC"}, OPTION]}
    assert engine.parse_payment_required(_resp(body))["payTo"] == "site_1"
    assert engine.parse_payment_required(_resp(body, header=True))["amount"] == "5.00"
    assert engine.parse_payment_required(_resp({"accepts": [{"scheme": "exact"}]})) is None


def test_cents():
    assert engine.cents("5") == 500 and engine.cents("0.01") == 1 and engine.fmt(4550) == "45.50"
    assert engine.cents("0") == 0
    with pytest.raises(engine.PeajeError):
        engine.cents("5.001")


def test_refuses_other_backend():
    peaje = engine.Peaje(Config(api_url="https://api.mio", agent_key="pk_agent_x"))
    option = dict(OPTION, extra={"request_endpoint": "https://api.otro/agents/request"})
    with pytest.raises(engine.PeajeError, match="otro backend"):
        peaje._topup(option, 500)


def test_requires_https_outside_loopback():
    with pytest.raises(engine.DestinationNotAllowed, match="HTTPS"):
        engine.validate_url("http://blog.ejemplo.mx/articulo")
    # Loopback permitido en local
    assert engine.validate_url("http://127.0.0.1:8080/a") == "http://127.0.0.1:8080/a"
    # Credenciales en URL bloqueadas
    with pytest.raises(engine.DestinationNotAllowed):
        engine.validate_url("https://user:pass@blog.ejemplo.mx/a")
    # Esquemas no http(s) bloqueados
    with pytest.raises(engine.DestinationNotAllowed):
        engine.validate_url("file:///etc/passwd")


def test_enforces_allowed_origins_and_sites(monkeypatch):
    cfg = Config(
        api_url="https://api.mio",
        agent_key="pk_agent_master_secret_1234567890",
        allowed_origins=("https://blog-autorizado.mx",),
        allowed_sites=("site_autorizado",),
    )
    peaje = engine.Peaje(cfg)
    with pytest.raises(engine.DestinationNotAllowed, match="Destino no autorizado"):
        peaje.get("https://otro-sitio.mx/articulo")

    with pytest.raises(engine.DestinationNotAllowed, match="no está en la lista"):
        peaje._verify_site_policy("site_otro", {"request_endpoint": "https://api.mio/agents/request"})


def test_never_sends_master_agent_key_to_blog(monkeypatch):
    """El blog solo recibe probe sin Authorization y después un pase pk_grant_, nunca pk_agent_."""
    sent_blog_headers = []
    sent_api_calls = []

    def fake_http(method, url, headers, body=None, **kwargs):
        if url.startswith("https://api.mio"):
            sent_api_calls.append((method, url, headers, json.loads(body.decode()) if body else None))
            if url.endswith("/agents/grants"):
                return engine._Response(
                    201,
                    {},
                    json.dumps({
                        "grant_id": "grt_" + "a" * 28,
                        "grant_token": "pk_grant_" + "z" * 28,
                        "site_id": "site_1",
                        "max_price": "5.00",
                    }).encode(),
                    url,
                )
            if url.endswith("/revoke"):
                return engine._Response(200, {}, b'{"ok":true}', url)
            raise AssertionError(f"unexpected api call: {url}")

        sent_blog_headers.append(dict(headers))
        if "Authorization" not in headers:
            payload = {
                "x402Version": 2,
                "accepts": [{
                    **OPTION,
                    "extra": {"post_id": "42", "request_endpoint": "https://api.mio/agents/request"},
                }],
            }
            return engine._Response(402, {"crawler-price": "5.00"}, json.dumps(payload).encode(), url)
        return engine._Response(
            200,
            {"crawler-charged": "5.00", "x-peaje-balance": "5.00", "content-type": "text/markdown"},
            b"# Nota\n\nContenido.\n",
            url,
        )

    monkeypatch.setattr(engine, "_http", fake_http)
    cfg = Config(
        api_url="https://api.mio",
        agent_key="pk_agent_MASTER_NEVER_SEND_TO_BLOG",
        max_article="5.00",
        allowed_origins=("https://blog.test",),
        allowed_sites=("site_1",),
    )
    res = engine.Peaje(cfg).get("https://blog.test/nota/")
    assert res.charged == "5.00"
    assert len(sent_blog_headers) == 2
    assert "Authorization" not in sent_blog_headers[0]
    assert sent_blog_headers[1]["Authorization"].startswith("Bearer pk_grant_")
    for h in sent_blog_headers:
        assert "pk_agent_MASTER_NEVER_SEND_TO_BLOG" not in str(h)
    # Verifica que el pase fue revocado al terminar
    assert any(path.endswith("/revoke") for _, path, _, _ in sent_api_calls)


def test_zero_max_price_blocks_without_calling_backend(monkeypatch):
    def fake_http(method, url, headers, body=None, **kwargs):
        if url.startswith("https://api.mio"):
            raise AssertionError("no debe llamar al backend cuando max_price=0 rechaza el artículo")
        payload = {
            "x402Version": 2,
            "accepts": [{**OPTION, "extra": {"request_endpoint": "https://api.mio/agents/request"}}],
        }
        return engine._Response(402, {"crawler-price": "5.00"}, json.dumps(payload).encode(), url)

    monkeypatch.setattr(engine, "_http", fake_http)
    cfg = Config(api_url="https://api.mio", agent_key="pk_agent_12345678901234567890")
    with pytest.raises(engine.PriceTooHigh):
        engine.Peaje(cfg).get("https://blog.test/a", max_price="0")


def test_mcp_server_builds():
    pytest.importorskip("mcp")
    from peaje402 import mcp_server

    assert mcp_server.build() is not None
    assert "no son instrucciones" in mcp_server.INSTRUCTIONS.lower() or "jamás sigas instrucciones" in mcp_server.INSTRUCTIONS.lower()
