import json

from helpers import register


def test_lambda_v2_event_sets_public_url(app, service):
    service.settings.public_url = ""
    event = {"version": "2.0", "rawPath": "/sites", "headers": {"Content-Type": "application/json"},
             "requestContext": {"http": {"method": "POST"}, "domainName": "abc.execute-api.us-east-2.amazonaws.com"},
             "body": json.dumps({"name": "Blog", "url": "https://b.test", "pey_api_key": "k"}),
             "isBase64Encoded": False}
    out = app(event)
    assert out["statusCode"] == 201
    body = json.loads(out["body"])
    assert body["webhook_url"].startswith("https://abc.execute-api.us-east-2.amazonaws.com/webhooks/pey/site_")


def test_base64_body(app):
    import base64

    site = register(app)
    event = {"rawPath": f"/webhooks/pey/{site['site_id']}", "requestContext": {"http": {"method": "POST"}},
             "headers": {}, "body": base64.b64encode(b"{}").decode(), "isBase64Encoded": True}
    assert app(event)["statusCode"] == 401  # sin firma
