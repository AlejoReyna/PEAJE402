from helpers import bearer, call, new_agent, register, signed, topup, webhook_call

from peaje.pey import MockPey
from peaje.service import SIMULATION_LABEL


def charge(app, site, agent_key, post="101", price="5.00", **extra):
    return signed(app, site, "POST", "/charge", {"account_key": agent_key, "post_id": post, "price": price,
                                                 "title": "Artículo", **extra})


def test_health(app):
    status, data = call(app, "GET", "/health")
    assert status == 200
    assert data["ok"] is True
    assert data["simulation"] is True
    assert data["simulation_label"] == SIMULATION_LABEL
    assert "demo_cent_mode" not in data


def test_register_site_returns_secret_and_webhook_url(app):
    site = register(app)
    assert site["site_id"].startswith("site_") and site["site_secret"].startswith("ss_")
    assert site["webhook_url"] == f"https://api.test/webhooks/pey/{site['site_id']}"


def test_registration_token(app, service):
    service.settings.allow_open_registration = False
    service.settings.registration_token = "abc"
    status, _ = call(app, "POST", "/sites", {"name": "x", "url": "https://x", "pey_api_key": "k"})
    assert status == 401
    status, _ = call(app, "POST", "/sites", {"name": "x", "url": "https://x", "pey_api_key": "k"},
                     {"X-Peaje-Registration-Token": "abc"})
    assert status == 201


def test_agent_full_flow(app):
    site = register(app)
    agent = new_agent(app)
    key = agent["agent_key"]

    # Sin bolsillo: el sitio debe responder 402
    status, out = charge(app, site, key)
    assert status == 200 and out == {"ok": False, "reason": "no_pocket", "balance": "0.00", "kind": "agent",
                                     "pocket_topup": "10.00"}

    req, view, tx = topup(app, site, agent)
    assert MockPey.pushes[tx]["amount_cents"] == 1000 and MockPey.pushes[tx]["phone"] == "8112345678"
    assert MockPey.pushes[tx]["api_key"] == "pey_test_key"  # la llave del dueño del sitio
    assert view["status"] == "PAID" and view["balance"] == "10.00"

    status, out = charge(app, site, key)
    assert out["ok"] and out["charged"] == "5.00" and out["balance"] == "5.00"

    # Releer es gratis y se registra en el panel del editor
    status, out = charge(app, site, key)
    assert out["ok"] and out["charged"] == "0.00" and out["already_paid"] and out["balance"] == "5.00"

    status, me = call(app, "GET", "/agents/me", headers=bearer(agent))
    assert me["pockets"][0]["balance"] == "5.00" and me["today_spent"] == "5.00" and me["phone"].endswith("5678")

    status, stats = signed(app, site, "GET", "/sites/me/stats")
    assert stats["agents"] == {"total": "5.00", "charges": 1, "rereads": 1}
    assert stats["topups"] == {"total": "10.00", "count": 1}
    assert stats["pending_balance"] == "5.00"
    assert sorted(m["type"] for m in stats["recent"]) == ["charge", "reread", "topup"]


def test_pending_push_does_not_credit(app):
    site, agent = register(app), new_agent(app)
    req, view, _ = topup(app, site, agent, approve=False)
    assert view["status"] == "PENDING"
    assert charge(app, site, agent["agent_key"])[1]["reason"] == "no_pocket"


def test_pockets_are_per_site(app):
    a, b = register(app, name="A"), register(app, name="B")
    agent = new_agent(app)
    topup(app, a, agent)
    assert charge(app, a, agent["agent_key"])[1]["ok"]
    assert charge(app, b, agent["agent_key"])[1]["reason"] == "no_pocket"


def test_insufficient_and_limits(app):
    site = register(app)
    agent = new_agent(app, pocket="12", max_balance="20", max_article="10", daily_cap="15")
    topup(app, site, agent)
    key = agent["agent_key"]
    assert charge(app, site, key, post="1", price="11")[1]["reason"] == "over_max_article"
    assert charge(app, site, key, post="1", price="8")[1]["charged"] == "8.00"
    # $8 + $8 = $16 > tope diario $15: debe negar por daily_cap antes de pedir recarga
    assert charge(app, site, key, post="2", price="8")[1]["reason"] == "daily_cap"
    # $8 + $7 = $15 <= tope diario, pero saldo es $4 < $7: aquí sí falta bolsillo
    assert charge(app, site, key, post="2", price="7")[1]["reason"] == "insufficient_pocket"
    # recarga otra vez: ahora sí alcanza para $7, y $8 sigue frenado por tope diario
    topup(app, site, agent)
    assert charge(app, site, key, post="3", price="8")[1]["reason"] == "daily_cap"
    assert charge(app, site, key, post="2", price="7")[1]["charged"] == "7.00"
    assert charge(app, site, key, post="3", price="5", max_price="4")[1]["reason"] == "over_max_price"


def test_bad_signature_rejected(app):
    site = register(app)
    forged = dict(site, site_secret="ss_wrong")
    status, out = signed(app, forged, "POST", "/charge", {"account_key": "x", "post_id": "1", "price": "5"})
    assert status == 401 and out["error"] == "bad_signature"


def test_webhook_credits_once(app):
    site, agent = register(app), new_agent(app)
    req, view, tx = topup(app, site, agent, approve=False)
    MockPey.approve(tx)  # el banco aprobó: pey confirma PAID en GET /transaction/{id}
    event = MockPey.webhook_payload(tx)
    status, out = webhook_call(app, site, event)
    assert status == 200 and out["credited"] is True
    status, out = webhook_call(app, site, event)
    assert out["credited"] is False
    status, view = call(app, "GET", f"/agents/request/{req['request_id']}", headers=bearer(agent))
    assert view["status"] == "PAID" and view["balance"] == "10.00"


def test_webhook_rejects_bad_signature_and_mismatch(app, monkeypatch):
    from helpers import pey_lookup_down

    pey_lookup_down(monkeypatch)  # sin consulta a pey, el importe del evento decide
    site, agent = register(app), new_agent(app)
    _, _, tx = topup(app, site, agent, approve=False)
    event = MockPey.webhook_payload(tx)
    event["status"] = "PAID"
    assert webhook_call(app, site, event, secret="whsec_" + "QUJD" * 8)[0] == 401
    status, out = webhook_call(app, site, dict(event, amount=1))
    assert out["credited"] is False
    assert out["status"] == "AMOUNT_MISMATCH"
    assert charge(app, site, agent["agent_key"])[1]["reason"] == "no_pocket"


def test_webhook_from_other_site_ignored(app):
    a, b = register(app, name="A"), register(app, name="B")
    agent = new_agent(app)
    _, _, tx = topup(app, a, agent, approve=False)
    status, out = webhook_call(app, b, {"type": "codi.pn.payment_received", "transactionId": tx, "amount": 50})
    assert out.get("ignored") is True


def test_webhook_without_secret(app):
    site = register(app, webhook_secret="")
    status, out = webhook_call(app, site, {"type": "codi.pn.payment_received"})
    assert status == 401 and out["error"] == "webhook_not_configured"


def test_push_rate_limit(app):
    site = register(app)
    # 3 distintos sitios/agentes con el mismo celular para no reutilizar la misma intención abierta
    for i in range(3):
        ag = new_agent(app, max_balance="200")
        assert call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(ag))[0] == 202
    ag4 = new_agent(app)
    status, out = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(ag4))
    assert status == 429 and out["error"] == "too_many_pushes"


def test_reader_flow(app):
    site = register(app)
    status, req = signed(app, site, "POST", "/readers/request", {"phone": "+52 81 1234 5678", "amount": "50"})
    assert status == 202
    tx = next(iter(MockPey.pushes))
    MockPey.approve(tx)
    status, view = signed(app, site, "GET", f"/readers/request/{req['request_id']}")
    key = view["reader_key"]
    assert key.startswith("pk_reader_")
    # la llave se entrega una sola vez
    assert "reader_key" not in signed(app, site, "GET", f"/readers/request/{req['request_id']}")[1]
    assert signed(app, site, "POST", "/unlocked", {"account_key": key, "post_id": "7"})[1]["unlocked"] is False
    assert charge(app, site, key, post="7")[1]["charged"] == "5.00"
    assert signed(app, site, "POST", "/unlocked", {"account_key": key, "post_id": "7"})[1] == {"unlocked": True,
                                                                                               "balance": "45.00"}
    _, stats = signed(app, site, "GET", "/sites/me/stats")
    assert stats["readers"] == {"total": "5.00", "charges": 1, "rereads": 0}


def test_reader_request_of_other_site_hidden(app):
    a, b = register(app, name="A"), register(app, name="B")
    _, req = signed(app, a, "POST", "/readers/request", {"phone": "8112345678"})
    assert signed(app, b, "GET", f"/readers/request/{req['request_id']}")[0] == 404


def test_agent_cannot_read_other_agent_request(app):
    site = register(app)
    a1, a2 = new_agent(app), new_agent(app)
    req, _, _ = topup(app, site, a1, approve=False)
    assert call(app, "GET", f"/agents/request/{req['request_id']}", headers=bearer(a2))[0] == 404


def test_update_site_secrets(app, service):
    site = register(app, webhook_secret="")
    status, out = signed(app, site, "POST", "/sites/me", {"webhook_secret": "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"})
    assert out["webhook_configured"] is True


def test_validation(app):
    assert call(app, "POST", "/agents", {"phone": "123"})[0] == 400
    assert call(app, "POST", "/agents", raw=b"nope")[0] == 400
    assert call(app, "GET", "/agents/me", headers={"Authorization": "Bearer pk_agent_nope_nope_nope_nope"})[0] == 401
    assert call(app, "GET", "/nada")[0] == 404
