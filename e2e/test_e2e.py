"""De punta a punta en local: backend (moto + pey falso) + blog en PHP con las clases del plugin + cliente del agente.

  pytest e2e -q
"""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_up(url, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except urllib.error.HTTPError:
            return
        except OSError:
            time.sleep(0.2)
    raise RuntimeError(f"no levantó {url}")


def http(method, url, body=None):
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    api_port, blog_port = free_port(), free_port()
    api = f"http://127.0.0.1:{api_port}"
    procs = [subprocess.Popen([sys.executable, str(ROOT / "backend" / "local_server.py"), "--port", str(api_port)])]
    try:
        wait_up(api + "/health")
        status, site = http("POST", api + "/sites", {"name": "Blog de prueba", "url": f"http://127.0.0.1:{blog_port}",
                                                     "pey_api_key": "pey_local"})
        assert status == 201
        env = dict(os.environ, PEAJE402_API_URL=api, PEAJE402_SITE_ID=site["site_id"], PEAJE402_SITE_SECRET=site["site_secret"])
        procs.append(subprocess.Popen(["php", "-S", f"127.0.0.1:{blog_port}", str(ROOT / "wordpress-plugin" / "dev" / "harness.php")],
                                      env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        blog = f"http://127.0.0.1:{blog_port}"
        wait_up(blog + "/2026/12/gratis/")
        home = tmp_path_factory.mktemp("agent-home")
        os.environ["PEAJE402_HOME"] = str(home)
        yield {"api": api, "blog": blog, "site": site}
    finally:
        for p in procs:
            p.terminate()
            p.wait(5)


ARTICLE = "/2026/12/precios-de-la-tortilla/"


def test_human_and_crawler_see_html(stack):
    req = urllib.request.Request(stack["blog"] + ARTICLE, headers={"User-Agent": "Mozilla/5.0"})
    assert b"<h1>" in urllib.request.urlopen(req).read()
    req = urllib.request.Request(stack["blog"] + ARTICLE, headers={"User-Agent": "Googlebot/2.1"})
    assert urllib.request.urlopen(req).status == 200


def test_bot_without_key_gets_x402(stack):
    req = urllib.request.Request(stack["blog"] + ARTICLE, headers={"User-Agent": "ClaudeBot/1.0", "Accept": "text/markdown"})
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(req)
    assert err.value.code == 402
    assert err.value.headers["crawler-price"] == "5.00"
    body = json.loads(err.value.read())
    assert body["accepts"][0]["scheme"] == "codi-prepaid"
    assert body["accepts"][0]["extra"]["request_endpoint"] == stack["api"] + "/agents/request"


def test_agent_pays_with_one_push_then_rereads_free(stack, capsys):
    from peaje402 import cli, engine

    assert cli.main(["init", "--celular", "81 1234 5678", "--api", stack["api"]]) == 0

    waits = []

    def approve(message):
        waits.append(message)
        status, pushes = http("GET", stack["api"] + "/dev/pey/pushes")
        tx = next(iter(pushes))
        assert pushes[tx]["phone"] == "8112345678" and pushes[tx]["amount_cents"] == 5000
        threading.Timer(0.5, lambda: http("POST", stack["api"] + f"/dev/pey/approve/{tx}")).start()

    peaje = engine.Peaje(on_wait=approve, poll_every=0.3)
    result = peaje.get(stack["blog"] + ARTICLE)
    assert waits and "8112345678"[-4:] in waits[0]
    assert result.topped_up and result.charged == "5.00" and result.balance == "45.00"
    assert result.text.startswith("# Por qué subió la tortilla en Monterrey")
    assert "## El maíz" in result.text and "- Menos agua" in result.text

    again = engine.Peaje(on_wait=lambda m: pytest.fail("no debía pedir otro push")).get(stack["blog"] + ARTICLE)
    assert again.charged == "0.00" and again.balance == "45.00"

    free = engine.Peaje().get(stack["blog"] + "/2026/12/gratis/")
    assert not free.paid

    me = engine.Peaje().balance()
    assert me["pockets"][0]["balance"] == "45.00" and me["today_spent"] == "5.00"


def test_price_over_limit_is_refused_without_paying(stack):
    from peaje402 import engine

    with pytest.raises(engine.PriceTooHigh):
        engine.Peaje().get(stack["blog"] + ARTICLE.replace("tortilla", "tortilla"), max_price="1")


def test_mcp_tool_text(stack):
    from peaje402 import mcp_server

    text = mcp_server.fetch_text(stack["blog"] + ARTICLE)
    assert text.startswith("[Peaje 402] Ya lo habías pagado")
    assert "Blog de prueba: $45.00" in mcp_server.saldo_text()


def test_creator_stats(stack):
    sys.path.insert(0, str(ROOT / "backend" / "src"))
    from peaje import keys

    site = stack["site"]
    ts = str(int(time.time()))
    req = urllib.request.Request(stack["api"] + "/sites/me/stats", headers={
        "X-Peaje-Site": site["site_id"], "X-Peaje-Timestamp": ts,
        "X-Peaje-Signature": keys.sign(site["site_secret"], ts, "GET", "/sites/me/stats", b"")})
    stats = json.loads(urllib.request.urlopen(req).read())
    assert stats["agents"] == {"total": "5.00", "charges": 1}
    assert stats["topups"]["total"] == "50.00"
