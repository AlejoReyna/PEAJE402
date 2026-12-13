"""Invariantes contables (sección 6.7) y procedimiento de conciliación del editor.

Las pruebas de concurrencia usan DynamoDB Local (no moto) y un cliente por hilo, como Lambdas
concurrentes. Si DynamoDB Local no está disponible la prueba se marca SKIPPED, nunca como aprobada.
"""
from __future__ import annotations

import json
import threading
import time

import pytest

from helpers import WHSEC, bearer, call, new_agent, register, signed, topup, webhook_call
from peaje import webhooks
from peaje.pey import MockPey, PeyError
from test_money_p0 import _service_for, local_ddb  # noqa: F401 - fixture reutilizada


def charge(app, site, key, post="101", price="5.00", **extra):
    return signed(app, site, "POST", "/charge", {"account_key": key, "post_id": post, "price": price,
                                                 "title": f"Artículo {post}", **extra})


def _stats(app, site):
    return signed(app, site, "GET", "/sites/me/stats")[1]


def test_contest_table_never_counts_twenty_as_income(app):
    """Recarga $10, A $5, relectura A gratis, C $8 frenado, B $5: el editor recibió $10, no $20."""
    site = register(app, name="Crónica Regia")
    agent = new_agent(app)
    key = agent["agent_key"]
    topup(app, site, agent)
    assert charge(app, site, key, post="A")[1]["charged"] == "5.00"
    assert charge(app, site, key, post="A")[1]["charged"] == "0.00"
    c = charge(app, site, key, post="C", price="8.00")[1]
    assert c["ok"] is False and c["reason"] == "over_max_article"
    assert charge(app, site, key, post="B")[1]["balance"] == "0.00"
    stats = _stats(app, site)
    assert stats["codi_received"] == "10.00"
    assert stats["consumed"] == "10.00"
    assert stats["pending_balance"] == "0.00"
    assert stats["agents"] == {"total": "10.00", "charges": 2, "rereads": 1}
    # Recargas y consumo son el mismo dinero: nunca se suman como ingresos separados.
    assert stats["codi_received"] != "20.00"
    # Sin segundo push: el artículo de $8 no disparó recarga
    assert len(MockPey.pushes) == 1


def test_zero_daily_cap_and_zero_article_cap_are_respected(app):
    site = register(app)
    a0 = new_agent(app, phone="8100000001", max_article="0")
    status, body = call(app, "POST", "/agents/request", {"site_id": site["site_id"], "price": "5.00"}, bearer(a0))
    assert status == 400 and body["error"] == "over_max_article"
    d0 = new_agent(app, phone="8100000002", daily_cap="0")
    status, body = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(d0))
    assert status == 400 and body["error"] == "daily_cap"
    assert MockPey.pushes == {}


def test_invalid_signature_never_changes_balances(app):
    site, agent = register(app), new_agent(app)
    req, _, tx = topup(app, site, agent, approve=False)
    MockPey.approve(tx)
    status, _ = webhook_call(app, site, MockPey.webhook_payload(tx), secret="whsec_" + "QUJD" * 8)
    assert status == 401
    _, me = call(app, "GET", "/agents/me", headers=bearer(agent))
    assert all(p["balance"] == "0.00" for p in me["pockets"])
    assert _stats(app, site)["codi_received"] == "0.00"


def test_held_payment_is_released_when_room_appears(service, app):
    site = register(app)
    agent = new_agent(app, max_topup="10.00", max_balance="10.00", max_article="5.00", daily_cap="20.00")
    key = agent["agent_key"]
    topup(app, site, agent)  # saldo $10 (lleno)
    # Un segundo push quedó vivo (p. ej. creado antes de que el primero se abonara) y el banco lo aprueba.
    acc = service.store.get_account(__import__("peaje.keys", fromlist=["key_hash"]).key_hash(key))
    req2 = {
        "request_id": "req_" + "b" * 28, "site_id": site["site_id"], "account": acc["account"], "kind": "agent",
        "amount_nominal": 500, "amount_charged": 500, "currency": "MXN", "status": "PENDING",
        "created": int(time.time()), "expires": int(time.time()) + 400, "ttl": int(time.time()) + 86400,
    }
    service.store.db.put_item(TableName=service.store.table,
                              Item=__import__("peaje.store", fromlist=["ser"]).ser({"pk": f"REQ#{req2['request_id']}", "sk": "META", **req2}))
    push = MockPey().create_push("pey_test_key", amount_cents=500, phone="8112345678", concept="x",
                                 metadata={"peaje_request_id": req2["request_id"], "peaje_site_id": site["site_id"],
                                           "peaje_account_hash": acc["account"][:16]}, bank_account_id=None)
    service.store.attach_transaction(req2["request_id"], push.transaction_id, ttl=req2["ttl"])
    MockPey.approve(push.transaction_id)
    _, out = webhook_call(app, site, MockPey.webhook_payload(push.transaction_id))
    assert out["status"] == "PAID_HELD"
    assert _stats(app, site)["codi_received"] == "15.00"  # $10 abonado + $5 retenido: ambos recibidos
    # Al consumir $5 hay espacio: el pago retenido se abona automáticamente, una sola vez.
    assert charge(app, site, key, post="A")[1]["balance"] == "10.00"
    stats = _stats(app, site)
    assert stats["held"] == {"total": "0.00", "count": 0}
    assert stats["topups"] == {"total": "15.00", "count": 2}
    assert stats["codi_received"] == "15.00"
    assert service.store.get_request(req2["request_id"])["status"] == "PAID"
    # Un webhook repetido no vuelve a abonar
    _, again = webhook_call(app, site, MockPey.webhook_payload(push.transaction_id))
    assert again["credited"] is False
    assert charge(app, site, key, post="B")[1]["balance"] == "5.00"


def test_editor_reconciles_ambiguous_request_with_transaction_id(service, app, monkeypatch):
    site, agent = register(app), new_agent(app)
    original = MockPey.create_push

    def lost(self, *a, **kw):
        original(self, *a, **kw)
        raise PeyError("pey no respondió", ambiguous=True)

    monkeypatch.setattr(MockPey, "create_push", lost)
    status, _ = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    assert status == 502
    monkeypatch.setattr(MockPey, "create_push", original)
    tx = next(iter(MockPey.pushes))
    MockPey.approve(tx)
    _, review = signed(app, site, "GET", "/sites/me/review")
    item = review["items"][0]
    assert item["status"] == "AMBIGUOUS"
    # El editor encuentra el transactionId en su tablero de pey y concilia: se verifica contra la API.
    status, out = signed(app, site, "POST", f"/sites/me/review/{item['request_id']}/reconcile", {"transaction_id": tx})
    assert status == 200 and out["status"] == "PAID", out
    _, review = signed(app, site, "GET", "/sites/me/review")
    assert review["count"] == 0
    _, me = call(app, "GET", "/agents/me", headers=bearer(agent))
    assert me["pockets"][0]["balance"] == "10.00"


def test_editor_cannot_reconcile_with_unpaid_or_foreign_transaction(service, app, monkeypatch):
    site, agent = register(app), new_agent(app)
    original = MockPey.create_push

    def lost(self, *a, **kw):
        original(self, *a, **kw)
        raise PeyError("pey no respondió", ambiguous=True)

    monkeypatch.setattr(MockPey, "create_push", lost)
    call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    monkeypatch.setattr(MockPey, "create_push", original)
    rid = signed(app, site, "GET", "/sites/me/review")[1]["items"][0]["request_id"]
    tx = next(iter(MockPey.pushes))
    # Sin pago en pey: no se abona nada
    status, out = signed(app, site, "POST", f"/sites/me/review/{rid}/reconcile", {"transaction_id": tx})
    assert out["status"] != "PAID"
    other = register(app, name="Otro")
    status, out = signed(app, other, "POST", f"/sites/me/review/{rid}/reconcile", {"transaction_id": tx})
    assert status == 404


# ------------------------------------------------------- concurrencia real
def _webhook_headers(raw: bytes) -> dict:
    ts = str(int(time.time()))
    return {"webhook-id": "msg_" + ts, "webhook-timestamp": ts,
            "webhook-signature": webhooks.sign(WHSEC, "msg_" + ts, ts, raw)}


def test_concurrent_duplicate_webhooks_credit_exactly_once(local_ddb):  # noqa: F811
    MockPey.reset()
    svc = _service_for(local_ddb)
    site = svc.register_site({"name": "Blog", "url": "https://blog.test", "pey_api_key": "pey_test",
                              "webhook_secret": WHSEC})
    agent = svc.create_agent({"phone": "8112345678"})
    req = svc.agent_request(agent["agent_key"], {"site_id": site["site_id"]})
    tx = next(iter(MockPey.pushes))
    MockPey.approve(tx)
    raw = json.dumps(MockPey.webhook_payload(tx)).encode()
    barrier = threading.Barrier(20)
    results, errors = [], []

    def worker():
        s = _service_for(local_ddb)
        barrier.wait()
        try:
            results.append(s.webhook(site["site_id"], _webhook_headers(raw), raw))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors, errors
    assert sum(1 for r in results if r.get("credited")) == 1
    assert svc.store.get_pocket(svc.store.get_request(req["request_id"])["account"], site["site_id"]) == 1000
    assert int(svc.store.stats(site["site_id"]).get("topup_cents", 0)) == 1000


def test_concurrent_charges_never_go_negative_or_double_charge(local_ddb):  # noqa: F811
    MockPey.reset()
    svc = _service_for(local_ddb)
    site = svc.register_site({"name": "Blog", "url": "https://blog.test", "pey_api_key": "pey_test",
                              "webhook_secret": WHSEC})
    agent = svc.create_agent({"phone": "8112345678", "daily_cap": "100"})
    svc.agent_request(agent["agent_key"], {"site_id": site["site_id"]})
    tx = next(iter(MockPey.pushes))
    MockPey.approve(tx)
    raw = json.dumps(MockPey.webhook_payload(tx)).encode()
    assert svc.webhook(site["site_id"], _webhook_headers(raw), raw)["credited"] is True
    site_row = svc.store.get_site(site["site_id"])
    barrier = threading.Barrier(24)
    results = []

    def worker(i):
        s = _service_for(local_ddb)
        barrier.wait()
        # 12 hilos piden el mismo artículo y 12 piden artículos distintos de $5 con saldo $10
        post = "same" if i % 2 == 0 else f"p{i}"
        results.append((post, s.charge(site_row, {"account_key": agent["agent_key"], "post_id": post, "price": "5.00"})))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(24)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    charged = [r for _, r in results if r.get("ok") and r.get("charged") == "5.00"]
    assert len(charged) == 2  # $10 / $5: exactamente dos cobros reales
    same_charged = [r for p, r in results if p == "same" and r.get("charged") == "5.00"]
    assert len(same_charged) <= 1
    account = svc.store.get_request(next(iter(MockPey.pushes.values()))["metadata"]["peaje_request_id"])["account"]
    assert svc.store.get_pocket(account, site["site_id"]) == 0
    stats = svc.store.stats(site["site_id"])
    assert int(stats["agent_cents"]) == 1000 and int(stats["pending_balance_cents"]) == 0


def test_panel_top_articles_periods_and_last_status(app):
    """El panel distingue webhook configurado de verificado y arma top de artículos y comparación de 7 días."""
    site = register(app, name="Crónica Regia")
    agent = new_agent(app)
    key = agent["agent_key"]
    _, diag0 = signed(app, site, "GET", "/sites/me/diagnostics")
    assert diag0["webhook_configured"] is True and diag0["last_webhook_verified_at"] is None
    assert diag0["last_request"] is None
    topup(app, site, agent)
    charge(app, site, key, post="A")
    charge(app, site, key, post="A")
    charge(app, site, key, post="B")
    stats = _stats(app, site)
    top = {t["post_id"]: t for t in stats["top_articles"]}
    assert top["A"]["total"] == "5.00" and top["A"]["charges"] == 1 and top["A"]["rereads"] == 1
    assert top["B"]["charges"] == 1
    assert stats["periods"]["current"] == {"codi_received": "10.00", "consumed": "10.00", "charges": 2, "rereads": 1}
    assert stats["periods"]["previous"]["codi_received"] == "0.00"
    _, diag = signed(app, site, "GET", "/sites/me/diagnostics")
    assert diag["last_request"]["status"] == "PAID"


def test_only_valid_signature_marks_webhook_verified(app):
    site, agent = register(app), new_agent(app)
    _, _, tx = topup(app, site, agent, approve=False)
    MockPey.approve(tx)
    webhook_call(app, site, MockPey.webhook_payload(tx), secret="whsec_" + "QUJD" * 8)
    assert signed(app, site, "GET", "/sites/me/diagnostics")[1]["last_webhook_verified_at"] is None
    webhook_call(app, site, MockPey.webhook_payload(tx))
    assert signed(app, site, "GET", "/sites/me/diagnostics")[1]["last_webhook_verified_at"] is not None
