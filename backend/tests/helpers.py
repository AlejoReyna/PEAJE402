import json
import time

from peaje import keys, webhooks
from peaje.pey import MockPey

WHSEC = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"


def call(app, method, path, body=None, headers=None, raw=None):
    raw = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
    resp = app.dispatch(method, path, {k.lower(): v for k, v in (headers or {}).items()}, raw)
    return resp["statusCode"], json.loads(resp["body"]) if resp["body"] else {}


def signed(app, site, method, path, body=None):
    raw = json.dumps(body).encode() if body is not None else b""
    ts = str(int(time.time()))
    headers = {"x-peaje-site": site["site_id"], "x-peaje-timestamp": ts,
               "x-peaje-signature": keys.sign(site["site_secret"], ts, method, path, raw)}
    return call(app, method, path, headers=headers, raw=raw)


def register(app, webhook_secret=WHSEC, name="Blog de prueba"):
    status, site = call(app, "POST", "/sites", {"name": name, "url": "https://blog.test",
                                                "pey_api_key": "pey_test_key", "webhook_secret": webhook_secret})
    assert status == 201, site
    return site


def new_agent(app, **limits):
    status, agent = call(app, "POST", "/agents", {"phone": "8112345678", **limits})
    assert status == 201, agent
    return agent


def bearer(agent):
    return {"Authorization": "Bearer " + agent["agent_key"]}


def topup(app, site, agent, approve=True):
    status, req = call(app, "POST", "/agents/request", {"site_id": site["site_id"]}, bearer(agent))
    assert status == 202, req
    tx = next(t for t, p in MockPey.pushes.items() if p["metadata"]["peaje_request_id"] == req["request_id"])
    if approve:
        MockPey.approve(tx)
    status, view = call(app, "GET", f"/agents/request/{req['request_id']}", headers=bearer(agent))
    assert status == 200
    return req, view, tx


def webhook_call(app, site, event, secret=WHSEC):
    raw = json.dumps(event).encode()
    ts = str(int(time.time()))
    headers = {"webhook-id": "msg_" + ts, "webhook-timestamp": ts,
               "webhook-signature": webhooks.sign(secret, "msg_" + ts, ts, raw)}
    return call(app, "POST", f"/webhooks/pey/{site['site_id']}", headers=headers, raw=raw)


def pey_lookup_down(monkeypatch):
    """Simula que GET /transaction/{id} de pey no responde: solo queda el webhook firmado."""
    from peaje.pey import PeyError as _PeyError

    def _down(self, api_key, transaction_id):
        raise _PeyError("pey no respondió", ambiguous=True)

    monkeypatch.setattr(MockPey, "get_transaction", _down)
