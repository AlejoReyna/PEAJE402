"""Pruebas P0 de integridad de pagos, concurrencia, topes estrictos, pases revocables y aislamiento."""
from __future__ import annotations

import concurrent.futures
import threading
import time

import pytest
from helpers import WHSEC, bearer, call, new_agent, pey_lookup_down, register, signed, topup, webhook_call

from peaje.pey import MockPey, PeyError, PushResult, Transaction
from peaje.service import Service, Settings


def charge(app, site, key, post="101", price="5.00", **extra):
    return signed(app, site, "POST", "/charge", {"account_key": key, "post_id": post, "price": price,
                                                 "title": f"Artículo {post}", **extra})


# --- 1. Integridad del dinero: nunca abonar por inferencia -----------------


@pytest.mark.parametrize("bad_amount", [None, "", "abc", -5, 0, "5.001", True])
def test_webhook_never_credits_missing_or_unparseable_amount(app, bad_amount, monkeypatch):
    site, agent = register(app), new_agent(app, pocket="10")
    req, _, tx = topup(app, site, agent, approve=False)
    event = MockPey.webhook_payload(tx)
    pey_lookup_down(monkeypatch)  # solo el evento firmado: el importe del evento es lo único que hay
    event["status"] = "PAID"
    event["amount"] = bad_amount
    status, out = webhook_call(app, site, event)
    assert status == 200
    assert out["credited"] is False
    # Un evento defectuoso deja nota de revisión pero no cierra la solicitud (un pago válido aún puede abonarse).
    assert out["status"] == "PENDING"
    assert charge(app, site, agent["agent_key"], price="5.00")[1]["reason"] == "no_pocket"


def test_webhook_rejects_wrong_currency_method_and_metadata(app, monkeypatch):
    site = register(app)
    pey_lookup_down(monkeypatch)
    for idx, (field, bad_val) in enumerate([
        ("currency", "USD"),
        ("paymentMethod", "CARD"),
        ("status", "PENDING"),
    ]):
        ag = new_agent(app, phone=f"810000000{idx}", pocket="10")
        req, _, tx = topup(app, site, ag, approve=False)
        event = MockPey.webhook_payload(tx)
        event["status"] = "PAID"
        event[field] = bad_val
        _, out = webhook_call(app, site, event)
        assert out["credited"] is False
        assert charge(app, site, ag["agent_key"], price="5.00")[1]["reason"] == "no_pocket"

    # Metadata con sitio distinto
    ag = new_agent(app, phone="8100000009", pocket="10")
    req, _, tx = topup(app, site, ag, approve=False)
    event = MockPey.webhook_payload(tx)
    event["status"] = "PAID"
    event["metadata"]["externalMetadata"]["peaje_site_id"] = "site_" + "0" * 28
    _, out = webhook_call(app, site, event)
    assert out["credited"] is False
    assert out["status"] == "PENDING"
    assert any(r["reason"] == "metadata_site_mismatch" for r in app.s.review_queue(app.s.store.get_site(site["site_id"]))["items"])


def test_poll_never_credits_missing_amount_or_wrong_contract(app, service):
    site, agent = register(app), new_agent(app, pocket="10")
    req, _, tx = topup(app, site, agent, approve=False)
    # Simular respuesta incompleta de GET /transaction/{id} (importe ausente)
    MockPey.pushes[tx]["status"] = "PAID"
    MockPey.pushes[tx]["amount_cents"] = None
    _, view = call(app, "GET", f"/agents/request/{req['request_id']}", headers=bearer(agent))
    assert view["status"] == "PENDING"
    assert view["review_reason"] == "missing_or_invalid_amount"
    assert charge(app, site, agent["agent_key"], price="5.00")[1]["reason"] == "no_pocket"


# --- 2. Intención previa, eventos tempranos, ambigüedad y conciliación -----


def test_early_webhook_credits_before_create_push_returns(app, service):
    site, agent = register(app), new_agent(app, pocket="10")

    class EarlyWebhookPey(MockPey):
        def create_push(self, api_key, *, amount_cents, phone, concept, metadata, bank_account_id):
            res = super().create_push(
                api_key, amount_cents=amount_cents, phone=phone, concept=concept,
                metadata=metadata, bank_account_id=bank_account_id,
            )
            MockPey.approve(res.transaction_id)
            ev = MockPey.webhook_payload(res.transaction_id)
            status, out = webhook_call(app, site, ev)
            assert status == 200 and out["credited"] is True
            return res

    service.pey = EarlyWebhookPey()
    status, req = call(app, "POST", "/agents/request", {"site_id": site["site_id"], "amount": "10"}, bearer(agent))
    assert status == 202
    assert req["status"] == "PAID"  # no fue sobrescrito a PENDING
    _, me = call(app, "GET", "/agents/me", headers=bearer(agent))
    assert me["pockets"][0]["balance"] == "10.00"


def test_ambiguous_push_does_not_duplicate_and_reconciles_by_webhook(app, service):
    site, agent = register(app), new_agent(app, pocket="10")
    leaked_meta: dict = {}

    class AmbiguousPey(MockPey):
        def create_push(self, api_key, *, amount_cents, phone, concept, metadata, bank_account_id):
            leaked_meta.update(metadata)
            raise PeyError("timeout de red", ambiguous=True)

    service.pey = AmbiguousPey()
    st1, err1 = call(app, "POST", "/agents/request", {"site_id": site["site_id"], "amount": "10"}, bearer(agent))
    assert st1 == 502 and err1["error"] == "pey_ambiguous"

    # Reintentar inmediatamente reutiliza la intención AMBIGUOUS y NO genera un segundo push
    st2, reused = call(app, "POST", "/agents/request", {"site_id": site["site_id"], "amount": "10"}, bearer(agent))
    assert st2 == 202 and reused["status"] == "AMBIGUOUS" and reused.get("reused") is True

    # Si finalmente llega el webhook firmado con externalMetadata, concilia una sola vez
    ev = {
        "type": "codi.pn.payment_received",
        "transactionId": "01MOCKLATEAMBIGUOUS123",
        "status": "PAID",
        "amount": 10.0,
        "currency": "MXN",
        "paymentMethod": "CODI",
        "payableType": "API_CODI_PN",
        "metadata": {"externalMetadata": leaked_meta},
    }
    st3, out3 = webhook_call(app, site, ev)
    assert st3 == 200 and out3["credited"] is True
    _, me = call(app, "GET", "/agents/me", headers=bearer(agent))
    assert me["pockets"][0]["balance"] == "10.00"


def test_second_tab_reuses_active_pending_request(app):
    site, agent = register(app), new_agent(app, pocket="10")
    st1, r1 = call(app, "POST", "/agents/request", {"site_id": site["site_id"], "amount": "10"}, bearer(agent))
    st2, r2 = call(app, "POST", "/agents/request", {"site_id": site["site_id"], "amount": "10"}, bearer(agent))
    assert st1 == 202 and st2 == 202
    assert r1["request_id"] == r2["request_id"]
    assert r2.get("reused") is True
    assert len(MockPey.pushes) == 1


def test_reject_cancel_expire_and_late_payment_reconciliation(app, service):
    site, agent = register(app), new_agent(app, pocket="10", max_balance="20")
    # 1. Rechazo y reintento
    r1, _, tx1 = topup(app, site, agent, approve=False)
    MockPey.reject(tx1)
    _, v1 = call(app, "GET", f"/agents/request/{r1['request_id']}", headers=bearer(agent))
    assert v1["status"] == "REJECTED"

    # 2. Expiración seguida de pago tardío reconciliado por consulta (sin webhook)
    r2, _, tx2 = topup(app, site, agent, approve=False)
    MockPey.expire(tx2)
    _, v2 = call(app, "GET", f"/agents/request/{r2['request_id']}", headers=bearer(agent))
    assert v2["status"] == "EXPIRED"

    # El banco confirma el pago tardíamente; reconciliación lo acredita una sola vez
    MockPey.approve(tx2)
    _, v2_rec = call(app, "POST", f"/agents/request/{r2['request_id']}/reconcile", headers=bearer(agent))
    assert v2_rec["status"] == "PAID" and v2_rec["balance"] == "10.00" and v2_rec.get("late_reconciled") is True

    # Webhook tardío duplicado NO vuelve a abonar
    ev = MockPey.webhook_payload(tx2)
    _, dup = webhook_call(app, site, ev)
    assert dup["credited"] is False
    _, me = call(app, "GET", "/agents/me", headers=bearer(agent))
    assert me["pockets"][0]["balance"] == "10.00"


# --- 3. Atomicidad, concurrencia y topes estrictos -------------------------


def _install_thread_safe_lock(service: Service):
    """Serializa el emulador moto en memoria para simular llamadas concurrentes reales sin carreras del mock."""
    lock = threading.RLock()
    orig_client = service.store.db

    class LockedClient:
        def __getattr__(self, name):
            attr = getattr(orig_client, name)
            if not callable(attr):
                return attr

            def wrapped(*args, **kwargs):
                with lock:
                    return attr(*args, **kwargs)

            return wrapped

    service.store.db = LockedClient()


def test_concurrency_same_article_charges_once(app, service):
    _install_thread_safe_lock(service)
    site, agent = register(app), new_agent(app, pocket="10")
    topup(app, site, agent)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(charge, app, site, agent["agent_key"], "A", "5.00") for _ in range(4)]
        results = [f.result()[1] for f in futs]

    charged = [r for r in results if r["ok"] and r["charged"] == "5.00"]
    rereads = [r for r in results if r["ok"] and r["charged"] == "0.00"]
    assert len(charged) == 1
    assert len(rereads) == 3
    _, me = call(app, "GET", "/agents/me", headers=bearer(agent))
    assert me["pockets"][0]["balance"] == "5.00"


def test_concurrency_different_articles_respect_balance(app, service):
    _install_thread_safe_lock(service)
    site, agent = register(app), new_agent(app, pocket="5", max_balance="5", max_article="5", daily_cap="10")
    topup(app, site, agent)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(charge, app, site, agent["agent_key"], "A", "5.00")
        f2 = pool.submit(charge, app, site, agent["agent_key"], "B", "5.00")
        r1, r2 = f1.result()[1], f2.result()[1]

    oks = [r for r in (r1, r2) if r["ok"]]
    fails = [r for r in (r1, r2) if not r["ok"]]
    assert len(oks) == 1 and len(fails) == 1
    assert fails[0]["reason"] in ("no_pocket", "insufficient_pocket")
    _, me = call(app, "GET", "/agents/me", headers=bearer(agent))
    assert me["pockets"][0]["balance"] == "0.00"


def test_concurrency_webhook_and_poll_credit_once(app, service):
    _install_thread_safe_lock(service)
    site, agent = register(app), new_agent(app, pocket="10")
    req, _, tx = topup(app, site, agent, approve=False)
    MockPey.approve(tx)
    ev = MockPey.webhook_payload(tx)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futs = [
            pool.submit(webhook_call, app, site, ev),
            pool.submit(call, app, "GET", f"/agents/request/{req['request_id']}", None, bearer(agent)),
            pool.submit(webhook_call, app, site, ev),
            pool.submit(call, app, "GET", f"/agents/request/{req['request_id']}", None, bearer(agent)),
        ]
        for f in futs:
            f.result()

    _, me = call(app, "GET", "/agents/me", headers=bearer(agent))
    assert me["pockets"][0]["balance"] == "10.00"
    _, stats = signed(app, site, "GET", "/sites/me/stats")
    assert stats["topups"] == {"total": "10.00", "count": 1}


def test_reread_works_with_zero_balance_and_exhausted_daily_cap(app):
    site = register(app)
    agent = new_agent(app, pocket="5", max_balance="5", max_article="5", daily_cap="5")
    topup(app, site, agent)
    # Compra A por $5 -> saldo $0, gasto diario $5/$5
    _, c1 = charge(app, site, agent["agent_key"], post="A", price="5.00")
    assert c1["ok"] and c1["charged"] == "5.00" and c1["balance"] == "0.00"

    # Releer A con saldo $0 y tope diario agotado funciona gratis
    _, r1 = charge(app, site, agent["agent_key"], post="A", price="5.00")
    assert r1["ok"] and r1["charged"] == "0.00" and r1["already_paid"] is True and r1["balance"] == "0.00"

    # Intentar B por $5 devuelve daily_cap (NO no_pocket) para evitar un segundo push
    _, b1 = charge(app, site, agent["agent_key"], post="B", price="5.00")
    assert b1["ok"] is False and b1["reason"] == "daily_cap"


def test_zero_limits_are_strict_not_unlimited(app):
    site = register(app)
    ag_zero_art = new_agent(app, max_article="0", pocket="10", daily_cap="10")
    topup(app, site, ag_zero_art)
    assert charge(app, site, ag_zero_art["agent_key"], post="1", price="5.00")[1]["reason"] == "over_max_article"

    ag_ok = new_agent(app, max_article="10", pocket="10", daily_cap="10")
    topup(app, site, ag_ok)
    # max_price="0" en la petición debe bloquear artículos de pago
    assert charge(app, site, ag_ok["agent_key"], post="1", price="5.00", max_price="0")[1]["reason"] == "over_max_price"

    ag_zero_daily = new_agent(app, max_article="10", pocket="10", daily_cap="0")
    st, err = call(app, "POST", "/agents/request", {"site_id": site["site_id"], "amount": "10"}, bearer(ag_zero_daily))
    assert st == 400 and err["error"] == "daily_cap"

    ag_zero_topup = new_agent(app, max_article="10", max_topup="0", daily_cap="10")
    st, err = call(app, "POST", "/agents/request", {"site_id": site["site_id"], "amount": "5"}, bearer(ag_zero_topup))
    assert st == 400 and err["error"] == "over_max_topup"


def test_max_topup_vs_max_balance_separation(app):
    site = register(app)
    agent = new_agent(app, max_topup="10", max_balance="15", max_article="10", daily_cap="50")
    # Recarga 1 de $10 OK
    topup(app, site, agent)
    # Recarga 2 de $10 rechazada porque 10 + 10 > max_balance(15)
    st, err = call(app, "POST", "/agents/request", {"site_id": site["site_id"], "amount": "10"}, bearer(agent))
    assert st == 400 and err["error"] == "over_max_balance"
    # Recarga 2 de $5 permitida (10 + 5 == 15)
    st2, r2 = call(app, "POST", "/agents/request", {"site_id": site["site_id"], "amount": "5"}, bearer(agent))
    assert st2 == 202 and r2["amount"] == "5.00"


# --- 4. Registro cerrado por defecto y pases revocables --------------------


def test_registration_closed_by_default():
    s = Settings(public_url="https://api.prod")
    assert s.allow_open_registration is False
    assert s.registration_token == ""


def test_scoped_revocable_grants(app):
    a = register(app, name="Sitio A")
    b = register(app, name="Sitio B")
    agent = new_agent(app, pocket="10", max_article="5", daily_cap="10")
    topup(app, a, agent)

    # Emitir pase solo para sitio A, post 101, tope $5
    st, g = call(
        app,
        "POST",
        "/agents/grants",
        {"site_id": a["site_id"], "post_id": "101", "max_price": "5.00", "url": "https://blog.test/a"},
        bearer(agent),
    )
    assert st == 201 and g["grant_token"].startswith("pk_grant_")

    # Origen que no corresponde al sitio -> 403
    st_bad_origin, _ = call(
        app,
        "POST",
        "/agents/grants",
        {"site_id": a["site_id"], "url": "https://malicioso.ejemplo/a"},
        bearer(agent),
    )
    assert st_bad_origin == 403

    # El pase de A NO sirve en B
    _, res_b = charge(app, b, g["grant_token"], post="101", price="5.00")
    assert res_b["ok"] is False and res_b["reason"] == "grant_scope_mismatch"

    # El pase de post 101 NO sirve para post 102
    _, res_post = charge(app, a, g["grant_token"], post="102", price="5.00")
    assert res_post["ok"] is False and res_post["reason"] == "grant_scope_mismatch"

    # Sirve exactamente para sitio A, post 101, precio $5
    _, res_ok = charge(app, a, g["grant_token"], post="101", price="5.00")
    assert res_ok["ok"] is True and res_ok["charged"] == "5.00"

    # Revocar el pase bloquea usos posteriores
    st_rev, _ = call(app, "POST", f"/agents/grants/{g['grant_id']}/revoke", headers=bearer(agent))
    assert st_rev == 200
    _, res_rev = charge(app, a, g["grant_token"], post="101", price="5.00")
    assert res_rev["ok"] is False and res_rev["reason"] == "grant_revoked"


# --- 5. Escenario exacto de aceptación ($10, A=$5, relectura, C=$8, B=$5) ---


def test_acceptance_accounting_table(app):
    site = register(app, name="Crónica Regia")
    agent = new_agent(app, max_topup="10", max_balance="10", max_article="5", daily_cap="10")
    # Recarga $10
    req, _, tx = topup(app, site, agent, approve=False)
    MockPey.approve(tx)
    ev = MockPey.webhook_payload(tx)
    assert webhook_call(app, site, ev)[1]["credited"] is True

    # A ($5), relectura A ($0), rechazo C ($8), B ($5)
    assert charge(app, site, agent["agent_key"], post="A", price="5.00")[1]["balance"] == "5.00"
    reread = charge(app, site, agent["agent_key"], post="A", price="5.00")[1]
    assert reread["charged"] == "0.00" and reread["already_paid"] is True and reread["balance"] == "5.00"
    rej = charge(app, site, agent["agent_key"], post="C", price="8.00")[1]
    assert rej["ok"] is False and rej["reason"] == "over_max_article"
    assert charge(app, site, agent["agent_key"], post="B", price="5.00")[1]["balance"] == "0.00"

    _, stats = signed(app, site, "GET", "/sites/me/stats")
    assert stats["topups"] == {"total": "10.00", "count": 1}
    assert stats["agents"] == {"total": "10.00", "charges": 2, "rereads": 1}
    assert stats["pending_balance"] == "0.00"

    _, diag = signed(app, site, "GET", "/sites/me/diagnostics")
    assert diag["ok"] is True and diag["simulation"] is True and diag["last_payment"]["source"] == "webhook+api"
    # Jamás exponer secretos en diagnóstico
    raw_diag = str(diag)
    assert site["site_secret"] not in raw_diag and "pey_test_key" not in raw_diag and WHSEC not in raw_diag
