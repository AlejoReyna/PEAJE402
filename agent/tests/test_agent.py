import base64
import json
import os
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
    return tmp_path


def test_config_roundtrip_and_permissions(home):
    path = Config(api_url="https://api.test", agent_key='pk_agent_"raro"', phone="******5678").save()
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    cfg = load_config()
    assert cfg.agent_key == 'pk_agent_"raro"' and cfg.max_article == "10.00"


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
    with pytest.raises(engine.PeajeError):
        engine.cents("5.001")


def test_refuses_other_backend(monkeypatch):
    peaje = engine.Peaje(Config(api_url="https://api.mio", agent_key="pk_agent_x"))
    option = dict(OPTION, extra={"request_endpoint": "https://api.otro/agents/request"})
    with pytest.raises(engine.PeajeError, match="otro backend"):
        peaje._topup(option, 500)


def test_mcp_server_builds():
    pytest.importorskip("mcp")
    from peaje402 import mcp_server

    assert mcp_server.build() is not None
