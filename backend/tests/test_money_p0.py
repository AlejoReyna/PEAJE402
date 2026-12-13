"""Regresiones de integridad del dinero (P0).

Cada prueba reproduce una falla encontrada en la auditoría de la versión B (cbc71f4):
  6.1  carrera: dos o más solicitudes simultáneas generaban más de un push CoDi
  6.2  cancelar en local y después aprobar en el banco perdía el dinero
  6.2  un pago confirmado bloqueado por saldo máximo desaparecía del panel
  6.4  la recarga se calculaba sin mirar el saldo actual ni el precio
  6.4  defaults distintos ($50) en la demo y en el backend
  6.6  eventos con la forma oficial del webhook de pey (sin status/currency/paymentMethod)
"""
from __future__ import annotations

import os
import threading
import time
import uuid

import boto3
import pytest

from helpers import WHSEC, bearer, call, new_agent, register, webhook_call
from peaje.crypto import PlainCryptoForTests
from peaje.pey import MockPey, PeyError
from peaje.service import Service, Settings
from peaje.store import Store

DDB_LOCAL = os.environ.get("PEAJE_DDB_LOCAL", "http://127.0.0.1:18000")


def _push_for(request_id):
    return [t for t, p in MockPey.pushes.items() if p["metadata"]["peaje_request_id"] == request_id]


def _official_webhook(tx, amount, request, site_id, account_prefix):
    """Evento con la forma exacta del ejemplo oficial de pey (codi.pn.payment_received)."""
    return {
        "amount": amount,
        "apiKeyId": "01SYNTHETICAPIKEY000000000",
        "concept": "Peaje 402 Blog de prueba",
        "datePaid": int(time.time()),
        "metadata": {
            "clabe": "000000000000000000",
            "bankCode": 40012,
            "accountType": 40,
            "description": "Peaje 402 Blog de prueba",
            "trackingKey": "0000000000",
            "externalMetadata": {
                "peaje_request_id": request,
                "peaje_site_id": site_id,
                "peaje_account_hash": account_prefix,
            },
        },
        "numRef": "0",
        "transactionId": tx,
        "type": "codi.pn.payment_received",
    }


# --------------------------------------------------------------------- 6.4 defaults
def test_contest_defaults_are_unified(app):
    register(app)
    agent = new_agent(app)
    lim = agent["limits"]
    assert lim["max_article"] == "5.00"
    assert lim["max_topup"] == "10.00"
    assert lim["max_balance"] == "10.00"
    assert lim["daily_cap"] == "10.00"


def test_topup_uses_current_balance_and_price(app):
    """Saldo $5, artículo $8, saldo máximo $10, recarga máxima $10: antes pedía $10 y fallaba."""
    site = register(app)
    agent = new_agent(app, max_article="10.00", max_topup="10.00", max_balance="10.00", daily_cap="50.00")
    # Primera recarga de $5 exactos
    status, req = call(app, "POST", "/agents/request", {"site_id": site["site_id"], "amount": "5.00"}, bearer(agent))
    assert status == 202, req
    MockPey.approve(_push_for(req["request_id"])[0])
    status, view = call(app, "GET", f"/agents/request/{req['request_id']}", headers=bearer(agent))
    assert view["status"] == "PAID" and view["balance"] == "5.00"
    # Ahora el artículo cuesta $8: la recarga debe ser $5 (cabe en el saldo máximo y cubre el precio)
    status, req2 = call(app, "POST", "/agents/request", {"site_id": site["site_id"], "price": "8.00"}, bearer(agent))
    assert status == 202, req2
    assert req2["amount"] == "5.00"


def test_topup_refuses_when_room_cannot_cover_price(app):
    site = register(app)
    agent = new_agent(app, max_article="20.00", max_topup="10.00", max_balance="10.00", daily_cap="50.00")
    status, body = call(app, "POST", "/agents/request", {"site_id": site["site_id"], "price": "12.00"}, bearer(agent))
    assert status == 400
    assert body["error"] == "topup_cannot_cover_price"
    assert MockPey.pushes == {}


# ----------------------------------------------------------- 6.2 cancelar y aprobar tarde
def test_local_cancel_then_bank_approval_still_credits(app):
    site = register(app)
    agent = new_agent(app)
    status, req = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    assert status == 202
    tx = _push_for(req["request_id"])[0]
    status, cancelled = call(app, "POST", f"/agents/request/{req['request_id']}/cancel", {}, bearer(agent))
    assert status == 200
    assert cancelled["status"] == "ABANDONED"  # abandono del cliente, no una cancelación bancaria
    # El dueño del celular aprueba de todos modos en su banco.
    MockPey.approve(tx)
    status, out = webhook_call(app, site, MockPey.webhook_payload(tx))
    assert status == 200 and out["credited"] is True
    status, me = call(app, "GET", "/agents/me", headers=bearer(agent))
    assert me["pockets"][0]["balance"] == "10.00"


def test_abandoned_request_blocks_second_push_while_bank_can_still_pay(app):
    site = register(app)
    agent = new_agent(app)
    status, req = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    call(app, "POST", f"/agents/request/{req['request_id']}/cancel", {}, bearer(agent))
    status, again = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    assert status == 202
    assert again["request_id"] == req["request_id"] and again.get("reused") is True
    assert len(MockPey.pushes) == 1


def test_expired_pending_then_late_payment_credits(app, monkeypatch):
    site = register(app)
    agent = new_agent(app)
    status, req = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    tx = _push_for(req["request_id"])[0]
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 600)
    status, view = call(app, "GET", f"/agents/request/{req['request_id']}", headers=bearer(agent))
    assert view["status"] == "EXPIRED"
    MockPey.approve(tx)
    status, out = webhook_call(app, site, MockPey.webhook_payload(tx))
    assert out["credited"] is True
    status, view = call(app, "GET", f"/agents/request/{req['request_id']}", headers=bearer(agent))
    assert view["status"] == "PAID" and view.get("late_reconciled") is True


def test_clearing_old_request_never_removes_new_reservation(service, app, monkeypatch):
    site = register(app)
    agent = new_agent(app)
    status, old = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 600)
    status, new = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    assert new["request_id"] != old["request_id"]
    old_req = service.store.get_request(old["request_id"])
    service.store.clear_active_request(old_req["account"], old_req["site_id"], old_req["request_id"])
    active = service.store.get_active_request(old_req["account"], old_req["site_id"])
    assert active and active["request_id"] == new["request_id"]


# ------------------------------------------------- 6.2 pago confirmado contra saldo máximo
def test_confirmed_payment_over_balance_cap_is_held_not_lost(service, app):
    site = register(app)
    agent = new_agent(app, max_topup="10.00", max_balance="10.00")
    status, req = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    tx = _push_for(req["request_id"])[0]
    acc = service.store.get_request(req["request_id"])["account"]
    # Otra recarga verificada llenó el bolsillo mientras este push seguía vivo (p. ej. un pago tardío).
    service.store.db.update_item(
        TableName=service.store.table,
        Key={"pk": {"S": f"ACCT#{acc}"}, "sk": {"S": f"POCKET#{site['site_id']}"}},
        UpdateExpression="SET balance = :b", ExpressionAttributeValues={":b": {"N": "500"}},
    )
    MockPey.approve(tx)
    status, out = webhook_call(app, site, MockPey.webhook_payload(tx))
    assert out["credited"] is False
    assert out["status"] == "PAID_HELD"
    stats = service.site_stats(service.store.get_site(site["site_id"]))
    assert stats["held"]["total"] == "10.00" and stats["held"]["count"] == 1
    # El dinero sigue trazable en la cola de revisión del sitio
    review = service.review_queue(service.store.get_site(site["site_id"]))
    assert any(r["request_id"] == req["request_id"] and r["status"] == "PAID_HELD" for r in review["items"])


# ---------------------------------------------------- 6.6 forma oficial del webhook
def test_official_webhook_shape_credits_exact_amount(service, app):
    site = register(app)
    agent = new_agent(app)
    status, req = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    tx = _push_for(req["request_id"])[0]
    acc = service.store.get_request(req["request_id"])["account"]
    MockPey.approve(tx)
    status, out = webhook_call(app, site, _official_webhook(tx, 10, req["request_id"], site["site_id"], acc[:16]))
    assert status == 200 and out["credited"] is True, out


def test_official_webhook_with_wrong_amount_never_credits_more(service, app):
    site = register(app)
    agent = new_agent(app)
    status, req = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    tx = _push_for(req["request_id"])[0]
    acc = service.store.get_request(req["request_id"])["account"]
    MockPey.approve(tx, amount_cents=500)  # el banco solo pagó $5
    status, out = webhook_call(app, site, _official_webhook(tx, 10, req["request_id"], site["site_id"], acc[:16]))
    assert out["credited"] is False
    status, me = call(app, "GET", "/agents/me", headers=bearer(agent))
    assert all(p["balance"] == "0.00" for p in me["pockets"])


def test_webhook_amount_with_three_decimals_is_rejected(service, app):
    site = register(app)
    agent = new_agent(app)
    status, req = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    tx = _push_for(req["request_id"])[0]
    acc = service.store.get_request(req["request_id"])["account"]
    status, out = webhook_call(app, site, _official_webhook(tx, 10.001, req["request_id"], site["site_id"], acc[:16]))
    assert out["credited"] is False


# ------------------------------------------- 6.1 ambigüedad e intención abandonada
def test_ambiguous_push_is_reused_never_second_push(service, app, monkeypatch):
    site = register(app)
    agent = new_agent(app)
    original = MockPey.create_push

    def boom(self, *a, **kw):
        original(self, *a, **kw)  # el push sí salió, pero la respuesta se perdió
        raise PeyError("pey no respondió", ambiguous=True)

    monkeypatch.setattr(MockPey, "create_push", boom)
    status, body = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    assert status == 502 and body["error"] == "pey_ambiguous"
    monkeypatch.setattr(MockPey, "create_push", original)
    for _ in range(3):
        status, again = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
        assert status == 202 and again["status"] == "AMBIGUOUS" and again.get("reused") is True
    assert len(MockPey.pushes) == 1


def test_ambiguous_push_paid_later_via_metadata_credits(service, app, monkeypatch):
    site = register(app)
    agent = new_agent(app)
    original = MockPey.create_push

    def boom(self, *a, **kw):
        original(self, *a, **kw)
        raise PeyError("pey no respondió", ambiguous=True)

    monkeypatch.setattr(MockPey, "create_push", boom)
    call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    tx = next(iter(MockPey.pushes))
    MockPey.approve(tx)
    status, out = webhook_call(app, site, MockPey.webhook_payload(tx))
    assert out["credited"] is True


def test_stuck_initiating_intent_becomes_ambiguous_not_second_push(service, app, monkeypatch):
    """Si la Lambda murió entre guardar la intención y la respuesta de pey, no sabemos si el push salió."""
    site = register(app)
    agent = new_agent(app)

    def die(self, *a, **kw):
        original(self, *a, **kw)
        raise SystemExit("la Lambda murió")  # no es PeyError: la intención queda INITIATING

    original = MockPey.create_push
    monkeypatch.setattr(MockPey, "create_push", die)
    with pytest.raises(SystemExit):
        service.agent_request(agent["agent_key"], {"site_id": site["site_id"]})
    monkeypatch.setattr(MockPey, "create_push", original)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 120)
    status, again = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    assert status == 202 and again["status"] == "AMBIGUOUS" and again.get("reused") is True
    assert len(MockPey.pushes) == 1
    # Cuando el push ya no puede aprobarse en el banco, se libera para una recarga nueva y queda en revisión.
    monkeypatch.setattr(time, "time", lambda: real() + 1200)
    status, fresh = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    assert status == 202 and fresh["request_id"] != again["request_id"] and not fresh.get("reused")
    review = service.review_queue(service.store.get_site(site["site_id"]))
    assert any(r["request_id"] == again["request_id"] for r in review["items"])


# --------------------------------------------- 6.1 concurrencia real con DynamoDB Local
def _ddb_local_client():
    client = boto3.client("dynamodb", endpoint_url=DDB_LOCAL, region_name="us-east-2",
                          aws_access_key_id="local", aws_secret_access_key="local")
    client.list_tables()
    return client


@pytest.fixture
def local_ddb():
    try:
        client = _ddb_local_client()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"DynamoDB Local no disponible en {DDB_LOCAL}: {exc}")
    name = "peaje_race_" + uuid.uuid4().hex[:8]
    client.create_table(TableName=name, BillingMode="PAY_PER_REQUEST",
                        AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"},
                                              {"AttributeName": "sk", "AttributeType": "S"}],
                        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"},
                                   {"AttributeName": "sk", "KeyType": "RANGE"}])
    yield name
    client.delete_table(TableName=name)


class SlowPey(MockPey):
    """pey simulado que tarda en responder, para abrir la ventana de carrera."""

    def create_push(self, *a, **kw):
        time.sleep(0.05)
        return super().create_push(*a, **kw)


def _service_for(table):
    settings = Settings(public_url="https://api.test", environment="simulation", allow_open_registration=True,
                        max_push_per_hour=100)
    return Service(Store(table, _ddb_local_client()), SlowPey(), PlainCryptoForTests(), settings)


@pytest.mark.parametrize("threads", [24])
def test_concurrent_requests_send_exactly_one_push(local_ddb, threads):
    MockPey.reset()
    setup = _service_for(local_ddb)
    site = setup.register_site({"name": "Blog", "url": "https://blog.test", "pey_api_key": "pey_test",
                                "webhook_secret": WHSEC})
    agent = setup.create_agent({"phone": "8112345678"})
    barrier = threading.Barrier(threads)
    results, errors = [], []

    def worker():
        svc = _service_for(local_ddb)  # cliente propio por hilo, como Lambdas concurrentes
        barrier.wait()
        try:
            results.append(svc.agent_request(agent["agent_key"], {"site_id": site["site_id"]}))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    pool = [threading.Thread(target=worker) for _ in range(threads)]
    for t in pool:
        t.start()
    for t in pool:
        t.join()
    assert not errors, errors
    assert len(MockPey.pushes) == 1, f"se enviaron {len(MockPey.pushes)} pushes"
    assert len({r["request_id"] for r in results}) == 1
    assert sum(1 for r in results if not r.get("reused")) == 1
