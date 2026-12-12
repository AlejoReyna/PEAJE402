import time

import pytest

from peaje import keys, webhooks
from peaje.money import MoneyError, fmt, to_cents


@pytest.mark.parametrize("value,cents", [("5", 500), ("5.5", 550), ("5.00", 500), (5, 500), (0.01, 1), ("1000", 100000)])
def test_to_cents(value, cents):
    assert to_cents(value) == cents


@pytest.mark.parametrize("value", ["-1", "5.001", "abc", None, True, "1e3", ""])
def test_to_cents_rejects(value):
    with pytest.raises(MoneyError):
        to_cents(value)


def test_fmt():
    assert fmt(500) == "5.00" and fmt(1) == "0.01" and fmt(12345) == "123.45"


def test_site_signature_roundtrip():
    ts = str(int(time.time()))
    sig = keys.sign("ss_x", ts, "post", "/charge", b'{"a":1}')
    assert keys.verify("ss_x", ts, "POST", "/charge", b'{"a":1}', sig)
    assert not keys.verify("ss_x", ts, "POST", "/charge", b'{"a":2}', sig)
    assert not keys.verify("ss_y", ts, "POST", "/charge", b'{"a":1}', sig)
    old = str(int(time.time()) - 1000)
    assert not keys.verify("ss_x", old, "POST", "/charge", b"", keys.sign("ss_x", old, "POST", "/charge", b""))


def test_account_kind():
    assert keys.account_kind(keys.new_account_key("agent")) == "agent"
    assert keys.account_kind(keys.new_account_key("reader")) == "reader"
    assert keys.account_kind("pk_agent_short") is None
    assert keys.account_kind("sk_live_whatever_long_enough_123") is None


SECRET = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"


def test_standard_webhooks_known_vector():
    # Vector de la especificación de Standard Webhooks.
    body = b'{"test": 2432232314}'
    sig = webhooks.sign(SECRET, "msg_p5jXN8AQM9LWM0D4loKWxJek", "1614265330", body)
    assert sig == "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="


def test_webhook_verify():
    body = b'{"type":"x"}'
    ts = str(int(time.time()))
    headers = {"webhook-id": "msg_1", "webhook-timestamp": ts,
               "webhook-signature": "v1,bogus " + webhooks.sign(SECRET, "msg_1", ts, body)}
    webhooks.verify(SECRET, headers, body)
    with pytest.raises(webhooks.WebhookError):
        webhooks.verify(SECRET, {**headers, "webhook-id": "msg_2"}, body)
    with pytest.raises(webhooks.WebhookError):
        webhooks.verify(SECRET, headers, body + b" ")


def test_site_signature_vector():
    # Mismo vector que wordpress-plugin/peaje-402/tests/GateTest.php::test_signature_vector_matches_python
    assert keys.sign("ss_x", "1765500000", "POST", "/charge", b'{"a":1}') == "9c20c4cea5c721feb175a85a479120256d7bc004401ed29772f7cf6a476eedfe"
